# Write warnings: boot preset delete and UDP sync send

Requirements of [#335](https://github.com/descipar/wled-mcp/issues/335). **Implemented, not yet in a wled-mcp
release**; mock tests and a bounded hardware run
([validation](../validation/hardening.md#issue-335-validation-write-warnings)). Source: proposals `2026-12-27-P2` and `2026-12-27-P3` of the
[research report](../research/2026-12-27.md), selected by the maintainer in the project session, 2026-12-27. Items marked
*proposed default* are technical choices that were not individually confirmed. Acceptance criteria are in the issue.

Both warnings are advisory. They never refuse, confirm or change a write.

## Firmware facts

Source reading only, not hardware evidence; v16.0.1 `29b389df1c1aaec6ff53aea742d17063b985906c`, v16.1.0
`3104d5cc867b157d5836928af32085ca66786e32`.

- `/json/info` reports the boot preset as `leds.bootps` (0 means none). v16.0.1
  [`deletePreset`](https://github.com/wled/WLED/blob/29b389df1c1aaec6ff53aea742d17063b985906c/wled00/presets.cpp) leaves
  the setting pointing at the deleted ID;
  [v16.1.0](https://github.com/wled/WLED/blob/3104d5cc867b157d5836928af32085ca66786e32/wled00/presets.cpp) clears it and
  saves the configuration.
- `/json/state` reports `udpn.send` and `udpn.sgrp`. In both releases
  [`notify()`](https://github.com/wled/WLED/blob/3104d5cc867b157d5836928af32085ca66786e32/wled00/udp.cpp) sends nothing
  without send enabled or with no send group, and depends further on the connection and on settings that the state does
  not report.

Observed on hardware (16.1.0, [run](../validation/hardening.md#hardware-run-2026-12-28)): a firmware setting that the
state does not report can stop propagation. With "send on direct change" (`if.sync.send.dir`) off, a warned write did not
reach the second controller.

## Requirements

| ID | Requirement |
| --- | --- |
| WARN-01 | When the `/json/info` read that `wled_delete_preset` already makes reports `leds.bootps` as an integer equal to the preset ID, the dry run and the result carry one warning. It states that the preset is the configured boot preset, that after the delete it cannot be applied at boot (depending on the firmware release the setting stays pointing at the empty ID or is cleared), and that restoring the snapshot writes only the preset, never the boot setting. |
| WARN-02 | A missing, non-integer or different `bootps` gives no warning. The delete is not refused and needs no new flag. |
| WARN-03 | When the fresh `/json/state` read that a light-changing write already makes reports `udpn.send` as boolean `true`, the dry run and the result carry one warning that the change may also be applied to other WLED controllers. The wording states a possibility, not an observed event. A missing, `false` or non-boolean value gives no warning. *Proposed default:* also no warning when `udpn.sgrp` is reported as integer `0`, and none when the plan sends no write. |
| WARN-04 | WARN-03 covers `wled_set_state`, `wled_patch_segments`, `wled_replace_layout`, `wled_activate_preset`, `wled_apply_scene`, `wled_apply_room` and `wled_apply_zone` (attributed to the target device in multi-target results). *Proposed default:* `wled_plan_scene` and `wled_plan_zone` carry it too whenever their plan sends a write (`wled_plan_zone`: only with `segments`), because the apply dry run returns exactly their plan. *Proposed default:* it also covers `wled_start_signal`, `wled_cancel_signal` when it sends a restore, and the preset writes that change live output (`wled_store_preset`, `wled_restore_preset`, `wled_save_playlist`, `wled_import_presets`). It does not cover `wled_save_preset` and `wled_delete_preset`, which do not change the lights, or the automatic restore after a signal expires, which has no caller. |
| WARN-05 | No new device read, no changed payload, request order or request count, no new field, parameter or error code, no changed outcome. `udpn` is never written. The warning texts are fixed, echo no device-supplied value, and are the same over stdio and Streamable HTTP. |

## Behavior

The fixed texts are in `src/wled_mcp/write_warnings.py`. Both are entries of `warnings`.

| Case | Where the warning is |
| --- | --- |
| Boot preset delete | Envelope `warnings` of the dry run and of the result, also when the delete stays unverified |
| Single-device write | Envelope `warnings`; not when nothing was sent (`not_attempted`, or a layout that already matches) |
| `wled_plan_scene`, `wled_plan_zone`, apply dry runs | `data.targets[].warnings` of each device that the plan would write; none for a blocked, skipped or topology-only target |
| Scene, room and zone apply | `data.devices[].warnings`, once per device, only if one of its steps was sent; each step judges its own fresh read |
| `wled_import_presets` | Envelope `warnings`; not for a blocked import or one that stopped before its first write |
| Signals | `wled_start_signal` (dry run, start, unverified start) and a `wled_cancel_signal` that triggered a restore write; never the restore after expiry or at shutdown, and not `wled_get_signal_status` |

## Exclusions

No refusal, confirmation flag, `udpn.nn` or other payload change. No sync toggles or sync settings (W-STATE-08,
W-CFG-06). No claim which other controllers receive a change. Effect hints for ignored settings (`2026-12-27-P4`) are
deferred and have no requirement. The firmware review is [firmware-review.md](firmware-review.md).
