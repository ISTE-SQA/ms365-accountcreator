"""Transactional signup state and mailbox challenges."""

import hashlib
import hmac
import secrets
import time
from contextlib import contextmanager

from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import delete, func, select, text

from .. import DB
from ..db_models.registered_email_address import RegisteredEmailAddress
from ..db_models.signup import Signup, SignupRateLimit

# States with irreversible or unresolved Graph work are intentionally retained.
REPLACEABLE_STATES = ("sending_code", "challenge", "verified", "failed", "complete")


class EmailAlreadyUsedError(Exception):
    """The address belongs to an existing registration."""


class VerificationError(Exception):
    """Mailbox proof is missing, invalid, expired or already used."""


class SignupPendingError(Exception):
    """Another signup or its cleanup is in progress."""


class RateLimitError(Exception):
    """Too many codes have been requested."""

    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class SignupStore:
    def __init__(self, config: dict):
        self.config = config
        self.secret = config["JWT_SECRET_KEY"].encode("utf-8")
        self.signer = URLSafeTimedSerializer(
            self.secret, salt="ms365-signup-verified-v1",
            signer_kwargs={"digest_method": hashlib.sha256},
        )

    @staticmethod
    @contextmanager
    def transaction():
        """Serialize short SQLite write transactions, leaving network calls outside."""
        with DB.session.begin():
            if DB.engine.dialect.name == "sqlite":
                DB.session.execute(text("BEGIN IMMEDIATE"))
            yield

    def _mac(self, namespace: str, value: str) -> str:
        return hmac.new(self.secret, f"{namespace}:{value}".encode(), "sha256").hexdigest()

    @staticmethod
    def _email_key(email: str) -> str:
        return hashlib.sha256(email.encode()).hexdigest()

    @staticmethod
    def _by_challenge(challenge_id: str) -> Signup | None:
        return DB.session.scalar(
            select(Signup).where(Signup.challenge_id == challenge_id).with_for_update()
        )

    @staticmethod
    def _require_unused_email(email: str):
        registered = DB.session.scalar(
            select(RegisteredEmailAddress.id).where(
                func.lower(RegisteredEmailAddress.email) == email,
                RegisteredEmailAddress.ms365_created.is_(True),
            ).limit(1)
        )
        if registered is not None:
            raise EmailAlreadyUsedError

    def _limit_codes(self, email_key: str, ip: str, now: int):
        limits = {
            "global": self.config["SIGNUP_SENDS_GLOBAL"],
            f"email:{email_key}": self.config["SIGNUP_SENDS_PER_EMAIL"],
            f"ip:{self._mac('address', ip)}": self.config["SIGNUP_SENDS_PER_IP"],
        }
        window = self.config["SIGNUP_SEND_WINDOW"]
        DB.session.execute(delete(SignupRateLimit).where(SignupRateLimit.expires_at <= now))
        for key, limit in limits.items():
            bucket = DB.session.get(SignupRateLimit, key, with_for_update=True)
            if bucket is None:
                DB.session.add(SignupRateLimit(key=key, count=1, expires_at=now + window))
            elif bucket.count < limit:
                bucket.count += 1
            else:
                raise RateLimitError(max(1, bucket.expires_at - now))

    def start_challenge(self, email: str, ip: str) -> tuple[str, str]:
        now = int(time.time())
        ttl = self.config["SIGNUP_CHALLENGE_TTL"]
        challenge_id = secrets.token_hex(16)
        code = f"{secrets.randbelow(1_000_000):06}"
        email_key = self._email_key(email)
        with self.transaction():
            self._require_unused_email(email)
            DB.session.execute(delete(Signup).where(
                Signup.expires_at <= now, Signup.state.in_(REPLACEABLE_STATES),
            ))
            row = DB.session.get(Signup, email_key, with_for_update=True)
            if row is not None and row.state not in REPLACEABLE_STATES:
                raise SignupPendingError
            # Keep the existing valid proof and prevent parallel mail dispatch.
            if row is not None and row.state in {"sending_code", "verified"}:
                raise SignupPendingError
            self._limit_codes(email_key, ip, now)
            if row is None:
                row = Signup(email_key=email_key)
                DB.session.add(row)
            row.challenge_id = challenge_id
            row.state = "sending_code"
            row.expires_at = now + ttl
            row.code_mac = self._mac("mailbox", f"{challenge_id}:{code}")
            row.attempts_remaining = self.config["SIGNUP_CODE_MAX_ATTEMPTS"]
            row.graph_object_id = None
        return challenge_id, code

    def confirm(self, challenge_id: str, code: str) -> str:
        now = int(time.time())
        with self.transaction():
            row = self._by_challenge(challenge_id)
            if (row is None or row.state != "challenge" or row.expires_at <= now
                    or row.attempts_remaining <= 0):
                raise VerificationError
            expected_mac = self._mac("mailbox", f"{challenge_id}:{code}")
            if row.code_mac and hmac.compare_digest(row.code_mac, expected_mac):
                row.state = "verified"
                row.expires_at = now + self.config["SIGNUP_VERIFICATION_TTL"]
                row.code_mac = None
                return self.signer.dumps(challenge_id)
            row.attempts_remaining -= 1
        # Commit a failed attempt before returning an error.
        raise VerificationError

    def reserve_account(self, email: str, token: str) -> str:
        now = int(time.time())
        try:
            challenge_id = self.signer.loads(token, max_age=self.config["SIGNUP_VERIFICATION_TTL"])
        except BadData as exc:
            raise VerificationError from exc
        with self.transaction():
            row = self._by_challenge(challenge_id)
            if (row is None or row.email_key != self._email_key(email)
                    or row.state != "verified" or row.expires_at <= now):
                raise VerificationError
            self._require_unused_email(email)
            row.state = "creating"
        return challenge_id

    def transition(self, challenge_id: str, previous: str, next_state: str, *, object_id=None):
        with self.transaction():
            row = self._by_challenge(challenge_id)
            if row is None or row.state != previous:
                raise SignupPendingError
            row.state = next_state
            if next_state in {"object_created", "rollback_required"}:
                row.graph_object_id = object_id
            if next_state == "failed":
                row.graph_object_id = None
                row.code_mac = None

    def finalize(self, challenge_id: str, email: str):
        with self.transaction():
            row = self._by_challenge(challenge_id)
            if row is None or row.state != "sending_credentials":
                raise SignupPendingError
            self._require_unused_email(email)
            DB.session.add(RegisteredEmailAddress(email, True))
            row.state = "complete"
            row.graph_object_id = None

    def current_state(self, challenge_id: str) -> str | None:
        with self.transaction():
            row = self._by_challenge(challenge_id)
            return row.state if row else None

    def pending_rollback_id(self, challenge_id: str) -> str | None:
        with self.transaction():
            row = self._by_challenge(challenge_id)
            if row and row.state == "rollback_required":
                return row.graph_object_id
        return None

    def pending(self) -> list:
        rows = DB.session.execute(
            select(Signup.challenge_id, Signup.state, Signup.graph_object_id)
            .where(Signup.state.not_in(REPLACEABLE_STATES))
            .order_by(Signup.expires_at)
        )
        return rows.all()
