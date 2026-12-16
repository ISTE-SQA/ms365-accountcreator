"""Account creation requires a verified mailbox."""

from flask.views import MethodView
from flask_babel import gettext
from flask_smorest import abort
from sqlalchemy.exc import SQLAlchemyError

from ... import APP_LOGGER, LOGIC
from ...logic import EmailIllegalError, MailDeliveryError
from ...logic.graph_api import GraphApiError, NameFormatError
from ...logic.signup import EmailAlreadyUsedError, SignupPendingError, VerificationError
from .models import AccountCreation as AccountCreationSchema
from .models import LangSchema
from .root import API_V1


@API_V1.route("/account_creation")
class AccountCreation(MethodView):
    @API_V1.arguments(AccountCreationSchema)
    @API_V1.arguments(LangSchema, location="headers")
    @API_V1.response(204)
    def post(self, new_data, _lang_data):
        try:
            LOGIC.create_account(**new_data)
        except EmailIllegalError:
            abort(400, message=gettext("Email illegal"))
        except EmailAlreadyUsedError:
            abort(400, message=gettext("Email already used"))
        except NameFormatError:
            abort(400, message=gettext("Name format not supported"))
        except VerificationError:
            abort(403, message=gettext("The email verification has expired or is invalid."))
        except SignupPendingError:
            abort(409, message=gettext("A signup for this mailbox is already in progress."))
        except GraphApiError:
            APP_LOGGER.warning("Graph registration operation failed")
            abort(502, message=gettext("Upstream API error"))
        except MailDeliveryError:
            APP_LOGGER.warning("Registration mail delivery failed")
            abort(502, message=gettext("Error with SMTP Server"))
        except SQLAlchemyError:
            APP_LOGGER.error("Registration database operation failed")
            abort(503, message=gettext("Signup is temporarily unavailable."))
