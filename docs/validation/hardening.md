# Hardening validation records

## Issue #334: live observation of WLED 16.1.0 (2026-12-28)

**Live observation, not hardware acceptance**: at this point 16.1.0 stayed `expected`; the
[acceptance below](#issue-334-hardware-acceptance-of-wled-1610-2026-12-28) followed. Authorized by
[ISSUE-334-DEC-001](../decisions/hardening.md): one selected test controller (ESP32-C3, 133 RGB LEDs, 1D), a local stdio
build of the candidate with a scratch data directory and a one-device inventory, one run, no discovery, no strobe, blink
or lightning effect, no configuration change, no firmware update. The source review is the primary record
([SOURCES.md](../SOURCES.md#issue-334-wled-1610-review)).

Read-only observations:

- Firmware `16.1.0`, build 2612240; `wled_get_state` reported tier `expected`, no warning.
- 223 effects (`Analog Clock 2D` 220, `Morse Code` 221, `Xmas Twinkle` 222) and 73 palettes (`Fireworks` 72, colours
  read through `/json/palx`). The `Meteor` and `Morse Code` `fxdata` strings equal the reviewed source.
- `wled_search_effects` with `flashing` `occasional`/`frequent`: catalog `reviewed`, the eight curated flashers found at
  their exact IDs, no stale or ambiguous mapping.
- `wled_get_live_snapshot`: `/json/live` answered 501 (unavailable), so live colours were not observed.
- Explain, preset list and preset read answered normally. The info object reported the boot preset setting.

Writes, each verified by the server readback: brightness on an off master, power on, a patch to a non-flashing effect
(`Breathe`), a split into two segments and back to one, a changed default transition, and saving, activating and
deleting a preset in a free slot that was not the boot preset. Two calls were first rejected by argument validation
before any write (a wrong field name, a new segment without colours). After the delete, the active-preset marker still
named the deleted ID (the tool warned).

Restore: activating the stored boot preset and switching off. Verified by read-only requests: off, brightness 47,
presets identical to the snapshot (one entry `Solid` in slot 1), default transition 700 ms, one segment over all 133
LEDs with its original effect, palette and colours, boot preset setting unchanged. One difference: the active-preset
marker reads none instead of 1. It is not part of the recorded baseline.

Not observed: boot preset delete, the main-segment fallback, matrix behavior, nightlight, playlists, signals, scenes,
HTTP transport and any flashing effect.

## Issue #334: hardware acceptance of WLED 16.1.0 (2026-12-28)

Authorized by [ISSUE-334-DEC-002](../decisions/hardening.md), including its widening, on the same test controller
(ESP32-C3, 133 RGB LEDs on one bus, 1D, current limiter 850 mA, settings and OTA locks off). Server: a build of this
branch at commit `eaa14bf` (runtime code unchanged since except the tier data in `compat.py`; the `tested` value itself
was checked with mocks only), local stdio and a local loopback HTTP service on a macOS
development host, scratch data directory, one-device inventory. No hub, no discovery scan, no firmware update or flash.
Scope: the [Issue-12 acceptance](../VALIDATION.md#issue-12-hardware-acceptance-2026-11-06) as far as it applies here,
plus the features added since. Results rest on controller readback; nobody watched the strip.

It was one session of about 20 minutes in staged scripts, not one uninterrupted pass: the main-segment, preset, room,
effect-search, live-snapshot and matrix stages were restarted after script errors or wrong expectations, the reboot ran
twice and the HTTP stage was started five times. The earlier live observation above was one separate run.

Setup steps the server has no tool for used direct requests to the controller: selecting a main segment, removing a
segment, setting a temporary boot preset, reboot, the matrix settings and restoring the nightlight target.

| Item | Result |
| --- | --- |
| P0, H01, H02: baseline, facts, reads | Passed. Three reads 30 s apart equal; 223 effects and 73 palettes; effect, palette and preset tools equal to the controller's endpoints; missing preset `PRESET_NOT_FOUND` |
| H04: power, brightness, effect | Passed. Brightness 0 with power on refused; brightness on an off master keeps it off; per-call transition leaves the default; effect, speed, intensity, colour read back; transition dimming accepted |
| H05: segment patch and layouts | Passed. Dry run, one to two, two to one, one to three; stale IDs removed; a patch leaves the other segment unchanged |
| H06: presets | Passed. Save, conflict, overwrite after snapshot, lowest free ID, saved entry classified `state`, activation, delete, repeated delete `PRESET_NOT_FOUND` |
| Snapshot restore, export, import, supplied-state store | Passed |
| Playlist | Passed. Save, activate, next step, ended by activating a preset |
| Nightlight | Passed. Start and cancel |
| Temporary signals | Passed. Restore after the duration and after cancel |
| Groups, rooms, scenes, zones | Passed on the one controller. A room with designated segments refuses a master change, as specified |
| Explain, effect search, 1D layout preview, service status | Passed |
| Effects, new and flashing | IDs 1, 22 to 26, 57 and 221 ran about 2 s each at brightness 15 and read back; 66, 220, 222 and palette 72 read back |
| Boot preset delete | Passed, with a temporary boot preset: the boot setting read 0 and the saved configuration followed; deleting another preset kept it |
| Main-segment fallback | Matches the source review: removing the main segment gives 0 while segment 0 is active, else the last active segment. The server's layout writes select the new main segment themselves |
| Reboot | Passed. Stored preset persisted; boot preset applied (on, brightness 47, `ps` 1, default transition 700 ms) |
| Matrix (temporary 19 x 6 setting with 19 trailing LEDs) | Passed: matrix layout, patches, 2D effect, trailing segment forced to rows 0..1 and preserved. The server refuses to create a trailing strip segment and to preview 2D, as specified |
| H07: offline | Passed against a closed loopback port: `UNREACHABLE`, `not_attempted` for a read and a write. A read during a reboot succeeded after the client's retry, so no failure was seen on the controller |
| H03, stdio | `wled_get_state` 20 calls: concurrency 1 14 requests/s, p50 70 ms; 4: 14 requests/s, p50 271 ms; RSS about 78 MiB |
| H03, loopback HTTP | Listening after 0.7 to 1.6 s, idle RSS about 75 MiB, under 90 MiB after load; `tools/list` 175 to 374 requests/s at concurrency 1, 4, 16; `wled_get_state` p50 67 to 77 ms at concurrency 1 and 241 to 298 ms at 4; all HTTP 200; body 262,143 bytes 200, 262,145 bytes 413 |
| HTTP access and writes | Missing or wrong token 401, foreign Origin or Host 403, token absent from the log; H04 to H06 subset applied and verified |
| D1 to D3: SIGTERM drain | Passed. One write finished before the signal and three in flight were applied and verified; three later calls were refused at connect; exit 0 after 1.2 s |
| Live colour snapshot | Unavailable: `/json/live` answers 501 on this build |

Observations:

- After the matrix setting was switched off at runtime, the controller later reported 114 LEDs and one segment over 0..19
  until a reboot restored 133. The settings handler and matrix setup code are the same in 16.0.1. The server refused a
  layout beyond the reported count before any write.
- Saving the configuration also stored the runtime nightlight target of the nightlight test; it was restored.
- The test script stopped several times on its own wrong arguments or expectations (main-segment redirect, a
  master change on a segment-scoped room, trailing strip creation, 2D preview). Those items were repeated; no server or
  firmware result contradicted the source review or the contracts.

Restore, verified: state, presets and `/json/cfg` equal the snapshot taken before the run (off, brightness 47, presets
only `Solid` in slot 1, default transition 700 ms, one segment over 133 LEDs, boot preset 1, active-preset marker as
before the run). The stored `/cfg.json` differs only in its build stamp `vid`, rewritten by the configuration saves.

Not covered: visual checks of colours, animation, dimming and flashing; live colour values; physical matrix, RGBW, CCT,
multi-bus and other controllers; multi-device scenes and rooms; power cycle (software reboot only); settings PIN, OTA
lock and other locked states; realtime input; hub, deployed container, staged uvx release, update and rollback; socket
counts under load and stdio drain under a host; discovery, `wled_add_device`, discovery ranges and snapshot deletion.

## Issue #335 validation: write warnings

Requirements: WARN-01 to WARN-05 of [contract/write-warnings.md](../contract/write-warnings.md), including its proposed
defaults, adopted as technical defaults and not owner answers. Mocked evidence (`tests/test_write_warnings.py`, mock
transports and `tmp_path`, no device contact) plus the [hardware run](#hardware-run-2026-12-28) below.

Covered: both warnings on dry run and result; silent values of `udpn` and `bootps`; `sgrp` 0 and a plan without a write;
identical request logs and POST bodies with and without the condition; uncertain writes keep the warning and are not
replayed; per-device attribution for scene, room and zone; signal start, cancel and expiry. Every tool of WARN-04 already
made a fresh `/json/state` read, so no read was added.

Not covered by the mocks: what a real controller does with sync send (see the hardware run); separate stdio and
Streamable HTTP runs for these texts (both transports call the same operations).

### Hardware run, 2026-12-28

Decision: [ISSUE-335-DEC-001](../decisions/hardening.md). Server at `8d774fe` over stdio MCP (profile `full`, temporary
inventory with controller A only); A is the selected test controller, B a second designated controller, both on firmware
16.1.0.

Boot preset (sync off): a temporary preset was saved into a free slot with `wled_save_preset` and the boot preset was
pointed at it by a direct configuration write, not through the server.

| Step | Result |
| --- | --- |
| Dry-run delete of another, non-boot preset | No warning |
| Dry run and real delete of the temporary boot preset | Warning on both; the real delete was applied and verified |
| Boot setting afterwards | The firmware reported no boot preset (cleared to 0, as described for 16.1.0) |
| Restore | The original boot preset setting was restored |

UDP sync (`udpn` set by direct state writes, not through the server):

| Condition on A | Warning | B |
| --- | --- | --- |
| Send off: write | None | Unchanged |
| Send on, send group 0: dry run and write | None | Unchanged |
| Send on, an otherwise unused send group also set as B's receive group: dry run | Warned | Unchanged |
| The same, real write, with A's "send on direct change" setting (`if.sync.send.dir`) off | Warned; applied and verified | Unchanged |
| The same kind of write with that setting temporarily on | Warned | Took over on/off, brightness and colour |

So the warning can appear although nothing propagates, consistent with its "may" wording.

Restore: state and presets of both controllers and the configuration of B match the baseline. The configuration of A
differs in one field: `nw.linked_remote` `[""]` became `[]` (firmware normalization on a configuration save; ESP-NOW
off).

Not covered: the other WARN-04 tools, the HTTP transport, firmware 16.0.1 on hardware, a visual check, and any effect on
other devices on the network (not probed).
