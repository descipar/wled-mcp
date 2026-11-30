# Start without an inventory file (ADDR-01 to ADDR-16, #307)

Contract for [issue #307](https://github.com/descipar/wled-mcp/issues/307), Backlog milestone (DEC-029). The server is
usable without a hand-made inventory file in three ways: the file (`--config`, unchanged), one operator-fixed startup
address (`--controller-address`) and a bare start (an empty inventory). Session-only enrollment of further controllers
(`wled_add_device` with `persist=false`) and its promotion to a persistent entry (`persist=true`) complete the contract.
**Not yet released:** all of it is on `main` and ships with the next release.

Decisions: [ISSUE-307-DEC-001](../decisions/m7-m8.md) (the owner wants the tool to work without an inventory; both
mechanisms; session enrollment in the profile `full` only; promotion keeps ID, locks and snapshots; snapshots go to the
data directory) and [ISSUE-307-DEC-002](../decisions/m7-m8.md) (owner-confirmed details D1 to D5). DEC-035 and
ISSUE-203-DEC-001 stay unchanged. Both transports share these rules. The contract names no concrete addresses (DEC-005).

## Status

| Part | Scope | Status |
| --- | --- | --- |
| 1 | ADDR-01 to ADDR-08, ADDR-14 (startup half), ADDR-15 (`wled_set_discovery_ranges`), ADDR-16 | implemented |
| 2 | ADDR-09 to ADDR-13, ADDR-14 (session half), ADDR-15 (`wled_add_device persist=true`) | implemented |

`wled_add_device` has the optional `persist` (default `true`). With `persist=true` it writes the inventory file as before
(so without a file it is refused like `wled_set_discovery_ranges`, ADDR-15); with `persist=false` it adds a session
entry (see [Session enrollment and promotion](#session-enrollment-and-promotion)).

## Requirements

"Owner-confirmed" marks ISSUE-307-DEC-002 (D1 to D5), "confirmed" a point of ISSUE-307-DEC-001 or the issue text,
"proposed" an agent proposal that review may adjust.

| ID | Statement | Basis | Part |
| --- | --- | --- | --- |
| ADDR-01 | The server starts without an inventory file in two further forms. With one operator-fixed controller address, it serves that controller. With neither file nor address (bare start), it serves an empty inventory. Every device-targeted tool still takes `device_id`. | confirmed; bare start owner-confirmed (D1) | 1 |
| ADDR-02 | The address comes from the serve option `--controller-address` or the environment variable `WLED_MCP_CONTROLLER_ADDRESS` (the option wins; an empty variable counts as unset, an empty option is invalid). It is read once at startup and is fixed for the process lifetime. It is not a tool parameter, and no tool, resource, reload or discovery call can change or remove it. | fixed and not a parameter: confirmed; names owner-confirmed (D5) | 1 |
| ADDR-03 | The accepted form is `host[:port]` (HTTP implied): an IPv4 address or a DNS name. The value is checked with the inventory's `Device.base_url` validator on `http://<value>`. A scheme, userinfo, path, query, fragment, IPv6 literal, whitespace or non-ASCII is rejected, and so is a port with a leading zero or that is empty, zero or above 65535 (the rule of `wled_add_device`: `host:080` is refused, never stored as an alias of port 80). The numeric-last-label rule rejects `127.1`, `0x7f.1` and `2130706433`. A startup error names the option or variable only and never echoes the value. There is no RFC 1918 restriction, because the operator chooses the target as in the file. | owner-confirmed (D2) | 1 |
| ADDR-04 | The device ID and name are derived without any network access. ID: `wled-` plus the lowercase slug of the host (non-alphanumerics become `-`, runs collapsed, edges trimmed), `-<port>` appended for a port other than 80, and truncated to 64 characters with an 8-hex SHA-256 suffix when longer. Name: the fixed text `WLED controller`. No `mac` and no `max_class`. | owner-confirmed (D4) | 1 |
| ADDR-05 | Startup performs no DNS lookup, probe or other device or network access. An unreachable or non-WLED address is reported by the existing read-only paths (`wled_list_devices probe=true`, `wled_get_state`, `wled_get_service_status`), never assumed to be WLED. | confirmed (issue text) | 1 |
| ADDR-06 | `--config` (or `WLED_MCP_CONFIG`) together with `--controller-address` (or its variable) is a usage error. Exit code 2, fixed message, no file touched. | proposed | 1 |
| ADDR-07 | When there is no file (address or bare start) and `--data-dir` (or `WLED_MCP_DATA_DIR`) is omitted, a per-user default directory is used and created at startup. An explicit path keeps working unchanged and must already exist. With `--config`, `--data-dir` stays required as today. Location, creation and failure behavior: see [Default data directory](#default-data-directory). | owner-confirmed (D3) | 1 |
| ADDR-08 | Both transports behave identically. For HTTP the bearer token and the Host/Origin rules stay mandatory and unchanged. `--profile` and `--tool-groups` work without a file (defaults `full` and `all`). | existing v1 scope | 1 |
| ADDR-09 | `wled_add_device` gains an optional `persist` (boolean, default `true`, so omitting it is byte-identical to today). With `persist=false` it adds a session entry. The call verifies with one `GET /json/info`. The address must be an RFC 1918 IPv4 literal on `http`. Nothing is written to a file, and the entry takes effect immediately with no reload. It is class `manage`, registered only in the profile `full` and the group `discovery`, and needs MCP-client confirmation. | confirmed (points 1 and 2); `persist` shape owner-confirmed (D5) | 2 |
| ADDR-10 | A session entry is a full inventory entry. Locks, ceilings, caches, signals, groups, scenes, zones and snapshots all key on its ID. Without `device_id`, its default ID is `wled-<12 hex digits of the verified MAC>`. Duplicate ID, normalized address or MAC (DISC-08) are refused across the union of file, startup and session entries, and nothing is overwritten. | partly confirmed; ID rule owner-confirmed (D4) | 2 |
| ADDR-11 | **Promotion.** `persist=true` for an address that matches a session entry, with the verified MAC equal to the session entry's MAC, writes one `[[devices]]` entry with the session ID and `mac` and removes the session status. The ID and the lock object are kept. `device_id` must be omitted or equal to the session ID, otherwise `INVENTORY_CONFLICT` with `data.conflict` `session_id`. `name` defaults to the session name. A MAC mismatch at that address, or the same MAC at another address, is `INVENTORY_CONFLICT` `mac`, and nothing is rewritten. A failed write keeps the session entry in effect. | confirmed (point 3); conflict codes proposed | 2 |
| ADDR-12 | Snapshots of a session controller are written to `<data-dir>/backups/<device_id>/` like any other device. There are no in-memory-only snapshots. | confirmed (point 4) | 2 |
| ADDR-13 | At most 16 session entries and at most 256 entries in total. The cap violation is `VALIDATION_ERROR` with `data.reason` `session_limit` (a persistent enrollment that would exceed the 256 total uses `inventory_limit`). No in-process removal exists. A restart drops all session entries. | proposed | 2 |
| ADDR-14 | `wled_list_devices` entries gain `origin` (`file`, `startup` or `session`). `wled_get_service_status` gains `service.inventory_source` (`file`, `address` or `none`) and `access.devices[].origin`. Neither field contains an address or URL. Session and startup entries count as inventory for discovery: candidates matching them are `known`, and proposed ranges include their /24 but are never probed. | proposed | 1 (startup), 2 (session) |
| ADDR-15 | Without a file, `wled_add_device persist=true` and `wled_set_discovery_ranges` fail with `STORAGE_FAILED` and `data.reason` `no_inventory_file`. The refusal comes before any network read, and nothing is created. `persist=false` needs no file. | proposed | 1 (`wled_set_discovery_ranges`), 2 (`persist=true`) |
| ADDR-16 | Unchanged safety invariants: no host or URL parameter on any device tool, the DISC-05 hard caps, no device write at startup or enrollment, no secrets on stderr, stdout reserved for stdio MCP. Errors and the `origin` and `inventory_source` fields never echo an address, but the startup ID `wled-<host slug>` (ADDR-04) is derived from the host, so the host appears in it wherever the ID does: tool results, the `device_id` of every call-log line on stderr and the data paths (`backups/<id>/`, groups, scenes). | confirmed | 1 and 2 |

## Start forms

| Form | Command | Inventory | `inventory_source` |
| --- | --- | --- | --- |
| File | `wled-mcp --config <abs> --data-dir <abs>` | the TOML file (unchanged) | `file` |
| Address | `wled-mcp --controller-address <host[:port]>` | one entry derived from the address | `address` |
| Bare | `wled-mcp` | empty | `none` |

- **Precedence.** An option wins over its environment variable. A configuration file (option or `WLED_MCP_CONFIG`)
  together with an address (option or `WLED_MCP_CONTROLLER_ADDRESS`) exits 2 with a fixed message that names the options
  and variables; the file is never opened.
- **Bare start.** One fixed stderr advisory is printed (no path, no value): `Notice: no inventory file and no controller
  address; the inventory is empty. Pass --controller-address or --config to serve a controller.` The inventory can
  then be filled by session enrollment (`wled_add_device persist=false`).
- **Startup entry.** `id` and `name` follow ADDR-04, `base_url` is `http://<value>` as given. It has no `mac`, no
  `max_class` and no `[access]` table; `--profile` and `--tool-groups` apply, with the defaults `full` and `all`. The
  other settings are the defaults of a file without those tables.
- **No file to write.** `wled_set_discovery_ranges` and `wled_add_device` with `persist=true` fail with
  `STORAGE_FAILED`, `data.reason` `no_inventory_file`, `application` `not_attempted`, before validation, any network read
  or a dry run. `wled_add_device persist=false` works without a file.
  Discovery without stored ranges runs mDNS only; `unicast` is reported as skipped with `no_ranges_configured`
  (DISC-06). Ranges cannot be stored without a file; they come from the inventory file only.
- **Subcommands are unchanged.** `config`, `doctor` and `discover` take no address option and ignore
  `WLED_MCP_CONTROLLER_ADDRESS`. A serve option before a subcommand stays a usage error.

## Default data directory

Used only for a start without a file when no data directory is given. With `--config` an explicit absolute `--data-dir`
stays required, and an explicit path (option or `WLED_MCP_DATA_DIR`) keeps its rules in every form: absolute and already
existing.

| Platform | Directory |
| --- | --- |
| Linux and other POSIX | `$XDG_DATA_HOME/wled-mcp` when that variable is an absolute path, else `~/.local/share/wled-mcp` |
| macOS | `~/Library/Application Support/wled-mcp` |
| Windows | `%LOCALAPPDATA%\wled-mcp` |

- The directory is created at startup after every other check has passed, so a refused start creates nothing. Parent
  directories are created as needed; a new leaf gets mode 0700 on POSIX. An existing directory is used as it is and its
  permissions are not changed; on POSIX one that has group or other permission bits (for example 0755) is flagged
  with one fixed stderr advisory (no path) so the user can restrict it or pass `--data-dir`. Windows ACLs are not
  inspected.
- A location that cannot be determined (no home, no absolute `LOCALAPPDATA`), an existing non-directory or a creation
  failure is a startup error (exit 2) that tells the user to pass `--data-dir`; the message contains no path.
- The resolver is a pure function over the environment, the platform name and the home directory
  (`address_start.default_data_dir`), so every platform's rule is testable on any operating system. Standard library only.
- Snapshots, scenes, groups and signal data live under this directory as for any data directory.

## Session enrollment and promotion

`wled_add_device` with `persist=false` (ADDR-09 to ADDR-13) adds one controller for the process lifetime:

- **Same verification, no file.** The request rules, the one `GET /json/info` and the caps are those of the persistent
  call ([discovery](discovery.md#wled_add_device)): an RFC 1918 IPv4 literal on `http`, any port from 1 to 65535, a WLED
  answer, `expected_mac` honored. Nothing is written (no inventory file, no `.bak`, no lock file) and no reload happens;
  the entry is in effect when the call returns. It is class `manage`, needs the client's confirmation and is registered
  only in the profile `full` with the group `discovery`; `control`, `read-only` and a group selection without
  `discovery` do not register the tool at all (`Unknown tool`), so `persist=false` cannot be reached there.
- **A full inventory entry.** It has an ID, name, address and the verified `mac`, no `max_class` (the profile ceiling
  applies). Per-device locks, caches, signals, groups, scenes, zones and snapshots key on the ID like any entry.
  Without `device_id` the ID is `wled-<12 hex digits of the MAC>` (D4); the controller's name does not enter it, so a
  different controller never inherits another's snapshots after a restart and the same controller (any address) gets
  the same ID again. The ID therefore contains the MAC digits and is shown wherever IDs are; it is the one place a MAC
  appears in errors and the call log (a successful call also returns the exact entry, `mac` included, as for any
  enrollment).
- **Union checks.** Duplicate ID, normalized address or MAC (DISC-08) are refused across the file entries, the startup
  entry and the session entries, in the order `id`, `base_url`, `mac`, with `INVENTORY_CONFLICT`, `data.conflict` and
  `data.known_device_id`; an ID or address conflict is found before any read, a MAC conflict after it. The check is
  repeated under the inventory lock when the entry is added, so a concurrent enrollment or reload cannot slip a
  duplicate in. Nothing is overwritten.
- **Limits.** At most 16 session entries and 256 entries in total (file plus startup plus session):
  `VALIDATION_ERROR`, `data.field` `persist`, `data.reason` `session_limit`, before any read; a persistent enrollment
  that would exceed 256 gets `inventory_limit`. There is no tool that removes a session entry; a restart drops them
  all. The server writes one fixed stderr line per session enrollment with counts only (for example `session
  enrollment: 1 of 16 session controllers, 3 in total; process lifetime only, nothing written`), no address, MAC or name.
- **Result.** `data` holds `entry`, `verified`, `inventory_size` (the union), `reloaded` false, `written` false,
  `persisted` false and `promoted` false. `dry_run` reads once, runs the same checks and adds nothing.
- **Promotion.** `persist=true` for the address of a session entry whose verified MAC equals the session entry's MAC
  writes one `[[devices]]` entry with the session ID, the session name (unless `name` is given) and the `mac` through
  the shared writer, and the entry stops being a session entry (`persisted` true, `promoted` true, `origin` `file`).
  The lock object is kept, so a running call stays serialized, and the snapshots under `<data-dir>/backups/<id>/` stay
  attached. `device_id` must be omitted or equal to the session ID (`INVENTORY_CONFLICT`, `data.conflict`
  `session_id`, before any read). Another controller answering at that address, or the session MAC at another address,
  is `INVENTORY_CONFLICT` `mac`; the session entry is never rewritten. Any failure (`STORAGE_FAILED`, `file_changed`, a
  reload failure with the file restored) leaves the session entry in effect, because the session view is replaced only
  after the file was written and the reload applied.
- **Reload.** Session entries survive every in-process reload (`wled_set_discovery_ranges`, a persistent enrollment).
  A reload whose file entry collides with a session entry by ID of a different controller, by address or by MAC is
  refused before the view changes (`INVENTORY_RELOAD_FAILED`, stage `reload`, previous file restored). Reads and
  updates of the inventory view are serialized by a lock, because the reload runs in a worker thread and a session add
  on the event loop.
- **Snapshots.** They are written to `<data-dir>/backups/<id>/` like any device's (ADDR-12); none is kept in memory
  only. After a restart the entry is gone (`UNKNOWN_DEVICE`) and the files stay; enrolling the same controller again
  reattaches them by the shared ID.
- **Discovery.** Session entries count as inventory (ADDR-14): matching candidates are `known`, their /24 is proposed
  and never probed.

## Security notes

- **Operator-fixed target.** The address is the operator's choice, as an inventory entry is. It is read once, is not a
  tool parameter and cannot be changed by any call. Loopback, link-local and public addresses are accepted (D2); this
  is an operator-trusted option, not a client-controlled one. No tool takes a host or URL for a device operation.
- **Fixed client rules.** The device client keeps its rules for every entry: fixed endpoints, no redirects, no proxy
  environment, no credentials. A DNS name is resolved by the HTTP client per request without pinning, so rebinding of an
  operator-owned name is the same as for a file entry.
- **No echo, no startup access.** Errors name the option or variable only. Startup resolves no name and sends no
  request. The status and list fields `origin` and `inventory_source` contain no address, but the startup ID is derived from the host (D4), so the host is visible in results, call logs and data paths wherever the ID is; do not treat the ID as private.
- **Known limits (ISSUE-307-DEC-002).** A startup entry is identified by its address: an IP address reassigned to
  another controller inherits the old ID's data (snapshots, groups, scenes). A controller reachable under two names (a
  DNS-named entry and the same controller enrolled by IP address later) is caught only when the earlier entry stores a
  MAC, which a startup entry does not (the #264 and #265 limitation).
- **Session entries (Part 2).** They add no reach beyond a persistent enrollment (the same RFC 1918 IPv4 literal, any
  port, one GET, client confirmation, `full` only). New is a writable target for the process lifetime with no file
  trace. The mitigations are the cap of 16, the per-enrollment stderr line and this documentation. An HTTP service
  shares one session list across all its clients, and no tool removes an entry before a restart. The one-controller
  under two names limit above also applies: a DNS-named startup or file entry without a stored MAC and the same
  controller enrolled by IP gets two IDs and two locks, so concurrent writes are not serialized between them.
- **Probe versus status.** `wled_list_devices probe=true` checks the answer for a WLED firmware identity and reports a
  non-WLED answer as `failed`. The status tool reports the last observed transport outcome and never claims health; a
  device not yet observed is `unknown`.

## Acceptance scenarios

All are mocked (`tests/network_guard.py`, `httpx.MockTransport`, a patched `enroll_tools.fetch_info`); CI contacts no
device. Part 1 evidence is in `tests/test_address_start.py`, Part 2 evidence in `tests/test_session_enrollment.py`.

| ID | Scenario | Covers | Part |
| --- | --- | --- | --- |
| ADDR-T01 | Start forms: a valid IPv4 address and a DNS name each list exactly one device with the derived ID, name and `origin` `startup`; a bare start lists none, prints one fixed stderr advisory and creates no inventory file; the default data directory is created (mode 0700 on POSIX); an explicit missing directory and `--config` without `--data-dir` are exit 2. | 01, 04, 07, 14 | 1 |
| ADDR-T02 | Invalid values give exit 2 without echo (userinfo, path, query, fragment, scheme, bad ports, bad labels, non-canonical numeric hosts, IPv6, whitespace, control and non-ASCII characters, empty and over-long values); the environment form names only the variable. | 03 | 1 |
| ADDR-T03 | Conflicting sources (option plus option, option plus `WLED_MCP_CONFIG`, variable plus variable) exit 2 with the fixed message; a serve option before a subcommand is a usage error. | 06 | 1 |
| ADDR-T04 | No registered tool's input schema has a host, URL, address or endpoint property except `wled_add_device.base_url`; no operation changes or removes the startup entry. The only addition to `wled_add_device` is the optional boolean `persist`. | 02, 16 | 1 |
| ADDR-T05 | No contact at startup (network guard). `probe=true` against a failing mock reports `failed` with the error code; a non-WLED answer is not a healthy device. | 05 | 1 |
| ADDR-T06 | HTTP parity: address and bare start under `streamable-http` give the same tool descriptors as stdio; the token requirement stays (a missing token is exit 2). | 08 | 1 |
| ADDR-T07 | Session happy path under `--config` and under a bare start: listed with `origin` `session`, usable by state tools, a per-device lock exists, file bytes, mtime and the `.bak` and `.lock` files unchanged; `dry_run` adds nothing. | 09, 10 | 2 |
| ADDR-T08 | Gating: `control`, `read-only` and a tool-group set without `discovery` do not register `wled_add_device` (`Unknown tool`); `full` does, as `manage`. | 09 | 2 |
| ADDR-T09 | Duplicates across the union (session, file, startup by address, ID and MAC): `INVENTORY_CONFLICT` with the `conflict` kinds, nothing overwritten; the 17th session entry and the 256 total give `session_limit`. | 10, 13 | 2 |
| ADDR-T10 | Promotion: the file gains one entry with the session ID, name and `mac`; the lock object is identical; a call holding the lock across it completes; snapshots stay; `session_id` and `mac` conflicts; `STORAGE_FAILED`, `file_changed` and a reload failure leave the session entry in effect. | 11 | 2 |
| ADDR-T11 | A session entry survives unrelated reloads with its lock; a colliding reload fails with `INVENTORY_RELOAD_FAILED`, the file is restored and the session entry is kept. | 10, 11 | 2 |
| ADDR-T13 | Snapshots of a session controller are files under `<data-dir>/backups/<id>/`, survive a restart, and reattach when the same MAC is enrolled again. | 12 | 2 |
| ADDR-T14 | Concurrency: a session add and a reload in different threads lose no entry (the view lock is the authority); concurrent persistent and session enrollments lose none. | 10, 11 | 2 |
| ADDR-T12 | Without a file `wled_set_discovery_ranges` and `wled_add_device persist=true` give `STORAGE_FAILED` `no_inventory_file`; the verification read is not made and no file is created; `persist=false` works. | 15 | 1 (`wled_set_discovery_ranges`), 2 (`wled_add_device`) |
| ADDR-T15 | Discovery interplay: a startup entry makes matching candidates `known` and its /24 is proposed but never probed, and so does a session entry; without a file and without ranges discovery runs mDNS only. | 14 | 1 (startup), 2 (session) |
| ADDR-T16 | `inventory_source` and `origin` are present in the list and the status and contain no address of their own (the startup ID derives from the host and appears wherever IDs do; a session ID is `wled-<MAC>`). | 14 | 1 (startup), 2 (session) |
| ADDR-T17 | Regression: existing file starts behave as before (the existing suite, `test_readme`, docs checks). Omitting `persist` is byte-identical to `persist=true` (file and result). | 09, README | 1, 2 |

Related: [discovery](discovery.md), [cli](cli.md), [profiles](profiles.md), [diagnostics](diagnostics.md),
[INVENTORY-CLIENT](../INVENTORY-CLIENT.md), [QUICKSTARTS](../QUICKSTARTS.md).
