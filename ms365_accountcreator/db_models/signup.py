"""Additive tables for mailbox proof, throttling and Graph operation recovery."""

from .. import DB


class Signup(DB.Model):
    __tablename__ = "signup"

    email_key = DB.Column(DB.String(64), primary_key=True)
    challenge_id = DB.Column(DB.String(32), nullable=False, unique=True)
    state = DB.Column(DB.String(32), nullable=False)
    expires_at = DB.Column(DB.Integer, nullable=False, index=True)
    code_mac = DB.Column(DB.String(64))
    attempts_remaining = DB.Column(DB.Integer, nullable=False)
    graph_object_id = DB.Column(DB.String(36))


class SignupRateLimit(DB.Model):
    __tablename__ = "signup_rate_limit"

    key = DB.Column(DB.String(80), primary_key=True)
    expires_at = DB.Column(DB.Integer, nullable=False, index=True)
    count = DB.Column(DB.Integer, nullable=False)
