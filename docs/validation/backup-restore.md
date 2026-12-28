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

The table records mock evidence. The later [hardware acceptance run](#hardware-acceptance-of-347-and-348-2026-12-28)
covers part of this on two controllers.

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

The table records mock evidence. The later [hardware acceptance run](#hardware-acceptance-of-347-and-348-2026-12-28)
and its follow-ups cover part of this on two controllers.

## Hardware acceptance of #347 and #348 (2026-12-28)

Authorized run ([ISSUE-348-DEC-004](../decisions/backup-restore.md), spent), performed by the coordinator with the server
at commit `d8eb525` over stdio MCP, profile `full`. Controllers A (133 LEDs) and B (14 LEDs), both ESP32-C3 with WLED
16.1.0, without I2C pins or linked remotes. Presets were written as needed; configuration was written on B only.

### #347: controller backups and preset restore

| Step | Result |
| --- | --- |
| Backup of A and B | succeeded |
| A's one preset onto B, dry run and real call | `not_restorable` (segment stop 133 exceeds 14 LEDs); no write; a cross-controller write followed in the [follow-up run](#follow-up-run-restore-from-one-controller-to-the-other) |
| B, temporary presets: backup, then one preset deleted and one changed; dry run | without `overwrite`: create 1, skip 1; with `overwrite`: create 1, overwrite 1 |
| Real restore | both applied and verified, one snapshot taken; repeated dry run: skip 2 |
| Playlist: backup with two states and a playlist, playlist deleted, restore | planned create 1, skip 2; applied and verified; the playlist started and finished |

All temporary presets were removed. The restored entries carried a warning that `cct` is written although the target
reports no CCT capability.

### #348: configuration backup and restore (B)

| Step | Result |
| --- | --- |
| Backup | included the configuration |
| Device name and boot brightness changed by a direct configuration write; dry run | listed exactly those two |
| Restore | applied and verified, readback equal to the original; persistence `unverified` (no reboot) |
| LED color order changed; dry run without `hardware` | no change planned; `hw.led.ins` reported as `hardware_not_requested` |
| Restore with `hardware` and `reboot` | one change, applied, reboot and persistence verified, no mismatch, no unexpected changes; the configuration after the reboot equalled the original |

End state: state, configuration and presets of both controllers equalled the baseline.

Content of the real `/json/cfg` (checked by the coordinator in the saved responses of both controllers): no password
values are present. Secrets appear only as integer length fields (`ap.pskl`, `nw.ins[].pskl`, `ota.pskl`,
`if.mqtt.pskl`); `if.mqtt.user` is present too and was empty. Network names and address settings are part of the
document, so a stored backup is still sensitive. Keys named `pin` are GPIO numbers. Usermod settings were not examined
for secrets.

### Follow-up run: restore from one controller to the other

Separately authorized ([ISSUE-347-DEC-002](../decisions/backup-restore.md), spent), preset writes only, performed by the
coordinator with the server at commit `ecdd0c3`.

| Step | Result |
| --- | --- |
| Temporary state preset saved on B (14 LEDs) in a slot free on both; backup of B | done |
| Restore of B's backup onto A (133 LEDs), dry run | create 1 |
| Real restore | applied and verified; the preset appeared on A in the same slot and its 14-LED segment was applied to A; `cct` warning as before |
| Cleanup | temporary preset deleted on both, lighting state restored; state, configuration and presets of both equal to the values before the run |

### Follow-up run: configuration restore from one controller to the other

Separately authorized ([ISSUE-348-DEC-005](../decisions/backup-restore.md), spent), configuration writes on B only,
performed by the coordinator with the server at commit `7c6b815` (A and B: ESP32-C3, WLED 16.1.0).

| Step | Result |
| --- | --- |
| Backup of A and B | done |
| Restore of A's configuration onto B without `hardware`, dry run | 14 changed paths: device name, gamma `val` and `col`, nightlight target brightness, boot preset, the timer list (two disabled placeholders), four UDP sync send flags, NTP enable, offset, longitude and latitude; network, AP, MQTT, Alexa, OTA, mDNS name, invocation name and LED outputs omitted; warning that preset 1, referenced by the settings, is absent on B |
| Real restore | applied and verified, no mismatch, no unexpected changes |
| Recovery: restore of the `prior_backup_id` stored by that call | applied and verified, the same 14 paths back |
| End state | state, configuration and presets of both equal to the values before the run |

No reboot was requested, so persistence is unverified.

Not covered by any run: pin, LED count, matrix or button changes; I2C and linked-remote refusals; preset overwrite from
one controller to another; restore onto a replacement controller with different hardware; reboot after a very long uptime
(about three days at the first run); HTTP transport; WLED 16.0.1; ESP8266 and other chips; effect or palette mapping; a
visual check.
