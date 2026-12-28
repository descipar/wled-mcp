# Tool profiles and device ceilings (issue #20)

Contract for [issue #20](https://github.com/descipar/wled-mcp/issues/20) (S2-ACCESS-01 and
S2-ACCESS-02; scenario S2-T02). Enforcement is described here, diagnostics (correlation ID, logs,
status tool) in [diagnostics.md](diagnostics.md).
Decisions: [ISSUE-20-DEC-001](../decisions/stage-2.md#issue-20-dec-001--default-profile-device-restrictions-status-surface-classes)
(human: default `full`, per-device maximum class, vocabulary) and
[ISSUE-20-DEC-002](../decisions/stage-2.md#issue-20-dec-002--technical-defaults-td-20-1-to-td-20-15)
(coordinator, technical defaults). Evidence: [validation/stage-2-core.md](../validation/stage-2-core.md)
(mock and loopback only; no hardware claim).

The deployment, not the MCP host, selects what the server will do. Tool annotations stay hints;
the server enforces the profile and the device ceilings, identically for stdio and Streamable HTTP
and for all concurrent sessions of one process.

## Classes and profiles

`wled_discover_devices` (#200) is `read`; `wled_set_discovery_ranges` (#202) and `wled_add_device`
(#203) are `manage` ([discovery.md](discovery.md)). Both write the inventory file, so a server started without one
(`--controller-address` or a bare start, #307) refuses them with `STORAGE_FAILED` `no_inventory_file`; the profile
rules are unchanged ([address-start](address-start.md)). `wled_add_device` with `persist=false` (a session entry for
the process lifetime) is the same tool: also `manage`, registered only in `full` and the group
`discovery`, and the one `manage` call that needs no file.

Every tool has exactly one class, set on its `Operation` (`tool_class`, required, no default). The
class is the maximum over all argument combinations: `dry_run` does not lower it, so a preview of a
`manage` tool is still `manage` (TD-20-2). A read-only deployment previews through read-class plan
tools where one exists.

| Class | Meaning | Tools |
| --- | --- | --- |
| `read` | No live, storage or local file mutation | `wled_list_devices`, `wled_get_state`, `wled_get_effects`, `wled_get_palettes`, `wled_search_effects`, `wled_list_presets`, `wled_get_preset`, `wled_list_snapshots`, `wled_export_presets`, `wled_list_groups`, `wled_list_scenes`, `wled_plan_scene`, `wled_list_zones`, `wled_plan_zone`, `wled_preview_layout`, `wled_get_signal_status`, `wled_discover_devices`, `wled_list_backups` |
| `control` | Live device output only; never device storage or a local persistent artifact | `wled_set_state`, `wled_patch_segments`, `wled_replace_layout`, `wled_activate_preset`, `wled_apply_scene`, `wled_apply_zone`, `wled_apply_room`, `wled_start_signal`, `wled_cancel_signal` |
| `manage` | Device storage or local persistent artifacts | `wled_save_preset`, `wled_delete_preset`, `wled_delete_snapshots`, `wled_restore_preset`, `wled_store_preset`, `wled_save_playlist`, `wled_import_presets`, `wled_save_group`, `wled_delete_group`, `wled_save_scene`, `wled_delete_scene`, `wled_set_discovery_ranges`, `wled_add_device`, `wled_create_backup`, `wled_restore_backup_presets`, `wled_restore_backup_configuration` |

`wled_replace_layout` is `control` (ISSUE-20-DEC-001, D1): the live segment layout is device
output, although the call is destructive for the current layout. `wled_import_presets` and
`wled_restore_preset` are `manage` although they also change live output. Group and scene tools
that store or delete a definition file are `manage` ([groups-scenes.md](groups-scenes.md)); they
take no `device_id`, so only the registration filter applies. `wled_plan_scene` is `read`.
`wled_create_backup` and `wled_restore_backup_presets` (#347) are `manage` ([controller-backup.md](controller-backup.md));
create takes no `device_id` and checks the ceiling of each selected controller itself, restore is checked
against its target. `wled_restore_backup_configuration` (#348, [configuration-restore.md](configuration-restore.md)) is
`manage` and checked against its target. `wled_apply_scene` (#17) is `control`, applies through the write engines and calls
`Resources.require_access` in its preflight once per expanded device
([groups-scenes.md](groups-scenes.md#apply-wled_apply_scene)).

A delayed write has no request to inherit a class from. The temporary-signal task
([signals.md](signals.md#locks-and-access-context)) sets `control` explicitly for its whole life,
so its restore is checked as a `control` operation against the device ceiling and is never the
ambient "unknown, assume `manage`" case that a restricted deployment refuses.

Profiles are cumulative sets of classes:

| Profile | Classes registered |
| --- | --- |
| `read-only` | `read` |
| `control` | `read`, `control` |
| `full` (default) | `read`, `control`, `manage` |

A new tool is classified in its own pull request (`tests/tool_contract.py` and the `Operation`); a
test compares the expectation data with the production table.

## Configuration

The settings are optional and additive; `schema_version` stays 1.

```toml
schema_version = 1

[access]
profile = "control"        # "read-only" | "control" | "full" (default)

[[devices]]
id = "desk"
name = "Example desk"
base_url = "http://192.0.2.10"
max_class = "read"         # optional: "read" | "control" | "manage" (no cap in effect)
```

- Without `[access]` the profile is `full`; without `max_class` a device has no cap. Existing
  configurations and hub entries keep working.
- Write root keys (`schema_version`, an inline `devices = [...]`) before any table header: a key
  after a `[table]` header belongs to that table. By convention `[access]` precedes the first
  `[[devices]]`; `config add-device` appends its block after the file, so an existing `[access]`
  stays valid.
- A `[discovery]` table (`ranges`, #202) is separate and is applied by the in-process reload of
  `wled_set_discovery_ranges`; profile and caps need a restart
  ([discovery.md](discovery.md#reload-semantics)). Place it before the first `[[devices]]` too.
- The serve option `--profile read-only|control|full` overrides `[access] profile`. Precedence:
  option, file, `full`. There is no environment variable. With a subcommand it is the usual usage
  error (exit 2); an older server rejects it as an unknown option (exit 2).
- The effective class for a device is the lower of the profile and the device's `max_class`.
- Invalid values stop startup with exit 2 and a positional message that never echoes the value:
  `access.profile: invalid`, `devices[i].max_class: invalid`, or `access: unsupported field` for
  an unknown key (key name never shown). A profile outside the three names on the command line is
  the fixed usage error.
- `wled-mcp config validate` and `doctor` report the profile ("as configured"; a serve
  `--profile` overrides it) and the number of capped devices only when the file sets an access
  setting ([cli.md](cli.md)). `doctor --export` carries the profile name and each device's
  `max_class` (class names only). `config add-device` has no `max_class` option; edit the file and
  run `config validate`.
- A restart applies a changed profile or cap; there is no reload.
- The startup event (`service starting: transport=... profile=... capped_devices=N`) is an INFO
  line of the `wled_mcp` logger, shown only with `WLED_MCP_LOG_LEVEL=info`
  ([diagnostics.md](diagnostics.md#logging)).

## Tool groups

Issue #236 (TOOLGRP-01 to TOOLGRP-05, [ISSUE-236-DEC-001](../decisions/m7-m8.md)). A deployment can
register only some tools to save the tokens that every request spends on the served list. Groups
narrow the registered set; they never widen a profile and never touch the device ceilings or the
class model. Every tool belongs to exactly one group (`Operation.group`, required, no default; the
expectation is `tests/tool_contract.py`).

| Group | Tools (class) | n |
| --- | --- | --- |
| `core` | `wled_list_devices` r, `wled_get_service_status` r, `wled_get_state` r, `wled_get_effects` r, `wled_get_palettes` r, `wled_search_effects` r, `wled_set_state` c, `wled_patch_segments` c | 8 |
| `presets` | `wled_list_presets` r, `wled_get_preset` r, `wled_activate_preset` c, `wled_list_snapshots` r, `wled_export_presets` r, `wled_save_preset` m, `wled_delete_preset` m, `wled_delete_snapshots` m, `wled_restore_preset` m, `wled_store_preset` m, `wled_save_playlist` m, `wled_import_presets` m | 12 |
| `scenes` | `wled_list_groups` r, `wled_list_scenes` r, `wled_plan_scene` r, `wled_list_zones` r, `wled_plan_zone` r, `wled_apply_scene` c, `wled_apply_zone` c, `wled_apply_room` c, `wled_save_group` m, `wled_delete_group` m, `wled_save_scene` m, `wled_delete_scene` m | 12 |
| `layout` | `wled_preview_layout` r, `wled_replace_layout` c | 2 |
| `signals` | `wled_get_signal_status` r, `wled_start_signal` c, `wled_cancel_signal` c | 3 |
| `diagnostics` | `wled_get_live_snapshot` r, `wled_explain_lighting` r | 2 |
| `discovery` | `wled_discover_devices` r, `wled_set_discovery_ranges` m, `wled_add_device` m | 3 |
| `backup` | `wled_list_backups` r, `wled_create_backup` m, `wled_restore_backup_presets` m, `wled_restore_backup_configuration` m | 4 |

(r, c, m: `read`, `control`, `manage`.) `scenes` holds groups, rooms, scenes and zones together
because their tools refer to each other and share stores; `discovery` isolates the tools that
write the inventory.

- Selection: `[access] tool_groups = ["presets", "scenes"]` (array of group names, lower case,
  exact) or `wled-mcp serve ... --tool-groups core,presets` (comma list). The registered set is
  `core` plus the listed groups, then restricted to the classes of the profile: a tool is
  registered when its class is in the profile AND its group is selected (G1). `core` is always
  registered and naming it changes nothing; the reserved word `all` selects every group and is the
  default, so a deployment without the key is unchanged. Duplicates collapse.
- Precedence: option, file, `all` (so `--tool-groups all` undoes a file setting). There is no
  environment variable (containers use the flag or the file). With a subcommand the option is the
  usual usage error. A restart applies a change; there is no reload.
- Every group holds a `read` tool, so no profile removes a whole group and the result is never
  empty. A group whose write tools the profile excludes is still served read-only (for example
  `control` with `presets`: 5 of 12 tools). That is not an error.
- Errors (exit 2, stderr `Startup configuration error: ...`, positional, the value is never
  echoed; the valid names are project vocabulary): `access.tool_groups: invalid (expected a
  non-empty list of at most 16 group names: core, presets, scenes, layout, signals, diagnostics,
  discovery, backup, all)` for an empty list, a wrong type or too many items;
  `access.tool_groups[1]: unknown group (valid: ...)`; on the command line
  `--tool-groups: unknown group at position 2 (valid: ...)` (also `empty item`; positions count
  from 1 there, from 0 in the file as for other list locators).
- A disabled tool is absent from `tools/list` and `tools/call` fails as for a made-up name
  (`-32602`, `Unknown tool`, before any I/O); remaining tools are served exactly as in the unfiltered list. Tool names and schema shapes did not
  change with groups, but two texts were reworded so that nothing names a tool of another group: the
  `wled_plan_zone` description and the `wled_store_preset` input schema text no longer name
  `wled_replace_layout` (a text names only tools of its own group or `core`). Stdio and HTTP share one registration path and serve the same names and schemas
  (`tests/test_tool_groups_parity.py`).
- The served instructions are composed from the registered set (`build_instructions`): the full set
  is byte-identical to the text before groups, and the layout and room sentences are dropped when
  their tool is not registered. A profile-limited server therefore also gets shorter instructions.
  The prompt `change_lighting_safely` stays static and names no tool. Runtime texts (reconciliation
  hints) stay within their own group or `core` (source scan in `tests/test_tool_groups.py`).
- `wled_get_service_status` reports `access.tool_groups` (sorted effective groups, always with
  `core`); the startup event carries `tool_groups=<csv>`; `config validate` and `doctor` report
  "Tool groups (as configured; a serve --tool-groups overrides it)" only when the file sets the key;
  `doctor --export` carries group names only.
- A client that caches `tools/list` sees the new list after a restart as for a profile change; no
  notification is sent. An older server rejects the key as `access: unsupported field` (exit 2,
  fail-closed; [versioning.md](versioning.md#migration-notes)).
- Not in scope: per-endpoint or per-client tool sets (#237; accepted target design, not implemented, in [per-endpoint-tool-sets.md](per-endpoint-tool-sets.md)), runtime enable and disable, per-tool
  selection, a reload, group-level device ceilings.

Examples (the configuration blocks are validated by `tests/test_tool_groups_docs.py`; place
`[access]` before the first `[[devices]]`):

```toml tool-group-example
# Voice assistant: lighting control only. Tools: state, effects, palettes, devices, status (about 3170 tokens).
schema_version = 1
[access]
profile = "control"
tool_groups = ["core"]
```

```toml tool-group-example
# Daily lighting with presets and scenes, no layout, signals, diagnostics or inventory tools.
schema_version = 1
[access]
profile = "control"
tool_groups = ["presets", "scenes"]
```

```toml tool-group-example
# Read-only monitoring and troubleshooting.
schema_version = 1
[access]
profile = "read-only"
tool_groups = ["diagnostics", "signals"]
```

Command line: `wled-mcp --config /abs/wled.toml --data-dir /abs/data --profile control --tool-groups core`;
Compose: `command: [..., "--tool-groups", "core,presets"]`.

### Token cost

Measured on main at 33e50a8 with the method of [validation/m7-m8.md](../validation/m7-m8.md):
characters of the compact JSON of name, description and input schema of the tools a server serves
(output schemas excluded as in #235 and #246), tokens about characters / 3.5. Groups are disjoint,
so a selection adds up its column values. `tests/test_tool_groups_docs.py` compares every figure
with the live registry (tool counts exactly, characters and tokens within 3 %) and fails with the
new numbers: a deliberate update of test and table, as for the tool budget. The `discovery` and
`all groups` figures were remeasured with #287 (`configured_only`), `presets` and `all groups` in
`full` with #138 (`wled_delete_snapshots`).
The `backup` row and the `all groups` figures were measured with #348 on its branch.

<!-- group-cost:start -->
| Group | `full` tools | `full` chars (tokens) | `control` tools | `control` chars (tokens) | `read-only` tools | `read-only` chars (tokens) |
| --- | --- | --- | --- | --- | --- | --- |
| core | 8 | 12011 (3432) | 8 | 12011 (3432) | 6 | 4014 (1147) |
| presets | 12 | 14899 (4257) | 5 | 2790 (797) | 4 | 2232 (638) |
| scenes | 12 | 16539 (4725) | 8 | 10965 (3133) | 5 | 5078 (1451) |
| layout | 2 | 12314 (3518) | 2 | 12314 (3518) | 1 | 6188 (1768) |
| signals | 3 | 4038 (1154) | 3 | 4038 (1154) | 1 | 765 (219) |
| diagnostics | 2 | 1919 (548) | 2 | 1919 (548) | 2 | 1919 (548) |
| discovery | 3 | 3192 (912) | 1 | 1071 (306) | 1 | 1071 (306) |
| backup | 4 | 3544 (1013) | 1 | 272 (78) | 1 | 272 (78) |
| all groups | 46 | 68456 (19559) | 30 | 45380 (12966) | 21 | 21643 (6184) |
<!-- group-cost:end -->

`core` alone is about 82 % smaller than the unfiltered `full` list (3432 against 19559 tokens);
`core,presets` costs 26910 characters (7689 tokens) in `full`, 14801 (4229) in `control` and 6246
(1785) in `read-only`. `core` is dominated by `wled_patch_segments` (about 5785 characters) and
`layout` (two segment-schema tools) is the second-largest cost for its tool count; splitting or
slimming them is a separate issue (#290).

## Resources

MCP resources ([resources.md](resources.md), #258) have no class or group. A catalog resource is
registered exactly when its read tool is (`wled_list_devices`, `wled_get_effects`,
`wled_get_palettes`: all `core` and `read`), so a profile or group selection that removes the tool
removes the resource. The token-cost table above is unaffected: resources add nothing to `tools/list`.

## Enforcement

Three layers, all in the server process, none depending on the client:

1. **Registration filter (G1).** `create_server` registers only operations whose class is in the
   profile and whose group is selected ([tool groups](#tool-groups)). `tools/list`, `tools/call`
   and the SDK's tool-schema lookup (the `Mcp-Param` path) read that one registry. A tool outside the profile is absent from the list, and a direct
   `tools/call` fails like a made-up name: JSON-RPC error `-32602` with `Unknown tool`, before any
   I/O. No message lists disabled tools. Remaining tools' schemas and descriptions are
   byte-identical to the `full` list. `build_operations` stays unfiltered.
2. **Device ceiling at dispatch (G2).** After schema validation and before the tool runs, a call
   whose validated arguments carry a `device_id` is refused when its tool class is above that
   device's effective ceiling, including `dry_run`. An unknown device falls through to
   `UNKNOWN_DEVICE`; an invalid request is a `VALIDATION_ERROR` first.
3. **Write engines (G3).** Every device state write goes through `WLEDClient.post_state`, reached
   only from the write engines of `Resources` (`write_verified`, `write_sequence_verified`,
   `write_polled`) and the preset import path. Each checks first, before the device lock and any
   I/O, using the class of the tool call in progress (an ambient value set by the dispatcher and
   inherited by tasks and threads the call starts). A `read` call may never write; a `control` or
   `manage` call is refused above the device's ceiling. Composite tools without a top-level
   `device_id` (for example scenes, #17) therefore cannot write to a device above its ceiling.
   Outside any tool call (in-process callers) the class counts as `manage`: nothing changes under
   the default policy, and under any restriction the call is refused.
   `Resources.require_access(device_id, tool_class)` is the raising form, for composite
   preflights that must refuse a capped device before reading it.

A refusal by G2 or G3 is a domain result, not a protocol error:

| Field | Value |
| --- | --- |
| `ok` | `false` (`isError` true) |
| `error.code` | `ACCESS_DENIED` |
| `application` / `verification` | `not_attempted` / `not_requested` |
| `device_id` | the requested configured device |
| `error.message` | fixed text naming only the device ID and class names |
| `error.write_retryable` | `false` |

Nothing was sent or written, so the refusal is not an uncertain write and does not change on retry
unless the deployment configuration changes. `ACCESS_DENIED` joins the stable codes of the
[tool contract](../TOOL-CONTRACT.md#results-and-errors); a new output enum value is non-breaking
([versioning.md](versioning.md#schema-evolution)).

## What a profile is not

- Profiles and ceilings are deployment settings, not tenancy. A profile applies to the whole
  process: every caller of one stdio process or HTTP service gets the same tools. A shared HTTP
  credential is not a per-user permission; there are no per-credential scopes (ISSUE-20-DEC-001).
- They do not replace the service's own access protection: the HTTP endpoint still needs its
  credential and Host/Origin allowlist, and hub authentication does not protect direct service
  access ([DEPLOYMENT.md](../DEPLOYMENT.md#streamable-http-service-configuration)).
- Rotating the credential, a profile or a cap is restart-based.
- The raw state patch stays excluded (ISSUE-13-DEC-001); a future one would have to obey the
  profiles.
- `wled_list_devices` does not report caps.

## Upgrade and downgrade

The two keys are listed in the migration notes of [versioning.md](versioning.md#migration-notes)
with release `0.1.0`. A build from before #20 (never released) rejects `[access]` and `max_class`
at startup (exit 2) instead of ignoring a restriction; after a downgrade use the configuration
kept for that version. Upgrading needs no change: absent keys mean `full` and no caps. The
`tools/list` of a `full` server only gained the `ACCESS_DENIED` enum value in the error schema.
