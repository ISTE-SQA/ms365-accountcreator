from concurrent.futures import ThreadPoolExecutor
from smtplib import SMTPException
from threading import Event

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

ISSUE = "/api/v1/email-verification"
CONFIRM = ISSUE + "/confirm"
CREATE = "/api/v1/account_creation"


def issue(signup, email, *, address="198.51.100.10"):
    return signup.client.post(ISSUE, json={"email": email}, environ_overrides={"REMOTE_ADDR": address})


def confirm(signup, challenge_id, code):
    return signup.client.post(CONFIRM, json={"challengeId": challenge_id, "code": code})


def verified(signup, email):
    response = issue(signup, email)
    assert response.status_code == 200
    challenge_id = response.json["challengeId"]
    assert response.headers["Cache-Control"] == "no-store"
    recipient, code, _ = signup.trace.codes[-1]
    assert recipient == email.lower()
    response = confirm(signup, challenge_id, code)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return challenge_id, response.json["verificationToken"]


def submit(client, email, token, **name):
    return client.post(CREATE, json={
        "firstName": name.get("first", "Renée"), "lastName": name.get("last", "O’Neill"),
        "email": email, "verificationToken": token,
    })


def test_legacy_registration_is_preserved(signup):
    assert issue(signup, "legacy@student.example.edu").json["valid"] is False
    assert not signup.trace.codes
    assert signup.client.get("/healthz").status_code == 204
    assert signup.client.get("/readyz").status_code == 204
    assert signup.client.get("/api/api-spec.json").status_code == 200


def test_signup_requires_mailbox_proof_and_rejects_replay(signup, email_address):
    missing = signup.client.post(CREATE, json={
        "firstName": "Alice", "lastName": "Example", "email": email_address,
    })
    assert missing.status_code == 422
    assert submit(signup.client, email_address, "tampered").status_code == 403
    assert not signup.trace.created
    challenge_id, token = verified(signup, email_address.upper())
    wrong_address = "a-different-mailbox@student.example.edu"
    assert submit(signup.client, wrong_address, token).status_code == 403
    assert submit(signup.client, email_address, token, first="Alice / Other").status_code == 400
    assert submit(signup.client, email_address, token).status_code == 204
    assert submit(signup.client, email_address, token).status_code == 403
    assert confirm(signup, challenge_id, signup.trace.codes[0][1]).status_code == 400
    assert len(signup.trace.created) == len(signup.trace.provisioned) == len(signup.trace.emails) == 1
    assert not signup.trace.deleted
    assert issue(signup, email_address).json["valid"] is False


def test_wrong_code_budget(signup, email_address):
    challenge_id = issue(signup, email_address).json["challengeId"]
    correct = signup.trace.codes[-1][1]
    wrong = "000000" if correct != "000000" else "111111"
    for _ in range(signup.app.config["SIGNUP_CODE_MAX_ATTEMPTS"]):
        assert confirm(signup, challenge_id, wrong).status_code == 400
    assert confirm(signup, challenge_id, correct).status_code == 400
    assert not signup.trace.created


def test_ineligible_address_and_non_string_code_are_rejected(signup, email_address):
    response = issue(signup, "student@outside.example.edu")
    assert response.status_code == 200
    assert response.json["valid"] is False
    assert signup.trace.codes == []

    challenge_id = issue(signup, email_address).json["challengeId"]
    for code in (123456, "123456\n", "１２３４５６"):
        assert confirm(signup, challenge_id, code).status_code == 422
    assert confirm(signup, challenge_id, signup.trace.codes[-1][1]).status_code == 200
    assert signup.trace.created == []


def test_verification_mail_timeout_allows_retry(signup, email_address, monkeypatch):
    from unittest.mock import Mock

    with monkeypatch.context() as during_timeout:
        mail = Mock(side_effect=TimeoutError("synthetic SMTP timeout"))
        during_timeout.setattr(signup.logic.email, "send_verification_code", mail)
        assert issue(signup, email_address).status_code == 502
        mail.assert_called_once()
    assert signup.trace.created == []
    verified(signup, email_address)


def test_challenge_and_token_expire(signup, email_address, monkeypatch):
    from ms365_accountcreator.logic import signup as store_module

    now = store_module.time.time()
    challenge = issue(signup, email_address).json["challengeId"]
    original = signup.trace.codes[-1][1]
    now += signup.app.config["SIGNUP_CHALLENGE_TTL"] + 1
    monkeypatch.setattr(store_module.time, "time", lambda: now)
    assert confirm(signup, challenge, original).status_code == 400
    _, token = verified(signup, email_address)
    now += signup.app.config["SIGNUP_VERIFICATION_TTL"] + 1
    assert submit(signup.client, email_address, token).status_code == 403
    assert not signup.trace.created


def test_rate_limit_by_email_ip_and_global(signup, email_address, monkeypatch):
    monkeypatch.setitem(signup.app.config, "SIGNUP_SENDS_PER_EMAIL", 1)
    monkeypatch.setitem(signup.app.config, "SIGNUP_SENDS_PER_IP", 1)
    monkeypatch.setitem(signup.app.config, "SIGNUP_SENDS_GLOBAL", 2)
    assert issue(signup, email_address).status_code == 200
    by_email = issue(signup, email_address, address="198.51.100.11")
    assert by_email.status_code == 429
    assert int(by_email.headers["Retry-After"]) > 0
    assert issue(signup, "other@student.example.edu").status_code == 429
    assert issue(signup, "other@student.example.edu", address="198.51.100.11").status_code == 200
    assert issue(signup, "third@student.example.edu", address="198.51.100.12").status_code == 429
    assert len(signup.trace.codes) == 2


def test_parallel_requests_cannot_provision_same_mailbox(signup, email_address, monkeypatch):
    entered, finish = Event(), Event()
    create = signup.logic.graph_api.create_user

    def slow_create(*args, **kwargs):
        entered.set()
        assert finish.wait(5)
        return create(*args, **kwargs)

    monkeypatch.setattr(signup.logic.graph_api, "create_user", slow_create)
    _, token = verified(signup, email_address)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(submit, signup.app.test_client(), email_address, token)
        try:
            assert entered.wait(5)
            assert submit(signup.client, email_address, token).status_code == 403
        finally:
            finish.set()
        assert future.result(timeout=5).status_code == 204
    assert len(signup.trace.created) == 1


@pytest.mark.parametrize("stage", ["license", "mail", "mail timeout", "database"])
def test_failed_account_compensates_known_id(signup, email_address, monkeypatch, stage):
    from ms365_accountcreator.logic.graph_api import GraphApiError

    def fail(*_, **_options):
        if stage == "license":
            raise GraphApiError("synthetic license failure")
        if stage == "mail":
            raise SMTPException("synthetic SMTP failure")
        if stage == "mail timeout":
            raise TimeoutError("synthetic SMTP timeout")
        raise OperationalError("synthetic commit failure", {}, Exception())

    if stage == "license":
        monkeypatch.setattr(signup.logic.graph_api, "provision_user", fail)
    elif stage.startswith("mail"):
        monkeypatch.setattr(signup.logic.email, "send_registration_email", fail)
    else:
        monkeypatch.setattr(signup.logic.signup, "finalize", fail)
    challenge_id, token = verified(signup, email_address)
    assert submit(signup.client, email_address, token).status_code in {502, 503}
    assert signup.trace.deleted == [signup.trace.created[0].object_id]
    with signup.app.app_context():
        assert signup.logic.signup.current_state(challenge_id) == "failed"
    assert issue(signup, email_address).status_code == 200


def test_graph_timeout_with_unknown_id_never_deletes_or_retries(signup, email_address, monkeypatch):
    from ms365_accountcreator.logic.graph_api import CreationOutcomeUnknown

    def fail(*_, **_options):
        raise CreationOutcomeUnknown("synthetic timeout")

    monkeypatch.setattr(signup.logic.graph_api, "create_user", fail)
    challenge_id, token = verified(signup, email_address)
    assert submit(signup.client, email_address, token).status_code == 502
    assert not signup.trace.deleted
    assert issue(signup, email_address).status_code == 409
    runner = signup.app.test_cli_runner()
    assert "creation_unknown" in runner.invoke(args=["signup_pending"]).output
    assert runner.invoke(args=["signup_retry_rollback", challenge_id]).exit_code != 0


def test_failed_rollback_is_durable_and_retryable(signup, email_address, monkeypatch):
    from ms365_accountcreator.logic.graph_api import GraphApiError

    def fail(*_, **_options):
        raise GraphApiError("synthetic Graph error")

    monkeypatch.setattr(signup.logic.graph_api, "provision_user", fail)
    with monkeypatch.context() as during_signup:
        during_signup.setattr(signup.logic.graph_api, "delete_created_user", fail)
        challenge_id, token = verified(signup, email_address)
        assert submit(signup.client, email_address, token).status_code == 502

    runner = signup.app.test_cli_runner()
    assert "rollback_required" in runner.invoke(args=["signup_pending"]).output
    assert issue(signup, email_address).status_code == 409
    assert runner.invoke(args=["signup_retry_rollback", challenge_id]).exit_code == 0
    assert signup.trace.deleted == [signup.trace.created[0].object_id]
    assert issue(signup, email_address).status_code == 200


def test_committed_database_success_does_not_trigger_compensation(signup, email_address, monkeypatch):
    from ms365_accountcreator.db_models.registered_email_address import (
        RegisteredEmailAddress,
    )

    finalize = signup.logic.signup.finalize

    def commit_then_fail(*args):
        finalize(*args)
        raise OperationalError("synthetic lost acknowledgement", {}, Exception())

    monkeypatch.setattr(signup.logic.signup, "finalize", commit_then_fail)
    _, token = verified(signup, email_address)
    assert submit(signup.client, email_address, token).status_code == 204
    assert signup.trace.deleted == []
    with signup.app.app_context():
        assert signup.db.session.scalar(
            select(RegisteredEmailAddress).where(RegisteredEmailAddress.email == email_address)
        ).ms365_created
