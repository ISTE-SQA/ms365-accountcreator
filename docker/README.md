# Container deployment

The runtime image contains Python 3.12, the locked application dependencies, compiled translations and Gunicorn. It starts as UID/GID 10001, creates any missing application tables, then listens on TCP 8080. Existing registrations remain in the database.

## Build and run

Build from the repository root.

```sh
docker build --target runtime -t ms365-accountcreator:local .
```

Provide the production settings described in the [application configuration](../README.md#configuration). Mount trusted operator-controlled configuration, the Graph private key and any SMTP CA file read-only. Point the corresponding configuration options at their in-container paths. Inject a stable signing secret through your deployment's secret store.

The following example assumes the shell already has `JWT_SECRET_KEY` and absolute paths in `SIGNUP_CONFIG` and `SIGNUP_GRAPH_KEY`. It mounts a named data volume and binds the HTTP listener to loopback for use behind a TLS reverse proxy.

```sh
docker run --name ms365-accountcreator \
  --read-only --cap-drop=ALL --security-opt=no-new-privileges \
  --tmpfs /tmp:rw,nosuid,nodev,mode=1777 \
  --mount type=volume,source=ms365-signup-data,target=/app-mnt \
  --mount "type=bind,source=$SIGNUP_CONFIG,target=/app-mnt/ms365_accountcreator.conf,readonly" \
  --mount "type=bind,source=$SIGNUP_GRAPH_KEY,target=/run/graph.key,readonly" \
  --env JWT_SECRET_KEY --publish 127.0.0.1:8080:8080 \
  ms365-accountcreator:local
```

Set `GRAPH_API_AUTH_PRIVKEY_PATH = "/run/graph.key"` for this example. The container reads `CONFIG_FILE=/app-mnt/ms365_accountcreator.conf` and defaults to `sqlite:////app-mnt/database.sqlite`. To override that database location, set the `SQLALCHEMY_DATABASE_URI` environment variable explicitly. Verify that UID 10001 can create the SQLite database and journal files in the mounted directory and read the private key. Preserve the existing volume, ownership controls and backups during updates. Use one active replica with a single-writer SQLite volume.

## Verify and release

- `GET /healthz` checks the HTTP process. `GET /readyz` checks database access and the schema. Both return HTTP 204 when healthy. Confirm SMTP and Microsoft Graph delivery separately through the normal signup flow with a designated mailbox.
- For release, use the digest of the image that passed the pipeline. Record that digest in the deployment and keep the previous digest and a verified pre-upgrade backup available.
- When rolling back, preserve registration and pending-provisioning state. Review incomplete directory operations using the [signup recovery procedure](../README.md#failed-signup-and-recovery) before allowing retries. An older image may lack the verification requirement. Keep signup traffic paused if a rollback would re-enable that path.
