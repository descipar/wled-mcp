# Backup and restore decisions

Read with [DECISIONS.md](../DECISIONS.md). The issue scopes are owner-approved (project session, 2026-12-28, paraphrase:
both are selected, to be implemented before the next release, #347 first, one pull request each). The DEC-001 entries
below are proposed technical defaults; ISSUE-348-DEC-002, ISSUE-348-DEC-003 and
ISSUE-348-DEC-004, ISSUE-348-DEC-005 and ISSUE-347-DEC-002
are owner decisions.

## Issue #347 decisions

### ISSUE-347-DEC-001 — Technical defaults for backup and preset restore

- ID: ISSUE-347-DEC-001
- Recorded date: 2026-12-28
- Status: active
- Authority: technical proposal (requirements agent), not an owner answer
- Scope: issue #347
- Decision: tools `wled_create_backup`, `wled_list_backups`, `wled_restore_backup_presets` in a new group `backup`; one
  JSON file per controller and call under `controller-backups/`, format version 1; retention reuses
  `[backups].retain_per_device`; no CLI, delete tool or content export; restore keeps preset IDs, skips identical
  entries, writes at most 50 entries and one playlist per call and lists the rest. Details:
  [controller-backup](../contract/controller-backup.md).
- Affected: BAK-01 to BAK-06. Supersedes: none. The bulk bundle import rules stay unchanged.

### ISSUE-347-DEC-002 — One follow-up run for a restore between controllers

- ID: ISSUE-347-DEC-002
- Recorded date: 2026-12-28
- Status: spent (the one run is done)
- Authority: owner authorization, project session, 2026-12-28 (paraphrase)
- Scope: one follow-up hardware run for #347 on the two designated controllers
- Decision: preset writes only, on both controllers, to show a restore from one to the other. It grants no further device
  writes.
- Affected: [validation](../validation/backup-restore.md#follow-up-run-restore-from-one-controller-to-the-other).

## Issue #348 decisions

### ISSUE-348-DEC-001 — Technical defaults for configuration restore

- ID: ISSUE-348-DEC-001
- Recorded date: 2026-12-28
- Status: active
- Authority: technical proposal (requirements agent); the write itself rests on DEC-045
- Scope: issue #348
- Decision: separate tool `wled_restore_backup_configuration`; allowlisted payload with compensation values; MQTT, Hue,
  Alexa, realtime input, DMX and usermod settings are not restored; refusals for unreviewed versions, ESP-NOW linked
  remotes, configured I2C pins and differing chip type with hardware; one configuration POST and a separate reboot
  request. Details: [configuration-restore](../contract/configuration-restore.md).
- Affected: CFGR-01 to CFGR-08. Revalidate after the hardware run.

### ISSUE-348-DEC-002 — Additional restore exclusions confirmed

- ID: ISSUE-348-DEC-002
- Recorded date: 2026-12-28
- Status: active
- Authority: owner answer, project session and
  [issue #348](https://github.com/descipar/wled-mcp/issues/348) comment, 2026-12-28 (paraphrase)
- Scope: the configuration restore of issue #348 only
- Decision: the proposed additional exclusions are confirmed. Besides network, access point, Wi-Fi, Ethernet and security
  settings, a restore does not write MQTT, Hue, Alexa, realtime input, DMX or usermod settings, the mDNS name or the sync
  ports.
- Affected: CFGR-03, CFGR-04; [configuration-restore](../contract/configuration-restore.md). Confirms that part of
  ISSUE-348-DEC-001; its other technical choices stay proposed defaults.

### ISSUE-348-DEC-003 — Button assignments stay in the configuration restore

- ID: ISSUE-348-DEC-003
- Recorded date: 2026-12-28
- Status: active
- Authority: owner answer, project session, 2026-12-28 (paraphrase)
- Scope: the configuration restore of issue #348 only
- Decision: button assignments stay part of the restore (only with `hardware=true` and the same chip type). The tool
  warns that a factory reset erases presets and the configuration including Wi-Fi, triggered by releasing button 0 after
  more than 10 seconds.
- Affected: CFGR-06; [configuration-restore](../contract/configuration-restore.md).

### ISSUE-348-DEC-004 — One hardware acceptance run for backup and restore

- ID: ISSUE-348-DEC-004
- Recorded date: 2026-12-28
- Status: spent (the one run is done)
- Authority: owner authorization, project session, 2026-12-28 (paraphrase)
- Scope: one hardware acceptance run for #347 and #348 on two designated controllers
- Decision: presets may be written on both controllers as needed and configuration on one of them only, with the previous
  state restored afterwards. It grants no further device writes.
- Affected: [validation](../validation/backup-restore.md#hardware-acceptance-of-347-and-348-2026-12-28).

### ISSUE-348-DEC-005 — One follow-up run for a configuration restore between controllers

- ID: ISSUE-348-DEC-005
- Recorded date: 2026-12-28
- Status: spent (the one run is done)
- Authority: owner authorization, project session, 2026-12-28 (paraphrase)
- Scope: one follow-up hardware run for #348 on the two designated controllers
- Decision: one more run to close the hardware gap of the configuration restore, with configuration writes on one
  controller only and the previous values restored. It grants no further device writes.
- Affected: [validation](../validation/backup-restore.md#follow-up-run-configuration-restore-from-one-controller-to-the-other).
