# Microsoft 365 Accountcreator

A Flask service for self-service Microsoft Teams registration. Students confirm control of an eligible email address before the service creates an account in Microsoft Entra ID, assigns the configured groups and student license, and sends the sign-in details to the verified mailbox.

## Development

Use Python 3.12 and uv. Run these commands from the repository root.

```sh
uv sync --frozen
uv run --frozen pybabel compile -d ms365_accountcreator/translations
uv run --frozen python -m pytest
uv run --frozen ruff check .
```

For a local preview, set `MODE=DEBUG` and provide an isolated SQLite database. Set `DEBUG_DONT_SEND_MAIL = True` in a local configuration file to suppress delivery. Mock delivery captures mailbox codes in the test suite. For an interactive end-to-end test, use a dedicated test mailbox and a verified TLS SMTP relay.

```sh
export MODE=DEBUG
export CONFIG_FILE="$PWD/instance/ms365_accountcreator.conf"
uv run --frozen flask --app ms365_accountcreator:APP create_db
uv run --frozen flask --app ms365_accountcreator:APP run --host 127.0.0.1
```

The `create_db` command creates missing tables and preserves existing registrations. Keep the local configuration outside version control. Run production with the supplied container or a WSGI server such as Gunicorn. [Container deployment](docker/README.md)

## Configuration

Configuration files contain Python assignments and must be writable only by trusted operators. The app loads mode defaults, `/etc/ms365_accountcreator.conf`, the Flask instance's `ms365_accountcreator.conf`, then the file selected by `CONFIG_FILE`. Environment values for `SQLALCHEMY_DATABASE_URI`, `JWT_SECRET_KEY`, `REVERSE_PROXY_COUNT`, `MAIL_SERVER_HOST` and `MAIL_SERVER_CA_FILE` take precedence. Supported modes are `PRODUCTION` (default), `DEBUG` and `TEST`. [Default values and complete option list](ms365_accountcreator/config.py)

| Area | Configuration |
| --- | --- |
| Registration | Set `EMAIL_ADDRESS_FILTER` to a Python regular expression that matches the full eligible address in lowercase. Set `SUPPORT_EMAIL` to the support mailbox. |
| Storage and signing | Use persistent storage for `SQLALCHEMY_DATABASE_URI` and configure a stable, high-entropy `JWT_SECRET_KEY` from the deployment's secret store. All workers must share both. Changing the signing secret invalidates open challenges and verification proofs. |
| Proxy | Set `REVERSE_PROXY_COUNT` to the exact number of trusted forwarding proxies. Accept application traffic only through those proxies when relying on forwarded client addresses. |
| Verification | `SIGNUP_CHALLENGE_TTL` and `SIGNUP_VERIFICATION_TTL` are seconds. `SIGNUP_CODE_MAX_ATTEMPTS` limits guesses per challenge. `SIGNUP_SENDS_PER_EMAIL`, `SIGNUP_SENDS_PER_IP` and `SIGNUP_SENDS_GLOBAL` are limits within `SIGNUP_SEND_WINDOW`. |
| Microsoft Graph | Configure a single-tenant app registration, upload its public certificate and mount the matching private key read-only. Set `GRAPH_API_AUTH_AUTHORITY`, `GRAPH_API_AUTH_CLIENT_ID`, `GRAPH_API_AUTH_PUBKEY_THUMBPRINT` and `GRAPH_API_AUTH_PRIVKEY_PATH`. Set `GRAPH_API_USER_MAIL_DOMAIN`, `GRAPH_API_GROUPS_FOR_NEW_USERS` and `GRAPH_API_TIMEOUT`. Authorize the configured user creation, provisioning and rollback operations in the target tenant. |
| Mail | Configure `MAIL_SERVER_HOST`, `MAIL_SERVER_PORT`, `MAIL_SENDING_ADDRESS` and `MAIL_SERVER_TIMEOUT`. Enable exactly one of `MAIL_SERVER_STARTTLS` or `MAIL_SERVER_SSL` for verified TLS. Set `MAIL_SERVER_CA_FILE` when the relay uses a private CA. If the relay requires SMTP authentication, enable `MAIL_SERVER_LOGIN` and supply `MAIL_SERVER_USER` and `MAIL_SERVER_PW` from the secret store. |
| Passwords and logs | `GENERATED_PASSWORD_BYTES` sets the random input size for the initial password. `LOGGING_CONFIGS` selects the logging configuration files. Keep signup IDs and directory object IDs in restricted operations logs, and keep email bodies, proofs, passwords and personal data out of request logging. |

## API flow

1. Submit an eligible `email` to `POST /api/v1/email-verification`. A successful response contains `valid` and `challengeId`. The user receives a six-digit code by email. A rate-limited response carries HTTP 429 and a `Retry-After` header.
2. Submit `challengeId` and the six-digit `code` as a string to `POST /api/v1/email-verification/confirm`. A successful response contains a short-lived `verificationToken`.
3. Submit `email`, `firstName`, `lastName` and `verificationToken` to `POST /api/v1/account_creation`. The API binds proof to the mailbox and reserves it for a single creation attempt. HTTP 204 confirms that the credential email was accepted by the relay and registration was recorded.

The browser keeps proofs in memory. API clients should also keep codes and proofs out of URLs, logs and persistent storage.

## Failed signup and recovery

A failure before directory creation leaves the mailbox eligible for a fresh challenge once the failed operation is recorded. After provisioning begins, the service records progress and compensates for failures using the exact object ID returned by Graph. A database acknowledgement failure requires reading back the committed state before cleanup can proceed.

Use a restricted operator session with the running service's configuration and database. Run `flask --app ms365_accountcreator:APP signup_pending` to list in-flight registrations and cases needing review. Compare the saved state, the application logs, directory audit events and delivery records for the same signup before considering any manual action.

| State | Operator action |
| --- | --- |
| `rollback_required` | Confirm the recorded directory object belongs to this failed signup. After authorization, run `flask --app ms365_accountcreator:APP signup_retry_rollback <challenge_id>`. The command retries removal of the recorded object and marks the signup failed after confirmed removal or absence. |
| `creation_unknown` or interrupted provisioning | Reconcile the original directory operation by its actor, exact time window, target ID and delivery evidence. If Graph activity logs are available, match the request’s client-request-id to the UUID form of the signup challenge ID. Hold the signup while the outcome is uncertain. A similar username or a password timestamp is insufficient to identify the object. Preserve any active or already delivered account and obtain approval for a targeted correction using the saved state. |
| `complete` | Use the existing account's recovery path for delivery or access problems. |

Verify each recovery with the directory, registration database and mailbox. A fresh registration should create one account and one completed registration. Keep confirmed existing accounts intact when repeating the check.

## Translations

English and German catalogs live in `ms365_accountcreator/translations/<language>/LC_MESSAGES/messages.po`. When UI strings change, extract and update the catalogs, review the translations and recompile them.

```sh
uv run --frozen pybabel extract -F babel.cfg -o messages.pot ms365_accountcreator
uv run --frozen pybabel update -i messages.pot -d ms365_accountcreator/translations
uv run --frozen pybabel compile -d ms365_accountcreator/translations
```
