from contextlib import nullcontext
from smtplib import SMTPException
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
import requests


@pytest.fixture
def transport_config(application):
    from ms365_accountcreator.config import TestingConfig

    return {
        name: getattr(TestingConfig, name)
        for name in dir(TestingConfig)
        if name.isupper()
    }


@pytest.fixture
def graph_api(application):
    from ms365_accountcreator.logic import graph_api as adapter

    return adapter


@pytest.fixture
def mail_adapter(application):
    from ms365_accountcreator.logic import email as adapter

    return adapter


def graph_response(status, body=None):
    response = Mock(status_code=status)
    response.json.return_value = body
    return response


def test_graph_http_contract_and_two_group_provisioning(monkeypatch, graph_api, transport_config):
    cfg = transport_config
    groups = [str(uuid4()), str(uuid4())]
    cfg["GRAPH_API_GROUPS_FOR_NEW_USERS"] = groups
    adapter = graph_api.ApiAdapter(cfg)
    monkeypatch.setattr(adapter, "_headers", dict)
    object_id = str(uuid4())
    post_id = uuid4()
    request = Mock(side_effect=[
        graph_response(200), graph_response(404), graph_response(201, {"id": object_id}),
        graph_response(200), graph_response(204), graph_response(204), graph_response(404),
    ])
    monkeypatch.setattr(requests, "request", request)
    user = adapter.create_user("Áda", "O’Neil", "synthetic-password", request_id=post_id)
    adapter.provision_user(user)
    adapter.delete_created_user(user.object_id)

    lookup, second_lookup, create, license_assignment, group_one, group_two, delete = request.call_args_list
    assert lookup.args[1].endswith("ada.o%27neil%40example.onmicrosoft.com")
    assert second_lookup.args[1].endswith("ada.o%27neil.2%40example.onmicrosoft.com")
    assert create.args == ("POST", graph_api.GRAPH_API_USERS)
    assert create.kwargs["headers"]["client-request-id"] == str(post_id)
    assert create.kwargs["json"]["passwordProfile"]["forceChangePasswordNextSignIn"]
    assert license_assignment.args[1].endswith(f"/{object_id}/assignLicense")
    assert group_one.args[1].endswith(f"/{groups[0]}/members/$ref")
    assert group_two.args[1].endswith(f"/{groups[1]}/members/$ref")
    assert delete.args == ("DELETE", f"{graph_api.GRAPH_API_USERS}/{object_id}")
    for call in request.call_args_list:
        assert UUID(call.kwargs["headers"]["client-request-id"])
        assert call.kwargs["timeout"] == (cfg["GRAPH_API_TIMEOUT"],) * 2
        assert call.kwargs["allow_redirects"] is False
        assert call.kwargs.get("verify", True) is True


@pytest.mark.parametrize(
    ("response", "expected_error"),
    [
        (requests.Timeout(), "CreationOutcomeUnknown"),
        (graph_response(500), "CreationOutcomeUnknown"),
        (graph_response(201, {"id": "invalid"}), "CreationOutcomeUnknown"),
        (graph_response(400), "GraphApiError"),
    ],
)
def test_graph_create_distinguishes_rejection_from_ambiguity(
    monkeypatch, graph_api, transport_config, response, expected_error,
):
    adapter = graph_api.ApiAdapter(transport_config)
    monkeypatch.setattr(adapter, "_headers", dict)
    request = Mock(side_effect=[graph_response(404), response])
    monkeypatch.setattr(requests, "request", request)
    with pytest.raises(graph_api.GraphApiError) as failure:
        adapter.create_user("Ada", "Example", "synthetic-password", request_id=uuid4())
    assert type(failure.value).__name__ == expected_error
    assert [call.args[0] for call in request.call_args_list] == ["GET", "POST"]


def test_distinct_non_latin_names_create_distinct_identities(graph_api):
    first_name, last_name, first = graph_api.validate_identity("李", "王")
    _, _, second = graph_api.validate_identity("陳", "王")
    assert (first_name, last_name) == ("李", "王")
    assert first != second


def test_graph_retries_username_conflict_with_distinct_candidate(
    monkeypatch, graph_api, transport_config,
):
    adapter = graph_api.ApiAdapter(transport_config)
    monkeypatch.setattr(adapter, "_headers", dict)
    object_id = str(uuid4())
    request = Mock(side_effect=[
        graph_response(404), graph_response(409),
        graph_response(404), graph_response(201, {"id": object_id}),
    ])
    monkeypatch.setattr(requests, "request", request)
    user = adapter.create_user("Ada", "Example", "synthetic-password", request_id=uuid4())

    first, second = [call.kwargs["json"] for call in request.call_args_list if call.args[0] == "POST"]
    assert first["userPrincipalName"] == "ada.example@example.onmicrosoft.com"
    assert second["userPrincipalName"] == "ada.example.2@example.onmicrosoft.com"
    assert (user.object_id, user.username) == (object_id, second["userPrincipalName"])


def test_msal_has_a_timeout_and_verified_tls(monkeypatch, tmp_path, transport_config):
    from ms365_accountcreator.logic.graph_api import authentication

    cfg = transport_config
    private_key = tmp_path / "synthetic.pem"
    private_key.write_text("test-only-certificate-material")
    cfg["GRAPH_API_AUTH_PRIVKEY_PATH"] = str(private_key)
    request = Mock(return_value={"access_token": "synthetic-token"})
    constructor = Mock(return_value=SimpleNamespace(acquire_token_for_client=request))
    monkeypatch.setattr(authentication, "ConfidentialClientApplication", constructor)
    auth = authentication.Authenticator(cfg)
    assert auth.get_auth_token() == "synthetic-token"
    assert constructor.call_args.kwargs["timeout"] == cfg["GRAPH_API_TIMEOUT"]
    assert constructor.call_args.kwargs.get("verify", True) is True


@pytest.mark.parametrize(("implicit_tls", "starttls"), [(False, True), (True, False), (False, False)])
def test_smtp_cannot_downgrade_and_is_bounded(
    monkeypatch, mail_adapter, transport_config, implicit_tls, starttls,
):
    cfg = transport_config
    cfg.update({
        "MAIL_SERVER_SSL": implicit_tls, "MAIL_SERVER_STARTTLS": starttls,
        "MAIL_SERVER_HOST": "smtp.example.edu", "MAIL_SERVER_CA_FILE": "/synthetic/ca.crt",
        "MAIL_SENDING_ADDRESS": "signup@example.edu",
    })
    context = object()
    default_context = Mock(return_value=context)
    monkeypatch.setattr(mail_adapter.ssl, "create_default_context", default_context)
    smtp = Mock()
    monkeypatch.setattr(mail_adapter.smtplib, "SMTP", Mock(return_value=smtp))
    monkeypatch.setattr(mail_adapter.smtplib, "SMTP_SSL", Mock(return_value=smtp))
    expected = nullcontext() if implicit_tls or starttls else pytest.raises(SMTPException)
    with expected:
        mail_adapter.Email(cfg).send_email("recipient@example.edu", "Subject", "Synthetic body")
    if not implicit_tls and not starttls:
        mail_adapter.smtplib.SMTP.assert_not_called()
        mail_adapter.smtplib.SMTP_SSL.assert_not_called()
        return
    default_context.assert_called_once_with(cafile=cfg["MAIL_SERVER_CA_FILE"])
    timeout = cfg["MAIL_SERVER_TIMEOUT"]
    if implicit_tls:
        mail_adapter.smtplib.SMTP_SSL.assert_called_once_with(
            "smtp.example.edu", 25, timeout=timeout, context=context,
        )
        smtp.starttls.assert_not_called()
    else:
        mail_adapter.smtplib.SMTP.assert_called_once_with("smtp.example.edu", 25, timeout=timeout)
        smtp.starttls.assert_called_once_with(context=context)
        assert [call[0] for call in smtp.method_calls][:3] == ["starttls", "ehlo", "login"]
    smtp.send_message.assert_called_once()
    smtp.close.assert_called_once()


def test_starttls_refusal_prevents_authentication_and_delivery(monkeypatch, mail_adapter, transport_config):
    cfg = transport_config
    cfg["MAIL_SENDING_ADDRESS"] = "signup@example.edu"
    smtp = Mock()
    smtp.starttls.side_effect = SMTPException("synthetic TLS refusal")
    monkeypatch.setattr(mail_adapter.smtplib, "SMTP", Mock(return_value=smtp))
    with pytest.raises(SMTPException):
        mail_adapter.Email(cfg).send_email("recipient@example.edu", "Subject", "Synthetic body")
    smtp.login.assert_not_called()
    smtp.send_message.assert_not_called()
    smtp.close.assert_called_once()
