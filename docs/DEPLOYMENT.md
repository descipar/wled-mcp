# Deployment and operations

**Status: one live check of both modes on one target.** The artifacts and procedures below (#11) are covered by device-free tests and were exercised once on one MCPHub target for both modes; see [VALIDATION.md](VALIDATION.md#issue-11-live-deployment-check-2026-11-06). Drain of an in-flight call and load measurements moved to [#12](https://github.com/descipar/wled-mcp/issues/12) per ISSUE-11-DEC-008. Evidence from
#12 (one controller and firmware, no blanket compatibility claim, see
[#67](https://github.com/descipar/wled-mcp/issues/67)): run 1, HTTP-mode load figures and a SIGTERM drain, in [VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-2026-11-06); run 2, peak connections, an in-flight write drain, stdio H04-H06, rate-limited stdio load through the hub, a stdio drain finding (see [stdio notes](#stdio-via-uvx-register-update-rollback-rebuild-removal)) and the re-check of the fixed [#66](https://github.com/descipar/wled-mcp/issues/66), in [VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-run-2-2026-11-06); run 3, an owner-watched HTTP run, in [VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-run-3-2026-11-06). ISSUE-12-DEC-007 moved live H07 to stage 2 ([#25](https://github.com/descipar/wled-mcp/issues/25)); live update and rollback between two versions moved to stage 2 ([#21](https://github.com/descipar/wled-mcp/issues/21), #25) per ISSUE-11-DEC-005; the procedures below remain part of #11. All names, paths and networks are synthetic placeholders; confirm them on the actual installation. A further deployment needs its own instruction naming mode and target.

## Two supported modes

Both modes are required v1 scope and use the same package and tools; each deployment selects one explicitly. Do not run two independently writing instances (an HTTP service plus a stdio entry, or two HTTP replicas) against the same controllers: process-local locks do not coordinate them.

| Mode | Lifecycle owner | MCPHub connection | Artifacts |
| --- | --- | --- | --- |
| Streamable HTTP | Separate Compose project `wled-mcp-http` | Private `/mcp` URL and configured bearer credential | [Dockerfile](../deploy/http/Dockerfile), [build-context allowlist](../deploy/http/Dockerfile.dockerignore), [Compose example](../examples/compose.http.example.yaml), [hub HTTP entry](../examples/mcphub.http.example.json) |
| stdio via uvx | MCPHub/client | Command plus separate arguments, `--transport stdio` | [hub stdio entry](../examples/mcphub.example.json) |

Both consume the same staged, versioned release directory (wheel plus runtime constraints), see [Build and stage a release](#build-and-stage-a-release). The defaults are agent proposals (ISSUE-11-DEC-002 in [decisions/stage-1.md](decisions/stage-1.md)).

The default console mode is stdio and opens no listener. HTTP is selected with `--transport streamable-http` (configurable bind/port, one worker, SDK-managed lifecycle); bind defaults to loopback, and a container service binds its private interface and restricts Host/Origin. The deprecated SSE-only transport is not used.

## Addresses and paths as seen from each context

`localhost` always means the container or process doing the lookup; inside MCPHub it is the hub container, never the wled-mcp service.

| Seen from | HTTP service endpoint | Inventory / data directory |
| --- | --- | --- |
| Host shell | Not reachable: no host port is published. Use `docker compose -p wled-mcp-http -f compose.yaml exec`. | `./data/wled-mcp/` next to the deployed `compose.yaml` |
| MCPHub container (same Docker network) | `http://wled-mcp:8000/mcp` | stdio mode: `/app/data/wled-mcp/` as mounted into the hub |
| wled-mcp service container | Binds `0.0.0.0:8000`; `127.0.0.1:8000` only for healthcheck and exec checks, still sending `Host: wled-mcp:8000` | `/app/data/wled-mcp/` (bind mount) |
| stdio subprocess | No address, no listener | Paths inside the hub container |

Inventory `base_url` host labels may contain letters, digits, hyphens and interior underscores, each label starting and ending with a letter or digit (see [INVENTORY-CLIENT.md](INVENTORY-CLIENT.md#configuration-and-limits)). A rejected entry is named in the startup error by its zero-based `devices[<index>]` position and field. An IPv4 address must be a canonical dotted quad (four decimal parts 0-255, no leading zeros). Use a reserved DNS name resolving to exactly one address from the service's context, or the controller's address.

The hub URL authority (`wled-mcp:8000`) must equal an `--allowed-host` entry exactly (case-insensitive). If the service name, alias or port differs, change the Compose service, `--allowed-host`, the healthcheck port and the hub URL together. The service must reach the WLED controllers from its own network.

## Streamable HTTP service configuration

The Compose example runs the image entrypoint `wled-mcp` with this exec-form command:

```text
wled-mcp --config /app/data/wled-mcp/config/devices.toml --data-dir /app/data/wled-mcp \
  --transport streamable-http --host 0.0.0.0 --port 8000 \
  --allowed-host wled-mcp:8000 --http-token-file /run/secrets/wled_mcp_http_token
```

- Endpoint: fixed path `/mcp`; one worker.
- Credential: exactly one of `WLED_MCP_HTTP_TOKEN` or `--http-token-file` (absolute path, at most 1 KiB, read once at startup; rotate by restarting). 32 to 512 printable ASCII characters. The file must be readable only by the service user (modes are not enforced). Never pass the value as a CLI argument. A missing, conflicting or invalid credential exits 2 before listening. The Compose example uses the file form only.
- Bind and allowlists: default `127.0.0.1:8000` with allowed hosts `127.0.0.1:8000` and `localhost:8000`. Any other host or port, including a wildcard bind for a private container interface, needs explicit `--allowed-host` entries naming the authority clients use (exact, case-insensitive, no implicit default-port equivalence). `--allowed-origin` is empty by default and stays empty in the example: MCPHub sends no browser Origin, and requests without Origin are accepted when authenticated. An authenticating proxy must forward the original authority in `Host` and be listed explicitly; forwarded headers are never trusted.
- Access profile: `--profile read-only|control|full` or `[access] profile` in the inventory (default `full`) selects the registered tools; a per-device `max_class` caps single devices ([profiles](contract/profiles.md)). Both are restart-applied deployment settings, not per-user permissions. For a default read-only agent context, the authorized write path and the limits of that barrier see [AGENT-ACCESS.md](AGENT-ACCESS.md).
- Tool groups: `--tool-groups core,presets` or `[access] tool_groups = ["core", "presets"]` (default `all`; `core` is always served) register only those groups' tools within the profile, which cuts the tokens of the served list (`core` alone is about 3170 tokens against about 17975 for everything; [profiles](contract/profiles.md#tool-groups) lists the groups, examples and the cost table). Restart-applied; in a container pass the flag or the file key.
- Rejections: wrong Host/Origin 403, missing or wrong credential 401, other path 404, non-POST 405, body over 256 KiB 413, all before any tool or device work.
- Sessions: none. Responses carry no `Mcp-Session-Id`; a stale ID is ignored; the service never replays a write. A client disconnect does not cancel a call; verification and lock release continue.
- Shutdown: SIGTERM/SIGINT stop admission, drain in-flight calls for up to the operation timeout plus 2 s (at most 122 s), close shared resources and exit 0. The example sets `stop_grace_period: 130s` and an exec-form entrypoint so PID 1 receives SIGTERM. Active temporary signals get one bounded (5 s) conditional restore attempt ([signals](contract/signals.md#shutdown-and-restart)). A forced kill leaves a possibly applied write uncertain and a signal applied; neither is resumed or restored on restart.
- Status: the read-class `wled_get_service_status` tool (every profile) reports profile, per-device ceilings, the last observed outcome per device (`unknown` until a request was seen) and call counters without contacting a device ([diagnostics](contract/diagnostics.md#wled_get_service_status)).
- Liveness: no unauthenticated health route. The Compose healthcheck is a TCP connect to `127.0.0.1:8000`; the stronger manual check is the authenticated `ping` below. Neither contacts a device.
- Logging: stderr only; credential, Host/Origin values, bodies and device URLs are never logged. One bounded line per tool call (never argument values) at WARNING for failures and INFO for successes; `WLED_MCP_LOG_LEVEL=info` (default `warning`) shows them, `WLED_MCP_LOG_FORMAT=json` selects JSON lines ([diagnostics](contract/diagnostics.md#logging)). No file logging, no telemetry, no rate limiting or lockout: credential strength is the control for a private network, and plain HTTP is only for a trusted isolated network.

Hardening in the example: separate project, no `ports:`, joins the hub network as `external`, `restart: unless-stopped`, read-only root filesystem with a writable data bind mount and tmpfs `/tmp`, all capabilities dropped, `no-new-privileges`, non-root UID/GID 10001 (build arguments `APP_UID`/`APP_GID`), no `environment` credential.

## Build and stage a release

Releases are immutable versioned directories, by default `/app/binaries/wled-mcp/<version>/` on the target (TD-1). Stage on the machine that will run it, never on another machine or operating system followed by a copy ([DEC-026](DECISIONS.md#dec-026--stage-releases-on-the-target-machine)), from a clean checkout of the release tag or commit; give `--output` the host directory the hub mounts as `/app/binaries/wled-mcp`:

```text
uv sync --locked
uv run --frozen python scripts/check_distribution.py
uv run --frozen python deploy/stage_release.py --output .artifacts/release
```

`<version>` is `project.version` from `pyproject.toml` ([versioning](contract/versioning.md)). `check_distribution.py` builds `dist/wled_mcp-<version>-py3-none-any.whl` and verifies it (clean install, stdio, HTTP restart, uvx, the stdio hub example). `stage_release.py` creates `.artifacts/release/<version>/` with the wheel, `requirements-runtime.txt`, the HTTP `Dockerfile`, its allowlist `.dockerignore`, `SHA256SUMS` and `RELEASE` (version, source commit, clean/modified tree); it refuses to overwrite an existing version and warns about a modified tree. Verify before use:

```text
cd /app/binaries/wled-mcp/<version>
sha256sum -c SHA256SUMS
cat RELEASE
```

Publishing to PyPI is a separate, CI-built path: [PUBLISHING.md](PUBLISHING.md).

Checksums sit next to the artifacts, so they detect later changes, not a replaced directory: compare the wheel and constraints values with those printed by `stage_release.py`. Record source commit, wheel and constraints SHA-256 and, for HTTP, the image ID in the [operations record](../deploy/operations-record.template.md). Keep the previous release directory until the new one is confirmed; it is the rollback source.

Alternatives, not the default: a Git source pinned to a full 40-hex commit (`git+https://.../wled-mcp@<commit>`; a private repository needs credentials in the execution context), or an offline wheelhouse (`--find-links <dir> --no-index`, architecture-specific). A release tag, as in the [README](../README.md#try-it), is enough to try the server, but a tag can be moved: a deployment pins the commit or uses the release directory. Constraints pin versions but do not enforce artifact hashes; keep the trusted wheel. Never point a deployment at an editable checkout, `@latest`, an unpinned branch or an index package of the same name.

### Non-release builds

A build of a commit that is not a release (newer commit, unchanged package version) gets its own immutable identity ([versioning](contract/versioning.md#non-release-builds), [#70](https://github.com/descipar/wled-mcp/issues/70)):

```text
uv sync --locked
uv run --frozen python deploy/stage_release.py --non-release --output .artifacts/release
```

`--non-release` exports the checked-out commit with `git archive`, rewrites the version to `<base>+g<12 hex of the commit>` only in that copy, builds the wheel from it and stages `.artifacts/release/<base>+g<12hex>/`; no tracked file is edited. Wheel metadata, file name, directory name, `RELEASE` and `SHA256SUMS` carry this PEP 440 version; `RELEASE` also records `build_kind=non-release`, the `label` (`g<12hex>`), the full `source_commit` and the `image_tag` (`wled-mcp:<base>-g<12hex>`, `+` mapped to `-`). Uncommitted changes are not included; `--dirty` includes changes to tracked files, appends `.dirty` to the label and records `source_tree=modified`. Staging the same commit again is refused. Below, `<version>` is the directory name and `<image-tag>` the `RELEASE` `image_tag` (for a release, the version), so the steps cover both kinds.

## HTTP service: build, start, verify

The image is built locally on the target from the staged directory and never pushed:

```text
docker build --pull -t wled-mcp:<image-tag> /app/binaries/wled-mcp/<version>
docker image inspect --format '{{.Id}}' wled-mcp:<image-tag>
```

The Dockerfile pins `python:3.13.18-slim-trixie` by tag and multi-architecture index digest, requires exactly one wheel, requires `SHA256SUMS` to list that wheel and `requirements-runtime.txt` once each and both to match (otherwise the build fails), installs only the copied wheel with `--constraint requirements-runtime.txt` and creates `/app/data/wled-mcp` for the non-root user. The allowlist `.dockerignore` keeps everything but those three files out of the context, so inventories, data, backups, `.env` files and secrets cannot enter an image layer. To move to a newer Python 3.13 patch image, change tag and digest together, rebuild and re-run the checks.

Prepare the deployment directory (placeholder `/srv/wled-mcp-http/`) as in the [HTTP quickstart](QUICKSTARTS.md#quickstart-streamable-http-service) (steps 2 and 3: Compose file, inventory, generated credential, ownership; do not edit the hub's Compose file), then validate and start only this project:

```text
docker compose -p wled-mcp-http -f compose.yaml config --quiet
docker compose -p wled-mcp-http -f compose.yaml up -d --no-deps wled-mcp
```

The data directory must support hard links (snapshots fail closed with `BACKUP_FAILED` otherwise) and be writable by the container UID; the credential file must be readable by UID 10001. Never print or commit the credential; `secrets/` and `data/` are git-ignored.

Authenticated `ping` from inside the service container (no device contact, credential read from the mounted file and never printed):

```text
docker compose -p wled-mcp-http -f compose.yaml exec -T wled-mcp python - <<'EOF'
import json, urllib.request
with open("/run/secrets/wled_mcp_http_token", encoding="ascii") as stream:
    secret = stream.read().strip()
request = urllib.request.Request(
    "http://127.0.0.1:8000/mcp",
    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode(),
    headers={"Host": "wled-mcp:8000", "Authorization": "Bearer " + secret,
             "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
)
with urllib.request.urlopen(request, timeout=5) as response:
    print(response.status, response.read().decode())
EOF
```

Expected: `200` and an empty JSON-RPC result. Then register the hub entry from [mcphub.http.example.json](../examples/mcphub.http.example.json): `type` `streamable-http`, URL `http://wled-mcp:8000/mcp` and the header `Authorization: Bearer <credential>` in the hub's protected configuration. The example value `REPLACE_WITH_PRIVATE_SERVICE_TOKEN` is literal text; the hub does not expand placeholders or environment variables. Hub authentication does not protect the independently reachable endpoint; the bearer credential is mandatory and is one shared credential, not tenant isolation. Check the actual MCPHub field names first, and the owner and reload steps in [MCPHub notes](#mcphub-notes).

### MCPHub notes

Observed with MCPHub 1.2.1 in the live check:

- Entry owner: the hub's SSRF guard refuses `streamable-http` entries whose URL resolves to a private or container address unless the entry's owner is an admin user. An entry created with a system API key gets the owner `system` and fails with "resolves to blocked address". Create the entry through the admin UI, or set its owner to an admin user, and reload it. Do not disable the hub's guard globally to work around this. Ownership is hub-side state; the example carries no owner field.
- Reload: an edited entry reconnects only after a reload of that entry (the hub's `POST /api/servers/<name>/reload` route or the UI); this touches only that entry.
- Hub container recreation interrupts every hub entry for the hub's start time (about 30 s in the live check). Entries and owners live in the hub's persisted settings and return; the HTTP service keeps running and the hub reconnects. For stdio, the uv tree under `/app/data/wled-mcp-uv/` and the data directory survive on persistent storage, so the entry restarts without downloading again. Recreating the hub is a hub operation, never part of the wled-mcp update, rollback or removal procedures.
- Through the hub's MCP endpoint, `ping` and `tools/list` are answered by the hub itself and do not reach or measure a stdio server process.
- Rate limit: MCPHub 1.2.1 returned HTTP 429 after about 200 requests within its window (second #12 run); load through the hub is bounded by that limit, not by the server.

### Installing from the MCPHub Registry tab

The MCPHub build observed (Install dialog of a Registry card, under Packages, for administrators) does not produce a runnable entry from the registry listing in its form with package arguments (published before #312): it prefixes argument names that already start with `--` with another `--`, leaves `{config_path}` and `{data_dir}` unresolved and omits the runtime arguments. Other hosts may differ; this is a note about that build, not a claim that anything was fixed upstream. Before saving, edit the dialog: command `uvx`; arguments, one per field, `--isolated`, `--python`, `3.13`, `wled-mcp@<version>` (the listed version), `--transport`, `stdio`, `--config`, `<absolute path of your devices.toml inside the hub container>`, `--data-dir` and `<writable directory inside the hub container>`. Container paths, uv variables and a complete entry are in [stdio via uvx](#stdio-via-uvx-register-update-rollback-rebuild-removal). The corrected entry has not been started inside MCPHub yet.

The listing of the next published release has no package arguments but three optional environment variables ([#312](https://github.com/descipar/wled-mcp/issues/312)). Fill either `WLED_MCP_CONTROLLER_ADDRESS`, or `WLED_MCP_CONFIG` together with `WLED_MCP_DATA_DIR` (container paths), and leave the rest empty. From the MCPHub source and local runs, not observed in a hub: the dialog still omits the runtime arguments, so add `--isolated`, `--python`, `3.13` before the package.

## HTTP service: update, rollback, recreation, removal

All commands are scoped to the `wled-mcp-http` project and the `wled-mcp` service; none restarts, recreates or removes the hub or its network.

- Update: stage and build the new version (release or non-release), keep the previous image and release directory, change `image:` in `compose.yaml`, then `docker compose -p wled-mcp-http -f compose.yaml up -d --no-deps wled-mcp`. Repeat `ps`, `logs` and the authenticated `ping`; the hub reconnects without replaying writes. After an update from a build older than the `correlation_id` of #119 (see [#130](https://github.com/descipar/wled-mcp/issues/130)) the hub rejects every response with "data must NOT have additional properties": the old tool-list schema forbids unknown envelope properties, the server since #119 adds `correlation_id`, and the hub validates against its cached list (pre-#119 schemas also lack `STORAGE_FAILED` and `ACCESS_DENIED`). Reload or refresh the hub entry (cleared after about a minute once; other clients may cache longer); no server change is needed. Tagged releases already serve `correlation_id`, and the schema from the first release after 0.1.1 on (the #130 change, see the [CHANGELOG](../CHANGELOG.md)) allows additional envelope and error properties, so later additive fields do not recur. Fields inside `data` are not affected.
- Rollback: set `image:` back to the previous tag (rebuild it from the retained release directory if removed) and run the same `up -d --no-deps wled-mcp`. Configuration is never migrated in place; snapshot local data before any future schema change. Rolling back code does not restore device state: restore it from the snapshots if needed. Back up `compose.yaml`, the inventory and the data directory first (files belong to the container UID and the backups folder is mode 0700, so archive with root), repeat `ps`, `logs` and `ping` afterwards and check that no data or inventory format changed between the releases (the CHANGELOG says so; an older server rejects a newer format). A release that was never staged is staged first. One rollback between two releases (no format change) was run on a deployed target with identical data checksums before and after and read calls only ([validation/releases.md](validation/releases.md#3-upgrade-and-rollback-evidence)). A hub may keep an older tool list cached after a rollback to a release with fewer tools (not observed). Updating or rolling back never reinstalls MCPHub ([DEC-037](DECISIONS.md#dec-037--no-mcphub-reinstall-in-project-steps)).
- Runtime recreation: data and inventory live in the bind mount and survive:

  ```text
  docker compose -p wled-mcp-http -f compose.yaml up -d --no-deps --force-recreate wled-mcp
  ```

  An image rebuild uses the same staged directory and pinned digest; re-run the checks.
- Credential rotation: replace the secret file, recreate the service as above, update the hub header. The credential is shared: whoever holds it has the whole profile's reach (no per-credential scopes), so rotate it when a holder should lose access.
- Stop without removal: `docker compose -p wled-mcp-http -f compose.yaml stop wled-mcp` (graceful SIGTERM, up to 130 s).
- Removal of only this service, as separate steps: remove the hub entry in MCPHub; then

  ```text
  docker compose -p wled-mcp-http -f compose.yaml rm --stop --force wled-mcp
  docker image rm wled-mcp:<image-tag>
  ```

  Deleting `data/wled-mcp` is a further explicit decision; backups are never pruned by update, rollback or removal.

## stdio via uvx: register, update, rollback, rebuild, removal

The hub entry ([mcphub.example.json](../examples/mcphub.example.json)) runs the staged wheel with the exported constraints; every argument is a separate array element:

```text
uvx --isolated --python 3.13 \
  --constraints /app/binaries/wled-mcp/REPLACE_WITH_VERSION/requirements-runtime.txt \
  --from /app/binaries/wled-mcp/REPLACE_WITH_VERSION/wled_mcp-REPLACE_WITH_VERSION-py3-none-any.whl \
  wled-mcp --transport stdio --config /app/data/wled-mcp/config/devices.toml \
  --data-dir /app/data/wled-mcp
```

- `--constraints` pins every runtime dependency to the locked graph (uvx does not read `uv.lock`); `--python 3.13` matches `requires-python`; `--isolated` prevents reuse of a separately installed `wled-mcp` tool.
- The entry's `env` sets `UV_CACHE_DIR`, `UV_TOOL_DIR` and `UV_PYTHON_INSTALL_DIR` under `/app/data/wled-mcp-uv/`, a persistent tree separate from the data directory, so a cache rebuild never touches inventory or backups.
- stdio passes no HTTP option and no credential, opens no listener; stdout carries protocol only, diagnostics go to stderr.
- Verify in the hub container: `uvx` present, the release directory and `/app/data/wled-mcp/config/devices.toml` mounted persistently, the data directory existing and writable by the hub's process user, and outbound package-index access on first launch (or an offline wheelhouse).
- `REPLACE_WITH_VERSION` is the release directory name, for a non-release build including its label (for example `1.2.3+g0123456789ab`); the wheel name carries the same version.
- Update: stage the new version directory, change the version in `--constraints` and `--from` together, restart only this hub entry. Keep the previous directory.
- Rollback: point both paths back to the previous directory and restart only this entry. This does not restore device state.
- Environment rebuild after a hub image, Python or architecture change: relaunch the entry; if it fails to start, stop it, delete only `/app/data/wled-mcp-uv/cache` (never `/app/data/wled-mcp`), relaunch and repeat the read-only checks.
- Removal: delete this single hub entry. Release directory, uv tree and data directory go only as separate explicit steps; backups are never pruned.

The distribution check runs this exact argument list through uvx with local paths.

Host-owned lifecycle: the host starts and stops the subprocess and may not drain in-flight calls. In the second #12 run, disabling the entry closed the connection at once: in-flight calls got a "Connection closed" protocol error, later calls "Tool not available", and the process was gone after about 0.9 s ([VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-run-2-2026-11-06)). A write cut off this way may have been applied while the client sees only an error; read the state with `wled_get_state` (or the preset list) before retrying, and stop or disable the entry only when no write is in flight. ISSUE-12-DEC-006 accepts this as a documented limitation of stdio mode; Streamable HTTP is preferred where in-flight calls must drain.

## Changing the inventory

The inventory file is read at startup in both modes. A hand edit takes effect through a restart after `wled-mcp config validate` has accepted the file (DEV-03); there is no in-process reload for hand edits (ISSUE-16-DEC-001, closing the deferral of ISSUE-13-DEC-001).

Milestone M8 (released; [contract/discovery.md](contract/discovery.md), DEC-035) adds two tools that change the inventory themselves: `wled_add_device` adds one verified controller and `wled_set_discovery_ranges` replaces the stored discovery ranges. Both are `manage`-class configuration writes (profile `full` only, confirmed by the MCP client, no approval inside the plugin) through the shared inventory writer (lock, `.bak`, atomic replace, validation), take effect by in-process reload without a restart in stdio and HTTP, and never write to a device. A hand edit made after the server started is not picked up: the next tool write refuses with `INVENTORY_CONFLICT` (`file_changed`) and leaves the file alone, so restart after a hand edit.

1. Keep a copy of the working file in the same config directory, for example `devices.toml` -> `devices.toml.previous` (`./data/wled-mcp/config/` next to `compose.yaml` for HTTP, `/app/data/wled-mcp/config/` in the hub container for stdio).
2. Edit `devices.toml`, or append a device with `wled-mcp config add-device --config <abs> --device-id ... --device-name ... --base-url ...` ([CLI](contract/cli.md#config-add-device)). Use synthetic or reserved names when sharing, for example `base_url = "http://wled-desk.example"`.
3. Validate with the startup validator, without contacting a device: `wled-mcp config validate --config <abs> --data-dir <abs>`. For HTTP, run it in the image: `docker compose -p wled-mcp-http -f compose.yaml run --rm wled-mcp config validate --config /app/data/wled-mcp/config/devices.toml --data-dir /app/data/wled-mcp`; for stdio, use the hub entry's `uvx ... wled-mcp` command with `config validate` instead of the serve options. Restart only when it exits 0; otherwise fix the named entries (for example `devices[1].base_url: invalid`) or restore the copy.
4. Restart only this server, when no write is in flight:
   - Streamable HTTP: `docker compose -p wled-mcp-http -f compose.yaml restart wled-mcp`, then repeat `ps`, `logs` and the authenticated `ping`.
   - stdio via uvx: restart only this hub entry (the hub does not drain in-flight calls on stop, ISSUE-12-DEC-006).
5. Confirm with `wled_list_devices`, or run `wled-mcp doctor` with the same paths.

An invalid file never partially replaces the inventory: startup stops with exit code 2 before listening or writing to the data directory, stderr carries `Startup configuration error: ...`, and a rejected entry is named by position and field only (for example `devices[0].id: missing`); values, URLs and credentials are not echoed (tests `tests/test_bootstrap.py::test_invalid_configuration_is_safe`, `test_console_names_rejected_device_entry_without_values` and `test_console_rejects_non_canonical_ipv4_host_without_echo`). The server is unavailable until fixed or rolled back (an HTTP container with `restart: unless-stopped` keeps restarting); step 3 finds the same problems before the restart.

Rollback: copy `devices.toml.previous` back and restart the same way, then confirm with `wled_list_devices`. Snapshots stay under `backups/<device_id>/`; a changed device `id` does not move the snapshots of the old ID.

## Setup and diagnostics

Run the `config` commands and `doctor` as the service user (or in the image), so file modes and the backups writability check reflect what the server sees.

- `wled-mcp config init --config <abs> [--device-id ... --device-name ... --base-url ...]` writes a new schema 1 inventory and nothing else; it refuses an existing file unless `--force` is given. Create the data directory yourself.
- `wled-mcp config validate` checks a file as described above.
- `wled-mcp doctor --config <abs> --data-dir <abs>` reports runtime, configuration, storage and per-device results (reachability, firmware tier, unknown capabilities) with fixed codes and actions; it only reads. `--offline` skips device reads, `--endpoint <url>` also checks a running HTTP service (credential from `WLED_MCP_HTTP_TOKEN` or `--http-token-file`), `--export` prints a sanitized JSON summary for a report.
- `wled-mcp discover [--config <abs>]` sends up to 3 mDNS rounds, verifies each answer with one read-only `GET /json/info` (RFC 1918, port 80) and lists the answers with a suggested `base_url` and the matching `config add-device` command. It runs only when invoked, writes nothing and sends no write to any device. With `--config` it also probes the stored `[discovery].ranges` by unicast; from a container that path can work where mDNS sees nothing. Multicast does not cross VLANs or routed subnets, firewalls may block it, and a container on a Docker bridge usually sees no answers; `network_mode: host` would help but removes the service's network isolation, so the documented deployment does not use it: run `discover` on the host or skip it. The suggested URL uses the IPv4 address (container resolvers usually cannot resolve `.local`); reserve it in DHCP. Adding a controller by address always works without discovery.

From M8 an agent can also discover controllers through the MCP tool `wled_discover_devices`, in stdio and HTTP ([contract/discovery.md](contract/discovery.md)), only on an explicit call, never at startup. Both methods are read-only:

- mDNS: every announced private host is verified on port 80 with one `GET /json/info`.
- Unicast: one `GET /json/info` to each host of each range stored with `wled_set_discovery_ranges` (or `[discovery] ranges` in the inventory). Only RFC 1918 ranges, at most a /24 each and a few ranges, with fixed timeouts and concurrency; no parameter, key or environment variable raises these caps, and nothing is scanned that was not configured.

mDNS uses one local RFC 1918 address: by default the source address the OS picks for multicast, or the one set by hand in
the inventory ([contract](contract/discovery.md#interface-selection-mdns); restart after the edit):

```toml
[discovery]
interface = "<local address of this host>"
```

Set it on a multi-homed host (a second network, a private VPN that holds the default route); other interfaces are not
searched, use unicast ranges for other subnets. In a container the address must be one of the container, not of the host;
an address that does not exist there shows `interface_unavailable`. A build older than 0.6.0 rejects the key at startup
(exit 2). Host names in the inventory are resolved by the OS resolver of the server's context. To read only the
configured controllers, pass `configured_only` to the tool or `--configured-only` to `wled-mcp discover`; the mDNS query
is still multicast to the segment ([reach](contract/discovery.md#configured-only-run)).

In a container on a Docker bridge network mDNS usually sees nothing; the report says so and does not claim that no controller exists. The unicast probe works only if the container can route to the LAN range (host network setup, firewall or VLAN rules; not assumed). Docker Desktop on macOS runs containers in a VM: treat mDNS as unavailable and expect unicast reach to depend on the VM's networking. Both facts were checked once on 2026-11-20 on Docker Desktop for macOS with a default bridge network: mDNS saw no responder, and the unicast probe of a configured /24 reached the test controller ([validation/m7-m8.md](validation/m7-m8.md#live-runs-2026-11-20)). That is one environment; others can differ.

M8 is part of the release described in the [changelog](../CHANGELOG.md); the release record is in [validation/releases.md](validation/releases.md#release-041-milestones-m7-and-m8-and-all-work-merged-since-040). Deploying a version that contains M8 stays an owner-gated step of its own.

Commands, exit codes and the export allowlist: [contract/cli.md](contract/cli.md).

## Device restoration

Code update or rollback does not undo lighting or preset changes. Restoring a preset from a snapshot uses `wled_list_snapshots` and `wled_restore_preset` ([contract/presets.md](contract/presets.md#restore-wled_restore_preset)); the manual procedure in [TOOL-CONTRACT](TOOL-CONTRACT.md#snapshot-and-explicit-restoration) remains only for what the tool refuses. Any write to a device, including a restoration, is the operator's explicit request for the selected device. Snapshots stay under `/app/data/wled-mcp/backups/<device_id>/` in both modes.

## Persistent paths

- `/app/data/wled-mcp/config/devices.toml`: local inventory, not in Git. A read-only service can keep it read-only. Where it is written (`config add-device`, `config init --force`, and the M8 tools `wled_add_device` and `wled_set_discovery_ranges`) the directory must be writable by that user and mounted as a directory, not a single file (a read-only or single-file mount makes the M8 tools fail with `STORAGE_FAILED` and change nothing). A write replaces the file atomically, keeps one previous generation as `devices.toml.bak` and takes the lock file `.devices.toml.lock` in the same directory; keep both out of Git.
- `/app/data/wled-mcp/backups/<device_id>/<backup_id>.json`: persistent preset snapshots (directories 0700, files 0600, created on first snapshot; never in Git). The service user needs write access; keep the volume persistent and back it up. Snapshots are published with a hard link, so a filesystem without hard-link support makes every snapshot fail closed with `BACKUP_FAILED`. When the location is not writable the server prints one advisory line on stderr and still starts; `wled-mcp doctor` reports `BACKUPS_NOT_WRITABLE` (hard-link support is not checked, as that needs a write).
- `/app/data/wled-mcp/groups/<id>.json` and `/app/data/wled-mcp/scenes/<id>.json`: groups and scenes (directories 0700, files 0600, created on first save; never in Git); keep them on the persistent volume and back them up.
- `/app/binaries/wled-mcp/<version>/`: immutable staged release.
- stdio only: `/app/data/wled-mcp-uv/{cache,tools,python}`: uv environment, rebuildable.

Without an inventory file (`--controller-address` or a bare start, #307) there is no `devices.toml` to keep or back up, and the M8 tools that write it answer `STORAGE_FAILED` `no_inventory_file` (`wled_add_device persist=false` adds a controller for the process lifetime only and needs no file; its entries are lost at a restart, while the snapshots in the data directory stay). `--data-dir` may then be omitted: the server creates a per-user default directory (Linux `$XDG_DATA_HOME/wled-mcp` or `~/.local/share/wled-mcp`, macOS `~/Library/Application Support/wled-mcp`, Windows `%LOCALAPPDATA%\wled-mcp`) holding `backups/`, `groups/` and `scenes/` as above. A container has no meaningful per-user home and still passes an explicit `--data-dir` on its persistent volume ([contract](contract/address-start.md)).

Separate immutable code from mutable data and let each service user write only what it needs. A separate HTTP container does not inherit the hub's mounts or Python runtime. A virtualenv outside a container does not survive a base-image Python/ABI change: rebuild from the wheel and constraints, and never rely on a manually installed package in a disposable filesystem.

## Ordered integration procedure

1. Confirm deployment was requested, select HTTP-service or uvx/stdio mode, inspect the actual mounts/runtime/network/architecture and hub entry schema, and preserve the prior hub entry.
2. Build, check and stage the release; record version, source commit and artifact hashes.
3. Place the release directory and local config in persistent paths with permissions suitable for the service user; never print credentials.
4. From the actual execution context, read `/json/info` and `/json/state` only for selected configured controllers. Check DNS/IP/port reachability without changing network settings.
5. Start the HTTP service independently and verify its authenticated `/mcp` connection, or launch stdio via uvx. Check initialization, tool listing and a state read, then register the hub entry and repeat through the hub.
6. Verify the backups path is writable and persistent without a lighting write or preset delete.
7. Run only specifically authorized hardware-write scenarios; record restoration and residual limitations. For a visual brightness or transition check, first read the controller's power estimate (`leds.pwr` in `/json/info`) and stay below its current-limiter (ABL) cap; at the cap the limiter scales the output and a brightness change is barely visible ([VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-run-3-2026-11-06)).
8. Restart the HTTP service or stdio entry. Test reconnect, shutdown and recreation persistence when authorized; otherwise leave these items pending. Record which mode was exercised.

Neither mode requires public router forwarding. Plain HTTP is limited to an explicitly trusted isolated network; use HTTPS across an untrusted one. A full OAuth product and public endpoint remain outside v1.

## Operations record

Use [deploy/operations-record.template.md](../deploy/operations-record.template.md) per deployment and mode. Evidence from one deployment does not prove the other mode was deployed. Keep sensitive inventory outside Git and publish sanitized summaries only.

Measure idle RSS with `ps` on the container's process (PID from `docker inspect`): `docker stats` may report 0 B memory without the memory cgroup. Live-check measurements are in [VALIDATION.md](VALIDATION.md#issue-11-live-deployment-check-2026-11-06).

Resource measurements to collect on the actual target (moved to [#12](https://github.com/descipar/wled-mcp/issues/12) per ISSUE-11-DEC-008; HTTP-mode figures including CPU time per call are in [VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-2026-11-06), peak connections and hub-limited stdio figures in [VALIDATION.md](VALIDATION.md#issue-12-hardware-acceptance-run-2-2026-11-06)): start-to-ready time, idle RSS, RSS and CPU under N parallel `tools/call` and `ping`, latency percentiles for `tools/list` and a read, open sockets after clients disconnect, signal-to-exit time idle and with an in-flight call, peak concurrent connections, the largest legitimate request body (to confirm the 256 KiB bound) and Python/SDK/uvicorn versions and architecture.
