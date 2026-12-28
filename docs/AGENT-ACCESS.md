# Agent access: read-only by default, writes only in an authorized run

**Status: not active, not planned** ([ISSUE-284-DEC-002](decisions/m11.md)); kept as optional documentation. This page is the repo-side preparation of
[#284](https://github.com/descipar/wled-mcp/issues/284). Nothing described under "Owner runbook" has been
applied: no hub entry, client configuration, service or inventory was changed, and no live check of an agent
context was made. The page does not claim that any agent context is restricted today. The choices it leaves
open (Q1 to Q6) are listed at the end with coordinator-proposed defaults, not owner decisions
([ISSUE-284-DEC-001](decisions/m11.md)). All names, paths and addresses are synthetic placeholders; confirm
them on the actual installation, and never commit or print a token ([DEPLOYMENT.md](DEPLOYMENT.md)).

## What the server already enforces

The server enforces the access profile inside the process, identically for stdio and Streamable HTTP
([profiles](contract/profiles.md), "Enforcement"). Nothing new has to be built for this page.

- Profile `read-only` registers only the class `read`: 21 of the 46 tools at the time of writing. A write
  tool is absent from `tools/list`, and a direct `tools/call` of its name fails as an unknown tool
  (`-32602`) before any device or file access.
- Profile `control` is **not** read-only: its class writes live device output (`wled_set_state`,
  `wled_patch_segments`, `wled_replace_layout`, `wled_activate_preset`, scenes, zones, rooms, signals).
  A default agent context therefore needs `read-only`, not `control`.
- A per-device `max_class` in the inventory caps single devices; the effective class is the lower of
  profile and cap.
- `wled_discover_devices` stays in the read class: a bounded GET probe of the configured ranges, never a
  write ([DEC-035](DECISIONS.md)). `wled_add_device` and `wled_set_discovery_ranges` are `manage` and are
  not served by `read-only`.

Mock evidence in the repository (no device contacted): `tests/test_access_profiles.py` (read tools send no
POST, an excluded tool is an unknown tool before any I/O, the served list equals the profile expectation for
stdio and HTTP, device ceilings and write engines refuse a `read` call) and `tests/test_agent_access_docs.py`
(the examples on this page).

The 21 tools a `read-only` server lists (guarded against the tool registry by the test):

```text agent-readonly-tools
wled_list_devices
wled_get_service_status
wled_get_state
wled_get_effects
wled_get_palettes
wled_search_effects
wled_get_live_snapshot
wled_explain_lighting
wled_list_presets
wled_get_preset
wled_list_snapshots
wled_export_presets
wled_list_groups
wled_list_scenes
wled_plan_scene
wled_list_zones
wled_plan_zone
wled_preview_layout
wled_get_signal_status
wled_list_backups
wled_discover_devices
```

The 25 tools that must be absent (class `control` or `manage`):

```text agent-write-tools
wled_set_state
wled_patch_segments
wled_replace_layout
wled_activate_preset
wled_save_preset
wled_delete_preset
wled_delete_snapshots
wled_restore_preset
wled_store_preset
wled_save_playlist
wled_import_presets
wled_save_group
wled_delete_group
wled_save_scene
wled_delete_scene
wled_apply_scene
wled_apply_zone
wled_apply_room
wled_start_signal
wled_cancel_signal
wled_create_backup
wled_restore_backup_presets
wled_restore_backup_configuration
wled_set_discovery_ranges
wled_add_device
```

## The default agent context

Intended end state (not yet in effect): a default agent session reaches the WLED controllers only through
an entry that serves profile `read-only`. It can list devices, read state, presets, effects and palettes,
plan and preview, and discover. It cannot change a controller, a preset, a group, a scene or the inventory.
Routine lighting control stays with the operator's other clients.

Before the runbook is applied, an agent context may reach a writing entry, and the hardware gate in
[AGENTS.md](../AGENTS.md) is then a written rule, not a technical barrier.

A write run happens only in an explicitly authorized session ("Authorized write path" below). Agents never
change client, hub or credential configuration themselves.

## Mechanisms considered

| ID | Mechanism | Trade-off |
| --- | --- | --- |
| D1 (proposed default) | A second, read-only HTTP service (own Compose project, own token, same staged image) registered as its own hub entry; the agent context sees only that entry | Real server-side barrier, no code change, within the one-writer rule; two entries and two tokens to keep |
| D2 | stdio entry `wled-mcp --profile read-only` in the agent's client | No second service, but the inventory with controller addresses sits on the agent machine |
| D3 | Wait for per-endpoint tool sets ([#237](contract/per-endpoint-tool-sets.md)): one process, `/mcp` full and a narrower read-only path | Best long-term shape; not implemented, not scheduled |
| D4 | One writing entry plus client or hub deny rules for the write tool names | Soft: deny rules and hub hiding are host or hub behavior, not a server barrier; only as defense in depth on top of D1 |
| D5 | Restart the single service read-only by default and `control`/`full` only for write windows | Simple, but every client is read-only or writable at the same time |
| D6 | Network isolation: the agent host cannot reach the controllers | Hardest boundary, also covers a shell; an owner network change, optional |

The runbook below is written for D1 with the agent reaching the read-only service as in R3.

## Owner runbook (D1)

Performed by the owner, in this order. An agent runs none of it. Do not reinstall or recreate the hub; reload
only the single entry ([DEC-037](DECISIONS.md)).

**R0. Decide.** Answer or accept the defaults of Q1 to Q6 below. R3 needs the hub check described there first.

**R1. Read-only service.** In a new deployment directory (placeholder `/srv/wled-mcp-ro/`) copy
`examples/compose.http.example.yaml` as `compose.yaml` and change only:

- `name: wled-mcp-ro` and the service name `wled-mcp-ro`;
- the command, with the new authority and the profile (this block is checked by the test):

```text agent-readonly-example
wled-mcp --config /app/inventory/devices.toml --data-dir /app/data/wled-mcp \
  --transport streamable-http --host 0.0.0.0 --port 8000 \
  --allowed-host wled-mcp-ro:8000 --http-token-file /run/secrets/wled_mcp_http_token \
  --profile read-only
```

- the volumes: an own data directory and the writing service's inventory directory, mounted read-only
  (a directory mount, not a single file, because an inventory rewrite replaces the file):
  `./data/wled-mcp-ro:/app/data/wled-mcp` and `<writing-deployment>/data/wled-mcp/config:/app/inventory:ro`.
  If the service rejects a read-only inventory directory at startup, copy the inventory instead and re-copy it
  when the writing service's inventory changes. The directory `./data/wled-mcp-ro` must exist and be writable
  by UID 10001 (steps 2 and 3 of the quickstart below);
- a new token file `./secrets/wled_mcp_http_token`, generated as in the
  [HTTP quickstart](QUICKSTARTS.md#quickstart-streamable-http-service), distinct from the writing service's,
  readable by UID 10001;
- `image:` the tag of the already staged release; no new build.

The profile can also be fixed in the inventory of this service. A file used only by the read-only service has:

```toml agent-readonly-example
schema_version = 1

[access]
profile = "read-only"
```

(The device entries follow, as in [examples/devices.example.toml](../examples/devices.example.toml).) The
option `--profile read-only` overrides the file; use at least one of them.

Validate and start only this project:

```text
docker compose -p wled-mcp-ro -f compose.yaml config --quiet
docker compose -p wled-mcp-ro -f compose.yaml up -d --no-deps wled-mcp-ro
```

**R2. Hub entry.** In the hub's admin UI add a second entry, for example `wled-ro`: type `streamable-http`,
URL `http://wled-mcp-ro:8000/mcp`, header `Authorization: Bearer <ro-token>` (the hub does not expand
placeholders). The owner must be an admin user ([MCPHub notes](DEPLOYMENT.md#mcphub-notes)); reload only that
entry.

**R3. Keep the writing entry out of the agent context.** Check first whether the deployed hub can limit the
agent's endpoint or key to selected entries; this is unverified for the deployed build. The evidence is a
`tools/list` through exactly the endpoint the agent uses that lists no write tool. If the hub can do it, scope
the agent to `wled-ro`. If not, remove the writing WLED entry from the hub scope the agent uses and register
the read-only service directly in the agent's client at local scope (nothing committed), for example
`claude mcp add --transport http wled-ro http://<ro-service>/mcp --header "Authorization: Bearer <ro-token>"`,
leaving the writing entry to the owner's own clients. Direct registration needs more than the R1 service
provides: that service publishes no host port and accepts only the Host authority `wled-mcp-ro:8000`, so a
client on another host cannot connect or is answered with 403. The service must be reachable from the agent
host (a published port on a private interface, or the authenticating-proxy pattern of
[DEPLOYMENT.md](DEPLOYMENT.md#streamable-http-service-configuration), "Bind and allowlists"), and its command
needs one further `--allowed-host` entry for the exact authority the client uses (in addition to the checked
`wled-mcp-ro:8000` entry; the hub path does not need it). The bearer token then crosses that network path, so use
it only on a trusted private network. Deny rules for the writing entry's tool names in the
agent's client settings are an optional addition (soft; check the exact tool-name pattern first and back up the
settings file). They are not the barrier.

**R4. Cap the writing instance (recommended).** In the writing service's inventory set `max_class = "read"`
on every device except the designated test controller (this block is checked by the test). Follow
[Changing the inventory](DEPLOYMENT.md#changing-the-inventory): keep a copy of the working file first, edit,
validate with `wled-mcp config validate`, restart that service only when validation exits 0 (the cap is
restart-applied), and restore the copy if anything fails:

```toml agent-write-caps-example
schema_version = 1

[[devices]]
id = "bench"
name = "Example bench controller"
base_url = "http://192.0.2.10"

[[devices]]
id = "desk"
name = "Example desk"
base_url = "http://192.0.2.11"
max_class = "read"
```

A write session then cannot change any other controller, even if misdirected. Roll back by restoring the
copy and restarting.

**R5. Verify (read-only).** Two checks, neither sends a device request or a write:

1. The served list of the new service, from inside its container (the token is read from the mounted file and
   never printed):

   ```text
   docker compose -p wled-mcp-ro -f compose.yaml exec -T wled-mcp-ro python - <<'EOF'
   import json, urllib.request
   with open("/run/secrets/wled_mcp_http_token", encoding="ascii") as stream:
       secret = stream.read().strip()
   request = urllib.request.Request(
       "http://127.0.0.1:8000/mcp",
       data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
       headers={"Host": "wled-mcp-ro:8000", "Authorization": "Bearer " + secret,
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
   )
   with urllib.request.urlopen(request, timeout=5) as response:
       names = sorted(tool["name"] for tool in json.loads(response.read())["result"]["tools"])
   print(len(names))
   print("\n".join(names))
   EOF
   ```

   Expected: `21` followed by exactly the 21 names of the first list above, and none of the 24 names of the
   second list.
2. From the agent session after R1 to R4: list the WLED tools the session sees (expected: the same 21, no
   `control` or `manage` name) and call `wled_get_service_status` once (expected `access.profile` of
   `read-only`). If a write tool is visible, stop and report it; do not call it. Absence from the list is the
   observable fact, and calling a write tool to "prove" the refusal is not part of the check.

**Rollback.** Remove the hub entry `wled-ro` and the agent client entry; then
`docker compose -p wled-mcp-ro -f compose.yaml rm --stop --force wled-mcp-ro`; restore the backed-up client
settings and the previous hub scope. The writing service is untouched throughout. Never reinstall the hub.

## Authorized write path

A write run needs an explicit authorization naming the device or devices, the operation set and an expiry. The
coordinator records it as a bounded hardware-run decision (selected controller, fixed operation list, a
baseline to capture and restore, not reused for another run or milestone; the pattern of
[ISSUE-239-DEC-002](decisions/m10.md)).

1. Preferred (existing precedent): a local stdio build of the exact merged commit with profile `control` or
   `full`, a scratch data directory and a one-device inventory that the owner supplies for this run only
   (git-ignored, never committed). Read-only probes and `dry_run` first, a baseline snapshot, then restore and
   read-back.
2. Alternative: the owner enables the writing entry in the client configuration of that one session (a separate
   client configuration or profile, not committed), with the other devices capped at `read` (R4), and disables
   it afterwards.
3. After the run: delete the scratch inventory, remove or disable the write capability, repeat R5 check 2, and
   record counts and status in `docs/validation` without addresses or tokens.

## Limits

- **The barrier covers the MCP tool surface only.** A shell-capable agent that holds a controller address and
  has network reach to it can send a request to the controller directly, or start its own local
  `wled-mcp --profile full` build (the authorized live runs of #128, #134, #147, #238 and #239 used exactly
  such a local stdio build with a scratch inventory). The read-only profile does not stop that.
- What protects a shell-capable agent is therefore a second condition and not the server: the default agent
  environment holds no inventory with real controller addresses, and a write run starts only from an owner
  authorization that supplies them. Optionally the owner isolates the network (D6) so that only the services,
  not the agent host, reach the controllers.
- Hub tool hiding and client deny rules are not a barrier (hub behavior and host behavior; tool annotations
  are hints). Hub scoping of an endpoint is unverified for the deployed build; R3 asks for the evidence.
- A read-only context cannot do routine lighting control.
- Two services mean two tokens to rotate, both restart-based ([DEPLOYMENT.md](DEPLOYMENT.md)); the credential
  of each is one shared credential with the whole profile's reach.
- Do not run a second writing instance against the same controllers: the one-writer rule of
  [DEPLOYMENT.md](DEPLOYMENT.md#two-supported-modes) still holds; any number of read-only instances is fine.

## Open choices (coordinator-proposed defaults, not owner decisions)

| ID | Choice | Proposed default | Alternatives |
| --- | --- | --- | --- |
| Q1 | Barrier scope | MCP tool surface plus "default agent environment holds no real inventory" (S1) | S1 plus network isolation (D6, S2) |
| Q2 | Vehicle | D1, a separate read-only HTTP service and hub entry | D2 stdio, D3 wait for #237, D5 restart windows |
| Q3 | Reach from the agent client | Hub scoping if verified, otherwise register the read-only service directly in the agent client and drop the writing entry from its scope; deny rules only as an addition | |
| Q4 | Names | Project and service `wled-mcp-ro`, hub entry `wled-ro`, authority `wled-mcp-ro:8000`, a new token | any consistent set |
| Q5 | Caps on the writing instance | `read` on every device except the designated test controller | no caps |
| Q6 | Where a write run lives | Local stdio build with a scratch inventory (existing precedent) | Enable the writing entry for one session |
