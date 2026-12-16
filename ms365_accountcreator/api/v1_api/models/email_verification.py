"""Mailbox challenge request and response schemas."""

import marshmallow as ma
from flask_babel import gettext
from marshmallow.validate import Length, Regexp

from ....db_models import STD_STRING_SIZE
from ...util import MaBaseSchema

__all__ = [
    "EmailConfirmationAnswer",
    "EmailConfirmationRequest",
    "EmailVerificationAnswer",
    "EmailVerificationRequest",
]


class EmailVerificationRequest(MaBaseSchema):
    email = ma.fields.Email(
        required=True, error_messages={"invalid": gettext("Not a valid email.")},
        validate=Length(max=STD_STRING_SIZE),
    )


class EmailVerificationAnswer(MaBaseSchema):
    valid = ma.fields.Boolean(dump_only=True)
    reason = ma.fields.String(dump_only=True)
    challenge_id = ma.fields.String(dump_only=True)


class EmailConfirmationRequest(MaBaseSchema):
    challenge_id = ma.fields.String(required=True, validate=Regexp(r"\A[0-9a-f]{32}\Z"))
    code = ma.fields.String(required=True, validate=Regexp(r"\A[0-9]{6}\Z"))


class EmailConfirmationAnswer(MaBaseSchema):
    verification_token = ma.fields.String(dump_only=True)
