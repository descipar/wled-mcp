# Backup and restore validation

## Issue #347: controller backups and preset restore (2026-12-28)

Mock transport only (`tests/test_controller_backup.py`); no controller or LAN was contacted.

| Scenario | Status | Evidence |
| --- | --- | --- |
| BAK-T01 | mocked | one unreachable of three: two files, one failed entry, GETs only; dry run and selection checks |
| BAK-T02 | mocked | entries stored verbatim, no content in results, retention per controller, damaged file, bad ID, symlinked file and root |
| BAK-T03 | mocked | every outcome in a dry run without POST or file write; effect mapping, custom palette, member rules, running playlist, 50-write limit |
| BAK-T04 | mocked | occupied presets kept without `overwrite`; snapshot before the first POST; absent presets stay; one playlist per call |
| BAK-T05 | mocked | uncertain write and mismatch stop without replay; a repeated call skips identical entries; changed relied member and snapshot failure send nothing |
| BAK-T06 | mocked | device ceiling refusals without I/O; unknown backup, path-like IDs and other format version send nothing; unconfigured source |

Not run: the hardware run of the [contract](../contract/controller-backup.md#hardware-evidence) (needs separate
authorization). Mocks do not show that WLED stores the written entries. Restore across different LED counts or
firmware versions is unverified on hardware.
