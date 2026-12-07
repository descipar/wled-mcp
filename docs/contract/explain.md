# Lighting explanation (S3-EXPLAIN-01/-02, #30)

`wled_explain_lighting(device_id, segment_id?, requested?)` is a read-class, idempotent,
non-destructive tool in every profile and under every per-device ceiling. It explains why a light
change may not appear or persist on one configured controller; calling it means a change was
reported as ineffective (the tool never decides that). Both transports use the same contract.

It reads one fresh `/json/state` and one fresh `/json/info` under the per-device lock and one total
deadline, combines them with process-local evidence and returns observed facts, inferred candidate
causes and explicit uncertainty. It never writes, polls, caches, opens a stream, stops playback,
disables an input or applies a corrective change. `application=not_attempted`,
`verification=not_requested`.

## Request

- `device_id` (required); `segment_id` (optional, must exist in the device state, else
  `VALIDATION_ERROR`, also when the state has no segment list); `requested` (optional):
  `white_channel` (boolean), `effect_id`, `palette_id` (integers). Unknown fields are
  `VALIDATION_ERROR`.
- `requested` is checked only against ranges and capabilities the device reports (`info.fxcount`,
  `info.palcount`, the segment's colour capability). No catalog is read; effect behaviour and
  colour accuracy are not judged.

## Result (`data`)

`device_id`, `read_started_at` and `captured_at` (UTC), `firmware` (`version`, `build_id` only),
`observations`, `inferred_causes`, `conclusion` and `limits`. `data` is capped at 32 KiB and 16
causes; exceeding either returns a safe `INVALID_RESPONSE`.

**Observations** carry `id`, `kind` (`reachability`, `device_state`, `playback`, `realtime`,
`nightlight`, `sync`, `capability`, `last_control`), `source` (`/json/state`, `/json/info` or
`process_memory`), `observed_at`, `age_seconds`, `stale`, `status` (`observed`, `unknown`,
`unavailable`), a small bounded `value` and `missing_indicator`. A key the device does not report
is `unknown` with `missing_indicator=true`, never `false`; a key of the wrong type is
`unavailable`.

Allowlisted indicators (nothing else is read or returned): `state.on`, `state.bri`, `state.pl`,
`state.ps`, `state.nl.on`, `state.nl.tbri`, `state.nl.rem`, `state.lor`, `state.udpn.recv`, `info.live`, `info.lm`, `info.ver`,
`info.leds.count`, `info.fxcount`, `info.palcount` and `info.vid` (as `firmware.build_id`).
Addresses, MAC, BSSID, sync group masks, Wi-Fi or network configuration and raw state/info are
never returned. Both text indicators are bounded to 32 characters; anything outside their pattern
is `other`:

- `info.lm` starts with a letter and uses letters, digits, space and `. / + _ -`; also `other` if
  it contains a dotted digit group (address-like) or only at least twelve hexadecimal digits with
  optional separators (MAC-like). An empty `lm` is an empty string (no realtime source).
- `info.ver` starts with a digit and uses letters, digits and `. + _ -` (no spaces or slashes;
  dots between digit groups are allowed).

Field meanings follow the WLED JSON API: `pl` is the running playlist preset ID (-1: none), `lor`
the realtime override (0: realtime may override; 1 or 2: local state overrides realtime),
`info.live` whether realtime data is received, `udpn.recv` whether UDP sync receive is enabled,
`nl.on` an active nightlight.

**Inferred causes** carry `code`, `confidence` (`high`, `medium`, `low`, `unknown`), `evidence`
(observation IDs), `contradicting_evidence`, a fixed `statement` and `next_checks`. Statements and
checks are fixed texts (no device text is copied); next checks name read tools or manual steps and
are never executed.

| Code | Basis | Confidence |
| --- | --- | --- |
| `MASTER_OFF_OR_ZERO_BRIGHTNESS` | `state.on` false or `state.bri` 0 (observed) | high |
| `REQUESTED_CAPABILITY_UNSUPPORTED` | requested ID outside the reported range, or no white channel on the segment (observed) | high |
| `PLAYBACK_ACTIVE` | `state.pl` >= 0 | medium |
| `REALTIME_INPUT_ACTIVE` | `info.live` true; `state.lor` > 0 is contradicting evidence | medium, low when contradicted |
| `NIGHTLIGHT_ACTIVE` | `state.nl.on` true; the statement adds the target brightness and remaining seconds when `state.nl.tbri` and `state.nl.rem` are usable ([state-extras](state-extras.md)) | medium |
| `SYNC_RECEIVE_ENABLED` | `state.udpn.recv` true (a possibility, not an event; a firmware default, so not an explanation) | low |
| `LAST_WRITE_VERIFICATION_MISMATCH` | last recorded control outcome had `verification=mismatch` | medium |
| `LAST_WRITE_UNCERTAIN` | last recorded control outcome had `application=unknown` | medium |
| `UNATTRIBUTED_MISMATCH`, `INSUFFICIENT_EVIDENCE` | together whenever no indicator-based cause exists besides `SYNC_RECEIVE_ENABLED` and the last-write codes | unknown |
| `DEVICE_UNREACHABLE`, `DEVICE_TIMEOUT` | the read failed (see below) | medium |

Rules: all competing candidates are listed; no single root cause and no probability ranking. An
inferred cause from one snapshot is never above `medium`; only a directly observed fact may be
`high`. No cause names an external actor. Process-memory evidence older than 300 seconds has
`stale=true` and limits its cause to `low`. `conclusion` is `observed_blocker` (a high-confidence
observed fact), `candidates_only` (at least one indicator-based candidate other than
`SYNC_RECEIVE_ENABLED`) or `insufficient_evidence`. The last-write causes alone make no conclusion:
the mismatch is a fact, its explanation is not.

`limits` are fixed texts: single non-atomic snapshot, no causality proof or actor attribution,
process memory lost on restart, allowlisted indicators only; when no indicator explains the
change, a further limit says absence of an indicator does not prove absence of a cause.

## Process-local control evidence

The dispatcher records, per configured device, only the latest control or manage call that may have
reached it (`application` applied, not applied or unknown, including a crashed call): operation
name, finish time, `application`, `verification` and error code from the fixed vocabulary. No
argument, light value or request body is kept. Refusals, validation errors, dry runs and reads are
not recorded. The store is bounded by the configured devices and lost on restart (`last_control`
is then `unknown`).

## Failures

`UNREACHABLE` and `TIMEOUT` keep the safe error envelope and additionally return `data` with
process-memory observations only (last observed reachability and last control outcome) and the
matching cause; no device observation is invented. Other failures return the error envelope
without `data`.

## Interpretation

A read-only observation aid, not a diagnosis: it does not prove why a change failed, who or what
issued a competing input, or that the light output matches any request. Behaviour on selected
controllers is not hardware-validated (see the validation record).
