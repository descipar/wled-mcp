# State extras: nightlight, default transition and playlist advance (#239)

Three optional fields of `wled_set_state` (class `control`). No new tool, no preset, playlist or
configuration write, no address or URL parameter. Requirement IDs `STATEX-*` are defined here;
evidence is in [validation/m10.md](../validation/m10.md); firmware facts are pinned in
[SOURCES.md](../SOURCES.md) (Issue-239 section); the decisions are
[ISSUE-239-DEC-001](../decisions/m10.md).

## Fields and wire mapping

| Field | Type / range | Wire |
| --- | --- | --- |
| `nightlight` | object: `on` (bool, required), `duration_minutes` 1-255, `mode` `instant` / `fade` / `color_fade` / `sunrise`, `target_brightness` 0-255 | `nl: {on, dur, mode 0-3, tbri}` (cancel: `nl: {on: false}`) |
| `default_transition_ms` | integer 0-65500, nearest 100 ms (half upward), 1-49 rejected | `transition` (tenths of a second) |
| `next_playlist_step` | boolean, only `true` is meaningful | `np: true` |

`transition_ms` is unchanged: it is the one-call `tt` and a modifier of the same call. Both transition
fields may be sent together and stay distinct in the plan.

## Rules (identical for `dry_run` and the live call, all before any write)

| ID | Rule |
| --- | --- |
| STATEX-01 | Nightlight write. A start needs `duration_minutes` and `target_brightness`; `mode` defaults to `fade`. All four wire fields are sent (a partial `nl` keeps firmware values). A cancel is `nightlight={"on": false}` and accepts no other nightlight field. `target_brightness=0` is allowed and the device ends off. A `sunrise` longer than 60 minutes is rejected (firmware limit). |
| STATEX-02 | Default transition write: same rounding and 1-49 ms rejection as `transition_ms`; `0` is allowed; `persistent_transition_touched` in the plan is `true` only when the field is given. It is the runtime value; the configuration (`/json/cfg`) is not written and the device may return to its configured default after a restart. |
| STATEX-03 | Playlist advance: needs a running playlist in the fresh read (`active_playlist_id` not null), else `VALIDATION_ERROR` and zero POSTs. It is exclusive: rejected with any other field. `false` is rejected (omit it). |
| STATEX-04 | Omission and validation. At least one of `on`, `brightness`, `nightlight`, `default_transition_ms`, `next_playlist_step` is required; `transition_ms` alone stays rejected. An omitted `nightlight` neither starts nor cancels one; omitted fields are never sent. A nightlight start is rejected together with `brightness` or `on=false`, and on a master that resolves to off. Master power rules (ISSUE-52-DEC-001) are unchanged. |
| STATEX-05 | Result and uncertain handling. The plan gains `nightlight`, `default_transition` and `playlist_advance` blocks and postconditions; one POST per call. The readback compares: `nl.on` (and `dur`, `mode`, `tbri` on a start), `transition` in tenths, and for `np` only that `pl` is reported (an integer, -1 after the end). A changed `bri` during a nightlight is not a mismatch. A timeout, unreachable readback or mismatch gives application `unknown` with no replay and no rollback; after an uncertain nightlight start treat it as possibly active and use `wled_get_state` as the recovery read. Do not retry `np` blindly: a repeated advance can skip steps. |
| STATEX-06 | Visibility. `wled_get_state` returns `state.nightlight` and `wled_explain_lighting` adds the indicators `state.nl.tbri` and `state.nl.rem` to the `NIGHTLIGHT_ACTIVE` cause (see below). |
| STATEX-07 | Docs, coverage rows W-STATE-04, W-STATE-07 and W-STATE-11 `supported`, schema budgets recorded in validation/m10.md. |

`np` verification is labelled `applied_step_not_individually_verifiable` in `plan.playlist_advance`
(with `playlist_id` and `preset_before`, informational). The firmware does not serialize `np`, so a step
cannot be confirmed; `wled_get_state` afterwards shows the current `active_preset_id`.

## Read model

`state.nightlight` (a sibling of `default_transition_ms`):
`{"active", "duration_minutes", "mode", "target_brightness", "remaining_seconds"}`. `mode` is one of the
four names. A missing `nl`, or a missing subfield of a present `nl` (the firmware serializes all of them), gives `null`
without a warning; a malformed `nl` or value gives `null` for it
and one warning, never an exception. `remaining_seconds` (plausible 0 to 15300, one shared bound for the state read and the explain indicator
`state.nl.rem`) is `null` when the nightlight is inactive (the
firmware reports `-1`) or unreadable. `dur`, `mode` and `tbri` echo the last set values while inactive
(confirmed on a controller, 2026-12-11). `transition` is read in tenths and reported as
`default_transition_ms` = tenths x 100.

`wled_explain_lighting`: `NIGHTLIGHT_ACTIVE` keeps its confidence (medium). With the new bounded integer
indicators `state.nl.tbri` and `state.nl.rem` its statement says toward which brightness the device is
fading and about how many seconds remain, and that the brightness change is expected, not a fault. An absent
or unusable value is left out of the text and the evidence list.

## Limits

A second `nightlight` start while one runs does not restart it (firmware initializes on the inactive to
active transition), and a switch to `sunrise` mid-run does not set up the sunrise effect; cancel first. The
plan carries a warning (not a rejection, the write is unchanged) when a start is requested while
`state.nightlight.active` is true. The `next_playlist_step` plan omits the "verifies the resolved master
power" postcondition because the power is not verified there. The runtime default transition and nightlight are not persisted. Out of
scope: `mainseg`, `lor`, configuration defaults (`/json/cfg` `nl`, `tr`), scenes carrying these fields,
writing presets or playlists. The signal manager already refuses an active nightlight.

Known gap (live finding, 2026-12-11, [validation](../validation/m10.md#live-run-record-issue-239-2026-12-11)):
for `instant`, `fade` and `color_fade` the firmware deactivates a nightlight at once when its
`target_brightness` equals the current brightness (`colorUpdated`, [SOURCES.md](../SOURCES.md)). The request is
accepted but never runs, so the readback ends as `VERIFICATION_MISMATCH` / `unknown`. Choose a different target
until the handling is decided (reject before the write, warn in the plan, or keep as documented).
