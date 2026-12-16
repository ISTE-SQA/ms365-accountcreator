"""Microsoft Graph operations used by registration."""

import re
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import quote
from uuid import UUID, uuid4

import requests

from .authentication import Authenticator

GRAPH_API_USERS = "https://graph.microsoft.com/v1.0/users"
GRAPH_API_GROUPS = "https://graph.microsoft.com/v1.0/groups"
STUDENT_LICENSE = "314c4481-f395-4525-be8b-2ec4bb1e9d91"
NAME_SEPARATORS = " -'’"
NICKNAME_PATTERN = re.compile(r"[a-z0-9]+(?:[.'-][a-z0-9]+)*")


class GraphApiError(Exception):
    """Graph failed with a definitive response or before account creation."""


class CreationOutcomeUnknown(GraphApiError):
    """A create request may have succeeded but did not yield a usable object ID."""


class NameFormatError(Exception):
    """A submitted name cannot be used to form an account identity."""


@dataclass(frozen=True)
class CreatedUser:
    object_id: str | None
    username: str


def validate_name(value: str) -> str:
    """Accept letters and marks with single internal spaces, hyphens or apostrophes."""
    value = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(value) <= 64:
        raise NameFormatError("Invalid name length")
    after_separator = True
    for character in value:
        category = unicodedata.category(character)[0]
        if category == "L" or (category == "M" and not after_separator):
            after_separator = False
        elif character in NAME_SEPARATORS and not after_separator:
            after_separator = True
        else:
            raise NameFormatError("Unsupported name characters")
    if after_separator:
        raise NameFormatError("Name ends with a separator")
    return value


def normalized_name(value: str) -> str:
    original = value.casefold()
    value = value.lower().replace("’", "'")
    for character, replacement in (("ä", "ae"), ("ü", "ue"), ("ö", "oe"), ("ß", "ss")):
        value = value.replace(character, replacement)
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = value.replace(" ", ".")
    if not NICKNAME_PATTERN.fullmatch(value):
        # Preserve international display names when no ASCII name component exists.
        return "u" + sha256(original.encode()).hexdigest()[:12]
    return value


def validate_identity(first_name: str, last_name: str) -> tuple[str, str, str]:
    first_name, last_name = validate_name(first_name), validate_name(last_name)
    basename = f"{normalized_name(first_name)}.{normalized_name(last_name)}"
    if len(basename) > 60:
        raise NameFormatError("Account identity exceeds the supported length")
    return first_name, last_name, basename


class ApiAdapter:
    def __init__(self, config: dict):
        self.config = config
        self.auth = None

    def _headers(self) -> dict:
        if self.auth is None:
            self.auth = Authenticator(self.config)
        return {"Authorization": f"Bearer {self.auth.get_auth_token()}"}

    def _request(self, method, url, *, creating=False, request_id=None, **kwargs):
        try:
            headers = self._headers()
        except (OSError, ValueError, requests.RequestException) as exc:
            raise GraphApiError("Graph authentication failed") from exc
        headers["client-request-id"] = str(request_id or uuid4())
        timeout = self.config["GRAPH_API_TIMEOUT"]
        try:
            return requests.request(
                method, url, headers=headers, timeout=(timeout, timeout),
                allow_redirects=False, **kwargs,
            )
        except (requests.RequestException, OSError) as exc:
            error = CreationOutcomeUnknown if creating else GraphApiError
            raise error("Graph request failed") from exc

    def create_user(
        self, first_name: str, last_name: str, password: str, *, request_id: UUID,
    ) -> CreatedUser:
        first_name, last_name, basename = validate_identity(first_name, last_name)
        domain = self.config["GRAPH_API_USER_MAIL_DOMAIN"]
        if self.config["DEBUG_DONT_CONNECT_TO_API"]:
            return CreatedUser(None, f"{basename}@{domain}")

        payload = {
            "accountEnabled": True,
            "displayName": f"{first_name} {last_name}",
            "passwordPolicies": "DisablePasswordExpiration",
            "passwordProfile": {"password": password, "forceChangePasswordNextSignIn": True},
            "givenName": first_name,
            "surname": last_name,
            "usageLocation": "DE",
        }
        for suffix in range(1, 21):
            nickname = basename if suffix == 1 else f"{basename}.{suffix}"
            username = f"{nickname}@{domain}"
            response = self._request("GET", f"{GRAPH_API_USERS}/{quote(username, safe='')}")
            if response.status_code == 200:
                continue
            if response.status_code != 404:
                raise GraphApiError(f"Graph username lookup failed ({response.status_code})")

            response = self._request(
                "POST", GRAPH_API_USERS, creating=True, request_id=request_id,
                json=payload | {"userPrincipalName": username, "mailNickname": nickname, "mail": username},
            )
            if response.status_code == 409:
                # Another signup may have taken this candidate between lookup and creation.
                continue
            if response.status_code in {400, 401, 403, 404, 422, 429}:
                raise GraphApiError(f"Graph rejected account creation ({response.status_code})")
            if response.status_code != 201:
                raise CreationOutcomeUnknown(f"Unexpected Graph creation response ({response.status_code})")
            try:
                object_id = str(UUID(response.json()["id"]))
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                raise CreationOutcomeUnknown("Graph did not return a valid new object ID") from exc
            return CreatedUser(object_id, username)

        raise GraphApiError("No account identity available")

    def provision_user(self, user: CreatedUser):
        if user.object_id is None:
            return
        response = self._request(
            "POST", f"{GRAPH_API_USERS}/{user.object_id}/assignLicense",
            json={
                "addLicenses": [{"disabledPlans": [], "skuId": STUDENT_LICENSE}],
                "removeLicenses": [],
            },
        )
        if response.status_code != 200:
            raise GraphApiError(f"Graph license assignment failed ({response.status_code})")
        for group_id in self.config["GRAPH_API_GROUPS_FOR_NEW_USERS"]:
            group = quote(group_id, safe="")
            response = self._request(
                "POST", f"{GRAPH_API_GROUPS}/{group}/members/$ref",
                json={"@odata.id": f"https://graph.microsoft.com/v1.0/directoryObjects/{user.object_id}"},
            )
            if response.status_code != 204:
                raise GraphApiError(f"Graph group assignment failed ({response.status_code})")

    def delete_created_user(self, object_id: str):
        """Compensate by Graph object ID, which is taken only from our create response."""
        object_id = str(UUID(object_id))
        response = self._request("DELETE", f"{GRAPH_API_USERS}/{object_id}")
        if response.status_code not in {204, 404}:
            raise GraphApiError(f"Graph rollback failed ({response.status_code})")
