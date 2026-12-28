# Controller backup and preset restore (issue #347)

Contract for [issue #347](https://github.com/descipar/wled-mcp/issues/347) (BAK-01 to BAK-06). Implemented, not yet released; mock tests and one partial
hardware run ([validation](../validation/backup-restore.md#hardware-acceptance-of-347-and-348-2026-12-28))
([validation](../validation/backup-restore.md)).
Configuration content and its restore are [configuration-restore.md](configuration-restore.md) (#348). Decisions:
[ISSUE-347-DEC-001](../decisions/backup-restore.md) (proposed technical defaults). Everything in
[presets.md](presets.md) about write routes, verification, live effect, snapshots, locking and the result envelope
applies unless this file says otherwise. No new device write route and no `/presets.json` upload.

## Tools

All three form the new tool group `backup`. Inputs are strict.

| Tool | Class | Inputs | Behavior |
| --- | --- | --- | --- |
| `wled_create_backup` | manage, destructive (retention) | exactly one of `device_ids` (1 or more unique IDs) and `all_devices=true`; `dry_run=false` | One backup file per controller; reads only on devices |
| `wled_list_backups` | read | optional `device_id` | Stored backups, newest first; no device I/O |
| `wled_restore_backup_presets` | manage, destructive | `device_id` (target), `backup_id`, optional `source_device_id` (default: `device_id`), `preset_ids`, `overwrite=false`, `effect_map`, `palette_map`, `dry_run=false` | Writes backed-up presets and playlists back, one entry at a time |

There is no backup delete tool, no CLI command and no tool that returns the content of a backup.

## Storage and format

- Path: `<data_dir>/controller-backups/<device_id>/<backup_id>.json`; `backup_id` is
  `c-<UTC YYYYMMDDTHHMMSSZ>-<12 hex>`. Directory and file permissions, durable create without overwrite, ID and path
  validation and symlink rules are those of the snapshot store. It is separate from `backups/` (preset snapshots).
- Retention: after a new file is durable, the oldest valid backups of that device beyond `[backups].retain_per_device`
  (default 20, counted separately from snapshots) are removed. A pruning failure is a warning. A running restore
  protects its source and prior backup.
- File size limit 4 MiB.
- Format: `format` `"wled-mcp.controller-backup"`, `format_version` 1, `backup_id`, `device_id`, `created_at`,
  `firmware` (`version`, `arch`), `capabilities` (`led_count`, `max_segments`, `matrix`), `catalog` (effect and palette
  names by ID), `presets` (list of `source_id`, `name`, `type`, `preset` as in bundle format 1, or `null`) and
  `configuration` (object, or `null` when it could not be read completely or in files written before #348). Unknown keys, another format version, duplicate keys
  and non-finite numbers are `VALIDATION_ERROR` before any device I/O.
- Every non-empty entry of `/presets.json` is stored verbatim, including `api-command`, `unknown` and malformed ones.
  The bundle export's address scan and 192 KiB limit do not apply, because the file is not returned.
- A backup file can contain private data. It stays on the server and belongs to the protected data directory.

## Create

Controllers are processed independently, at most four at a time, each under its device lock and its own operation
deadline. Reads per controller: `/json/info`, `/presets.json`, `/json/eff`, `/json/pal` and `/json/cfg`
([configuration-restore](configuration-restore.md#backup)).
A failed read, an invalid `/presets.json` or a storage failure fails that controller only; no file is created for it.
A controller whose `max_class` is below `manage` is reported `ACCESS_DENIED` without a read. An unknown ID in
`device_ids` rejects the whole call before any I/O. A controller with no presets gets a valid backup with an empty list.

A controller whose configuration could not be read completely is `failed` with the reason, but keeps its `backup_id`
and `preset_count`.

Envelope: `device_id=null`, `application=not_attempted`, `verification=not_requested`; `data.devices[]` in request or
inventory order with `device_id`, `status` (`saved`, `would_save` or `failed`), `backup_id`, `preset_count`, `pruned`,
`error`; `data.summary` counts. `ok` is true only if every selected controller succeeded; otherwise `error` is the
first failure and the saved backups stay.

## List

Returns per valid backup `backup_id`, `device_id`, `created_at`, `firmware_version`, `arch`, `preset_count`,
`has_configuration`; plus `count` and `invalid_count`. Backups of controllers that are no longer configured are listed.
No preset name, preset content or configuration value is returned.

## Restore

The source backup is selected by `source_device_id` and `backup_id` and is never changed; the source controller need
not be configured or reachable. A missing file is `VALIDATION_ERROR` (no new error code). A backup with
`presets=null` is refused.

**Destination** is always the source preset ID. `preset_ids` selects source IDs (an ID not in the backup rejects the
call). Every selected entry appears in exactly one outcome; unselected target presets are never touched.

| Plan outcome | Condition |
| --- | --- |
| `create` | destination free |
| `overwrite` | destination occupied, content differs, `overwrite=true` |
| `skip`, reason `identical` | destination already equals what would be written |
| `skip`, reason `occupied` | content differs and `overwrite=false` |
| `not_restorable`, with reason | type `api-command`, `unknown` or malformed; segment bounds, segment count or 2D geometry unsupported on the target; effect or palette ID without the same name on the target and no explicit mapping (`required_mappings` as for import; custom palettes cannot be mapped); playlist rules of restore not met; playlist member or end preset that will not be, on the target, the backed-up preset |
| `deferred`, with reason | `call_limit`: more than 50 entries to write; `one_playlist`: a second playlist to write; `playlist_running`: the target reports a running playlist |

Capability, mapping and playlist rules are those of the [bundle import](presets.md#import-wled_import_presets), applied
per entry: an entry that cannot be written is listed and the other entries continue (the import blocks as a whole).
A playlist member is satisfied when its destination is written earlier in this call or already `identical`.
`not_restorable` and `deferred` entries each add a warning; nothing is omitted silently. A later call skips identical
entries, so repeating it (after stopping the playlist, for `one_playlist` and `playlist_running`) restores the rest.

**Writes.** State entries in ID order, then the playlist. Before the first POST every `overwrite` destination is
snapshotted (`BACKUP_FAILED` sends nothing) and `/presets.json` is re-read (`PRESET_CONFLICT` on a change). One POST
per entry, verified, never resent; stop at the first unverified entry; later entries are reported `not_attempted`.
Time bounds are those of the import. Writing applies each state preset to the lights and starts a playlist; the
lighting before is not restored; the plan and result say so. The UDP sync warning of
[write-warnings](write-warnings.md) applies.

**Result.** `data.entries` (source ID equals destination ID, route, outcome, status `verified`, `unknown`, `mismatch`,
`not_attempted` or `skipped`, reason), counts per outcome, `snapshot_ids`, `live_effect`, `no_replay` after any
dispatch. `ok` is true when every planned write verified, also when entries were skipped, not restorable or deferred;
those counts and warnings are always present. A call with nothing to write is `ok`, `not_attempted`. The application,
verification and error mapping for stops is the import's table. A dry run returns the same plan with bounded reads
only.

## Choices made in the implementation

- `/presets.json` keys are read as for the other preset tools: IDs 1-250. ID 0 and 251-255 are not persistent
  entries and are not stored. A file with other keys fails that controller, so that no entry is lost silently.
- A palette ID at or above the length of the source's built-in catalog is a custom palette: the entry is
  `not_restorable`, also onto the source controller and also with `palette_map`.
- An entry whose write body exceeds `http.max_request_bytes` is `not_restorable`.
- A playlist relies on identical members: they are re-read with the destinations before the first POST
  (`PRESET_CONFLICT` on a change).
- A target preset store with unrecognized keys refuses the restore (`INVALID_RESPONSE`).
- Each `data.entries` item also carries `name`, `type` and `route`; an entry without a write has status `skipped`.
- A backup file must be at most 4 MiB as compact JSON.

## Tool-surface budget

Proposed per-tool limits (characters, as `tests/test_tool_budget.py`): `wled_create_backup` 900, `wled_list_backups`
600, `wled_restore_backup_presets` 1900. Group `backup` and the `full` profile limits grow by the sum (`read-only` and
`control` by the list tool); update [profiles.md](profiles.md) (classes, groups, token table) in the same PR.

## Acceptance scenarios

| ID | Requirement | Scenario (mock transport) |
| --- | --- | --- |
| BAK-T01 | BAK-01, BAK-02 | Three controllers, one unreachable: two files, one failed entry, `ok=false`; `all_devices` covers the inventory; only GETs are sent |
| BAK-T02 | BAK-02 | File keeps every entry verbatim; no tool result contains preset content; retention removes only the oldest of the same device; symlink, bad ID and damaged file are handled as for snapshots |
| BAK-T03 | BAK-03, BAK-04 | Restore onto a different controller: dry run lists create, overwrite, skip, not_restorable and deferred for synthetic entries, with no POST or file write |
| BAK-T04 | BAK-04, BAK-05 | `overwrite=false` changes no occupied preset; `overwrite=true` snapshots before the first POST; absent target presets stay |
| BAK-T05 | BAK-05 | Timeout or mismatch stops without replay; a repeated call skips identical entries and continues |
| BAK-T06 | BAK-06 | Profile and `max_class` refusals; unknown source backup, path-like IDs and wrong format send nothing |

## Hardware evidence

One bounded run (DEC-028), separately authorized with named controllers: backup of two controllers, preset restore onto
a selected target including one create, one overwrite (snapshot checked) and one playlist, with the previous state
restored afterwards. Mocks do not show that WLED stores the written entries. Restore across different LED counts or
firmware versions stays unverified unless the run includes it.

The run of 2026-12-28 backed up two controllers and ran the preset writes of these steps on one of them. A follow-up run
created one state preset of the 14-LED controller on the 133-LED one. Overwrite from one controller to another and
restore onto a replacement controller were not run
([record](../validation/backup-restore.md#hardware-acceptance-of-347-and-348-2026-12-28)).
