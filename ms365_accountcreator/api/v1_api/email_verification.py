"""Send a mailbox challenge and exchange its answer for signup proof."""

from flask import request
from flask.views import MethodView
from flask_babel import gettext
from flask_smorest import abort
from sqlalchemy.exc import SQLAlchemyError

from ... import APP_LOGGER, LOGIC
from ...logic import EmailIllegalError, MailDeliveryError
from ...logic.signup import (
    EmailAlreadyUsedError,
    RateLimitError,
    SignupPendingError,
    VerificationError,
)
from .models import (
    EmailConfirmationAnswer,
    EmailConfirmationRequest,
    EmailVerificationAnswer,
    EmailVerificationRequest,
    LangSchema,
)
from .root import API_V1


@API_V1.route("/email-verification")
class EmailVerification(MethodView):
    @API_V1.arguments(EmailVerificationRequest)
    @API_V1.arguments(LangSchema, location="headers")
    @API_V1.response(200, EmailVerificationAnswer)
    def post(self, new_data, _lang_data):
        try:
            challenge_id = LOGIC.request_challenge(new_data["email"], request.remote_addr or "unknown")
        except EmailIllegalError:
            return {"valid": False, "reason": gettext("Email illegal")}
        except EmailAlreadyUsedError:
            return {"valid": False, "reason": gettext("Email already used")}
        except RateLimitError as exc:
            abort(
                429, message=gettext("Too many code requests. Try again later."),
                headers={"Retry-After": str(exc.retry_after)},
            )
        except SignupPendingError:
            abort(409, message=gettext("A signup for this mailbox is already in progress."))
        except MailDeliveryError:
            APP_LOGGER.warning("Verification mail delivery failed")
            abort(502, message=gettext("Error with SMTP Server"))
        except SQLAlchemyError:
            APP_LOGGER.error("Verification database operation failed")
            abort(503, message=gettext("Signup is temporarily unavailable."))
        return {"valid": True, "challenge_id": challenge_id}, 200, {"Cache-Control": "no-store"}


@API_V1.route("/email-verification/confirm")
class EmailVerificationConfirm(MethodView):
    @API_V1.arguments(EmailConfirmationRequest)
    @API_V1.arguments(LangSchema, location="headers")
    @API_V1.response(200, EmailConfirmationAnswer)
    def post(self, new_data, _lang_data):
        try:
            token = LOGIC.confirm_challenge(**new_data)
        except VerificationError:
            abort(400, message=gettext("The verification code is invalid or has expired."))
        except SQLAlchemyError:
            APP_LOGGER.error("Confirmation database operation failed")
            abort(503, message=gettext("Signup is temporarily unavailable."))
        return {"verification_token": token}, 200, {"Cache-Control": "no-store"}
