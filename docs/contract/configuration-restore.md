# Configuration backup and restore (issue #348)

Contract for [issue #348](https://github.com/descipar/wled-mcp/issues/348) (CFGR-01 to CFGR-08). Implemented, not yet released;
mock tests ([validation](../validation/backup-restore.md#issue-348-configuration-backup-and-restore-2026-12-28)) and
partial hardware runs on two controllers ([record](../validation/backup-restore.md#hardware-acceptance-of-347-and-348-2026-12-28)).
Builds on [controller-backup.md](controller-backup.md) (#347). Authority:
[DEC-045](../DECISIONS.md#dec-045--configuration-writes-for-restore-only); technical choices are proposed defaults
([ISSUE-348-DEC-001](../decisions/backup-restore.md)); the additional exclusions are confirmed
([ISSUE-348-DEC-002](../decisions/backup-restore.md)). Firmware facts:
[SOURCES.md](../SOURCES.md#issue-348-wled-configuration-evidence). The behavior described here rests on source reading
except for what the hardware record lists.

## Backup

`wled_create_backup` additionally reads `GET /json/cfg` and stores the response verbatim as `configuration`. It omits
Wi-Fi, access point, MQTT and update passwords, the Hue key and the settings PIN, but contains network names,
addresses, broker and user names, location and usermod settings, which may themselves hold secrets. It is never
returned by any tool and never logged.

The response counts as complete only if the top-level keys `hw`, `light`, `def`, `if`, `timers` and `um` are present
(a full JSON buffer drops trailing members silently). If the read fails or is incomplete, the presets are still saved,
`configuration` is `null`, the controller is reported `failed` with the reason and `ok=false`.

## Tool

`wled_restore_backup_configuration`, class `manage`, destructive, group `backup`. Inputs: `device_id` (target),
`backup_id`, optional `source_device_id`, `hardware=false`, `reboot=false`, `dry_run=false`. Proposed budget 1600
characters.

## What can be written

Only these keys, built from an allowlist (never by removing keys from the backup):

| Section | Keys | Condition |
| --- | --- | --- |
| identity | `id.name`, `id.sui` | always |
| light | `light.scale-bri`, `pal-mode`, `aseg`, `gc.{val,bri,col}`, `tr.{dur,rpc,hrp}`, `nl.{mode,dur,tbri,macro}` | always |
| boot | `def.{ps,on,bri}` | always |
| overlay | `ol` (all serialized keys) | always |
| timers | `timers.cntdwn.{goal,macro}`, `timers.ins` (whole list) | always |
| sync and time | `if.sync.recv.{bri,col,fx,pal,grp,seg,sb}`, `if.sync.send.{en,dir,btn,va,hue,grp,ret}`, `if.ntp.{en,host,tz,offset,ampm,ln,lt}` | always |
| hardware | `hw.led.{maxpwr,cct,cr,ic,cb,fps,rgbwm}`, `hw.led.ins`, `hw.led.matrix`, `hw.com`, `hw.btn.{pull,tt,ins}`, `hw.ir.{pin,type,sel}`, `hw.relay.{pin,rev,odrain}`, `hw.baud`, `hw.if.spi-pin` | `hardware=true` and the same chip type |

**Never written (confirmed limits, [DEC-045](../DECISIONS.md#dec-045--configuration-writes-for-restore-only)):**
network, access point, Wi-Fi, Ethernet and security settings: `nw`, `ap`, `wifi`, `eth`, `ota`, a PIN or any password
field.

**Also never written (confirmed, [ISSUE-348-DEC-002](../decisions/backup-restore.md)):** MQTT (`if.mqtt`,
`hw.btn.mqtt`), Hue (`if.hue`), Alexa (`if.va`, `id.inv`), realtime input (`if.live`), DMX (`dmx`), usermod settings
(`um`), the mDNS name (`id.mdns`) and the sync ports (`if.sync.port0`, `port1`).

**Also never written (technical defaults):** I2C pins (`hw.if.i2c-pin`: a configured pin makes every later restore
refuse the controller, so writing them would block recovery; a dry run with `hardware=true` says so and they are set in
the WLED interface), `if.sync.espnow`, `if.nodes`, `rev`, `vid`, `sv`, `rb`, and every key the
allowlist does not name. Custom ledmap and palette files are not part of a backup.

Every allowlisted value is also checked for its expected type and range, and list entries (`timers.ins`,
`hw.led.ins`, `hw.led.matrix.panels`, `hw.btn.ins`, `hw.com`) are rebuilt from their known keys, so unknown keys in a
backup never reach the device. A value that does not fit is left out and listed. An SPI pin set is written only when it
is unused or has both MOSI and clock.

## Refusals (whole request, before any write)

- Source or target firmware version other than 16.0.1 or 16.1.0 (the reviewed sources).
- No stored configuration, or an incomplete target read.
- Target `nw.linked_remote` holds anything but empty entries: every configuration POST clears that list, and restoring
  it would write a network setting. The message names the way out (remove the remotes on the Wi-Fi settings page, add
  them again afterwards). An empty entry, as an upgrade from 0.15 leaves it, is no remote: the firmware only matches
  entries of 12 characters, so the write that clears it loses nothing, and it is ignored when verifying.
- Target has any `hw.if.i2c-pin` value set: by source, any later configuration POST on ESP32 can clear them.
- Target has an SPI pin set without both MOSI and clock: any configuration POST clears it.
- Target lacks a value that must be sent back (`hw.led.rgbwm`, `hw.led.fps`, `light.gc.*`), `nw`, or the pin lists,
  or holds a gamma value outside the firmware's range: it cannot be preserved.
- `hardware=true` and source or target `info.arch` is missing or they differ. `esp32` does not distinguish classic
  ESP32 module variants; the plan warns that pins must fit the board.
- The serialized payload exceeds 8 KiB, or writing the target's current values of the changed settings back would (the
  restore could not be undone).

## Plan and dry run

The plan compares backup and target and returns `changes` (every setting that would change: `path`, `from`, `to`,
`section`, `needs_reboot`) and `not_restored` (every other difference: `path` and reason `never_written`,
`not_supported`, `hardware_not_requested`, `absent_on_target`, `cannot_replace`; no values). Paths are fixed names:
excluded areas appear as one entry (`nw`, `um`, `if.mqtt`), and a key without a rule appears as its parent with `.*`, so
no key taken from a backup or device is returned. Arrays replaced as a whole
(`timers.ins`, `hw.led.ins`, `hw.led.matrix.panels`, `hw.btn.ins`) are one change each.

- `hw.com` is written only when the target's list is empty, because the firmware appends to it (`cannot_replace`).
- A 2D matrix cannot be switched off by a configuration POST (`cannot_replace`). It is sent with both `mpc` and
  `panels`, because a matrix without panels clears the panel list.
- On a chip other than ESP32, a timer list longer than 16 is left out (`not_supported`): the firmware would drop
  entries.
- A button entry without a valid pin is ignored when comparing, verifying and looking for unexpected changes, because
  the firmware drops it when it loads the list (from a write or at boot).
- Warnings: boot, nightlight, countdown, timer or button preset IDs absent on the target; sync send changes may
  affect other controllers; any write resets the live transition and the live UDP sync send toggle to the configured
  values and segments can change; a wrong LED or pin setup can leave the strip dark or need physical access; network LED
  outputs send to the addresses stored in the backup; any planned `hw.btn.` setting warns that WLED does a factory
  reset when button 0 is released after more than 10 seconds, which erases presets and the configuration including Wi-Fi,
  so the controller leaves the network. Button assignments stay part of the restore with this warning
  (ISSUE-348-DEC-003).

`changes` returns the old and new values of the differing allowlisted settings, including location and LED output
addresses. The stored configuration as a whole and every excluded setting are never returned.

A dry run stops here: two reads of the target (a third, `/presets.json`, only when a planned change refers to a
preset), no POST, no file. No difference is `ok` with nothing sent.

## Write sequence

Inside the target's device lock:

1. Read `/json/info` and `/json/cfg`; plan.
2. Store the target's current configuration as a backup file (`presets=null`), returned as `prior_backup_id`. Failure
   is `BACKUP_FAILED`, nothing sent. This file counts toward the retention limit
   like every backup: older backups of the target, including ones with presets, can be removed. The result reports the
   number as `pruned` with a warning.
3. Re-read `/json/cfg`; a change to any path in the plan or to the refusal conditions stops with `PRESET_CONFLICT`
   (the existing concurrent-change code).
4. Exactly one `POST /json/cfg`, never repeated. Besides the changed values it **always** carries the values that the
   firmware would otherwise reset: `hw.led.rgbwm`, `hw.led.fps` and `light.gc.{val,bri,col}`, set to the backup value
   where that setting is being restored and to the target's current value otherwise. No `rb`, `sv` or `pin`.
5. The answer `{"success": true}` proves nothing. Poll `/json/cfg` until the sent values match. Report `mismatch`
   paths and `unexpected_changes` (any other path that differs from step 3, names only). Never correct or roll back.

A settings PIN lock is rejected by the device (HTTP 401) and reported as `ACCESS_DENIED` with `not_applied`, as are
HTTP 400 and 403; the server never sends a PIN. Timeouts follow the preset writes (`WRITE_OUTCOME_UNKNOWN`,
`VERIFICATION_MISMATCH`, `no_replay`). Any path in `mismatch` or `unexpected_changes` makes the call fail with
`VERIFICATION_MISMATCH` and no reboot is sent.

Recovery is a new explicit call with `backup_id=prior_backup_id`; it is bound by the same rules, so it cannot undo an
added color order map or a newly enabled matrix. Nothing a restore writes makes the target refuse that later call.

## Reboot

A change under `hw`, or to `if.sync.send.en`, is marked `needs_reboot` (conservative: the source does not settle which
of them apply live). Without `reboot=true` the result reports `reboot_required: true`. With `reboot=true`, only after a
verified readback and only if `reboot_required`, the server sends one `{"rb": true}` to `/json/state`, waits up to 60
seconds for the controller to report a lower uptime and reads the configuration again. Result `reboot`: `not_needed`,
`not_requested`, `verified`, `mismatch` or `unconfirmed`. The reboot is never sent in the configuration POST (it could
run before the save) and never repeated. `unconfirmed` fails the call with `WRITE_OUTCOME_UNKNOWN`. `reboot=true` is
refused before any write when the controller reports no uptime. A call that finds nothing to change sends no reboot, so
a reboot that was not requested with the restore is done in the WLED interface or by power.

Readback before a reboot shows the running configuration, not that it was saved: `persistence` is `unverified` unless
the reboot readback matched.

## Acceptance scenarios

| ID | Requirement | Scenario (mock firmware reproducing the source quirks) |
| --- | --- | --- |
| CFGR-T01 | CFGR-01, CFGR-02 | Backup stores the response verbatim; no result or log holds values from it; missing `um` or a failed read gives `configuration=null` and `ok=false` |
| CFGR-T02 | CFGR-03 | For every backup and target combination, including hostile backup content, the payload holds allowlisted keys only; no network or security key |
| CFGR-T03 | CFGR-04 | Payload always carries the compensation keys; absent-key reset, append-only color map and linked-remote clearing in the mock cause no unplanned change or a refusal |
| CFGR-T04 | CFGR-05 | Dry run lists every changed setting, sends no POST and creates no file |
| CFGR-T05 | CFGR-06 | Hardware keys only with `hardware=true` and equal `arch`; refusals for version, I2C, linked remote and size |
| CFGR-T06 | CFGR-07 | Prior backup exists before the POST; backup failure sends nothing; one POST; mismatch and timeout are reported, not retried |
| CFGR-T07 | CFGR-08 | No reboot without `reboot=true` or without need; one reboot request after verification; `unconfirmed` when the controller stays away |

## Hardware evidence

Required by the issue and not replaceable by mocks. One bounded, separately authorized run (at most a second for unclear
items) on named controllers with physical access and the configuration saved outside git first:

1. `/json/cfg` of the real build has the expected keys and no password fields.
2. A non-hardware restore changes exactly the planned paths; everything else, including network settings and the gamma,
   white mode and frame rate values, is unchanged after a reboot.
3. A hardware restore of an LED length or color order change applies and survives a reboot.
4. The reboot request and the uptime-based detection work.

The run of 2026-12-28 covered a non-hardware restore (name and boot brightness), a color order restore and the reboot
with uptime detection on one ESP32-C3 with WLED 16.1.0. For item 1, the saved `/json/cfg` of both controllers of that
run holds no password values, only their lengths, and the MQTT user name field (empty there); network names and address
settings are included, so a backup stays sensitive, and usermod settings were not examined for secrets
([record](../validation/backup-restore.md#hardware-acceptance-of-347-and-348-2026-12-28)).

A follow-up run restored the non-hardware settings of one controller onto the other (14 paths) and recovered with the
stored `prior_backup_id`, both verified by readback and without a reboot
([record](../validation/backup-restore.md#follow-up-run-configuration-restore-from-one-controller-to-the-other)).

Not settled by source reading and staying unverified unless a run covers them: I2C pin clearing, clearing of linked
remotes, color map appending, which changes need a reboot, the request size limit of the web server, ESP8266 buffer
truncation, other chip types, usermod builds and restore onto a replacement controller with different hardware.
