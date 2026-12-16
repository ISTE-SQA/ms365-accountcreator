"""Certificate authentication for Microsoft Graph."""

from pathlib import Path

from msal import ConfidentialClientApplication

AUTHENTICATION_SCOPE = ["https://graph.microsoft.com/.default"]


class Authenticator:
    def __init__(self, config: dict):
        self.app = ConfidentialClientApplication(
            client_id=config["GRAPH_API_AUTH_CLIENT_ID"],
            authority=config["GRAPH_API_AUTH_AUTHORITY"],
            client_credential={
                "thumbprint": config["GRAPH_API_AUTH_PUBKEY_THUMBPRINT"],
                "private_key": Path(config["GRAPH_API_AUTH_PRIVKEY_PATH"]).read_text(),
            },
            timeout=config["GRAPH_API_TIMEOUT"],
        )

    def get_auth_token(self) -> str:
        result = self.app.acquire_token_for_client(scopes=AUTHENTICATION_SCOPE)
        token = result.get("access_token")
        if not token:
            raise ValueError("Graph access token unavailable")
        return token
