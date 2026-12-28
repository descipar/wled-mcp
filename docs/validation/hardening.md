# Hardening validation records

## Issue #334: live observation of WLED 16.1.0 (2026-12-28)

**Live observation, not hardware acceptance**: 16.1.0 stays `expected`, not `tested`. Authorized by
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
