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

## Issue #348: configuration backup and restore (2026-12-28)

Mock transport only (`tests/test_configuration_restore.py`, firmware model `tests/config_support.py`); no controller or
LAN was contacted. The model reproduces the partial-write behavior read from the WLED source; it is not evidence that a
device behaves that way.

| Scenario | Status | Evidence |
| --- | --- | --- |
| CFGR-T01 | mocked | response stored verbatim, no value in results or logs; missing `um`, failed and timed-out read keep the presets with `configuration=null` |
| CFGR-T02 | mocked | hostile and changed backups, with and without hardware: allowlisted keys only, excluded settings unchanged and reported by fixed names |
| CFGR-T03 | mocked | compensation values, color order map, whole matrix, unexpected change fails, timer limit |
| CFGR-T04 | mocked | dry run with reads only and no file; missing preset references; no difference sends nothing |
| CFGR-T05 | mocked | hardware opt-in and chip type; version, I2C, SPI, linked remote (empty entries ignored), incomplete read, size, irreversible size, ceiling and ID refusals; I2C never written; button factory-reset warning |
| CFGR-T06 | mocked | prior backup before the one write; pruned count, storage failure, concurrent change, timeout, PIN lock, mismatch and unreadable readback without retry |
| CFGR-T07 | mocked | reboot only on request and need, verified, lost configuration, controller that stays away, missing and large uptime, button dropped at boot |

Not run: the hardware run of the [contract](../contract/configuration-restore.md#hardware-evidence) (needs separate
authorization). Nothing shows that a real build returns the expected keys, applies or saves a write, or reboots.
