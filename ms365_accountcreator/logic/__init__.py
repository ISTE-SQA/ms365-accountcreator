"""Orchestrate mailbox proof and account provisioning."""

import re
import secrets
from smtplib import SMTPException
from uuid import UUID

import click
from sqlalchemy.exc import SQLAlchemyError

from .. import APP, APP_LOGGER
from . import graph_api
from .email import Email
from .signup import EmailAlreadyUsedError, SignupPendingError, SignupStore


class EmailIllegalError(Exception):
    """The address is outside the configured eligibility rules."""


class MailDeliveryError(Exception):
    """The SMTP delivery did not succeed."""


class Logic:
    def __init__(self, config: dict):
        self.config = config
        self.graph_api = graph_api.ApiAdapter(config)
        self.email = Email(config)
        self.signup = SignupStore(config)
        self.email_pattern = re.compile(config["EMAIL_ADDRESS_FILTER"])

    def _eligible_address(self, email: str) -> str:
        # Keep email identity and eligibility identical for both verification and signup.
        email = email.lower()
        if self.email_pattern.fullmatch(email) is None:
            raise EmailIllegalError
        return email

    def request_challenge(self, email: str, ip: str) -> str:
        email = self._eligible_address(email)
        challenge_id, code = self.signup.start_challenge(email, ip)
        try:
            self.email.send_verification_code(email, code, self.config["SIGNUP_CHALLENGE_TTL"])
        except (SMTPException, OSError, ValueError) as exc:
            self.signup.transition(challenge_id, "sending_code", "failed")
            raise MailDeliveryError from exc
        self.signup.transition(challenge_id, "sending_code", "challenge")
        return challenge_id

    def confirm_challenge(self, challenge_id: str, code: str) -> str:
        return self.signup.confirm(challenge_id, code)

    def create_account(self, first_name: str, last_name: str, email: str, verification_token: str):
        email = self._eligible_address(email)
        first_name, last_name, _ = graph_api.validate_identity(first_name, last_name)
        challenge_id = self.signup.reserve_account(email, verification_token)
        password = "!1Aa" + secrets.token_urlsafe(self.config["GENERATED_PASSWORD_BYTES"])

        try:
            user = self.graph_api.create_user(
                first_name, last_name, password, request_id=UUID(challenge_id),
            )
        except graph_api.CreationOutcomeUnknown:
            APP_LOGGER.error("Graph creation outcome is unknown for request %s", UUID(challenge_id))
            self.signup.transition(challenge_id, "creating", "creation_unknown")
            raise
        except graph_api.GraphApiError:
            self.signup.transition(challenge_id, "creating", "failed")
            raise

        state = "creating"
        try:
            self.signup.transition(challenge_id, state, "object_created", object_id=user.object_id)
            state = "object_created"
            self.graph_api.provision_user(user)
            self.signup.transition(challenge_id, state, "sending_credentials")
            state = "sending_credentials"
            try:
                self.email.send_registration_email(email, user.username, password)
            except (SMTPException, OSError, ValueError) as exc:
                raise MailDeliveryError from exc
        except (graph_api.GraphApiError, MailDeliveryError, SQLAlchemyError, SignupPendingError):
            self._compensate(challenge_id, user.object_id, state)
            raise

        try:
            self.signup.finalize(challenge_id, email)
        except (SQLAlchemyError, EmailAlreadyUsedError, SignupPendingError) as exc:
            # A failed COMMIT acknowledgement does not prove the transaction was rolled back.
            # Read back the authoritative state before there is any attempt to delete the user.
            try:
                actual = self.signup.current_state(challenge_id)
            except SQLAlchemyError:
                APP_LOGGER.error("Database completion outcome is unknown for signup %s", challenge_id)
                raise exc from None
            if actual == "complete":
                return
            if actual == "sending_credentials":
                self._compensate(challenge_id, user.object_id, actual)
            raise

    def _compensate(self, challenge_id: str, object_id: str | None, state: str):
        if object_id is None:
            try:
                self.signup.transition(challenge_id, state, "failed")
            except (SQLAlchemyError, SignupPendingError):
                APP_LOGGER.error("Could not record failure for signup %s", challenge_id)
            return

        try:
            # A state transition may have committed even if the caller got a DB exception.
            actual = self.signup.current_state(challenge_id)
            if actual == "complete":
                return
            self.signup.transition(
                challenge_id, actual or state, "rollback_required", object_id=object_id,
            )
        except (SQLAlchemyError, SignupPendingError):
            # Before finalization, this worker has exclusive ownership of the new ID.
            APP_LOGGER.error("Could not persist compensation intent for signup %s", challenge_id)

        try:
            self.graph_api.delete_created_user(object_id)
        except graph_api.GraphApiError:
            APP_LOGGER.error("Graph rollback pending for signup %s, object %s", challenge_id, object_id)
            return

        try:
            self.signup.transition(challenge_id, "rollback_required", "failed")
        except (SQLAlchemyError, SignupPendingError):
            APP_LOGGER.error("Could not record completed rollback for signup %s", challenge_id)


@APP.cli.command("signup_retry_rollback")
@click.argument("challenge_id")
def retry_rollback(challenge_id: str):
    """Retry a recorded rollback for an object created by this application."""
    from .. import LOGIC

    object_id = LOGIC.signup.pending_rollback_id(challenge_id)
    if object_id is None:
        raise click.ClickException("No recorded rollback for this signup.")
    try:
        LOGIC.graph_api.delete_created_user(object_id)
        LOGIC.signup.transition(challenge_id, "rollback_required", "failed")
    except (graph_api.GraphApiError, SQLAlchemyError, SignupPendingError) as exc:
        raise click.ClickException("Rollback remains pending.") from exc
    click.echo("Rollback completed.")


@APP.cli.command("signup_pending")
def pending_signups():
    """List in-flight signups and states needing manual review."""
    from .. import LOGIC

    for challenge_id, state, object_id in LOGIC.signup.pending():
        click.echo(f"{challenge_id} {state} {object_id or '-'}")
