"""Account creation schema."""

import marshmallow as ma
from flask_babel import gettext
from marshmallow.validate import Length

from ....db_models import STD_STRING_SIZE
from ...util import MaBaseSchema, meta

__all__ = ["AccountCreation"]


class AccountCreation(MaBaseSchema):
    first_name = ma.fields.String(required=True, validate=Length(min=1, max=64))
    last_name = ma.fields.String(required=True, validate=Length(min=1, max=64))
    email = ma.fields.Email(
        required=True, metadata=meta("Verified mailbox"),
        error_messages={"invalid": gettext("Not a valid email.")},
        validate=Length(max=STD_STRING_SIZE),
    )
    verification_token = ma.fields.String(required=True, validate=Length(min=1, max=512))
