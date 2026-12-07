# Read-side extras: runtime diagnostics and palette colours (#238)

Contract for two additive read features. Both use data the controller already serves, add no
tool and no write path, and take no address or URL parameter. Requirement IDs `READ-DIAG-*`
and `READ-PAL-*` are defined here; validation evidence is in
[validation/m10.md](../validation/m10.md).

## Runtime diagnostics (`wled_get_state`)

`data.runtime` is a sibling of `firmware` and `capabilities`, built by `runtime_view` in
`readmodels.py` from the `/json/info` object read for the same call.

| ID | Rule |
| --- | --- |
| READ-DIAG-01 | Fields and units below; each is an integer, or `null` when not reported or malformed. |
| READ-DIAG-02 | The block is built from an explicit allowlist. `ssid`, `bssid`, `mac`, `ip`, network settings and every other `info` key never appear in it. `raw.info` and `redacted_info_keys` are unchanged. |
| READ-DIAG-03 | No extra request: `wled_get_state` still reads exactly `/json/state` and `/json/info`. |
| READ-DIAG-04 | Growth is additive and small (about 250 characters of response); the tool description and schema are unchanged. No verdicts, thresholds or health labels. |

| Field | Source | Valid range |
| --- | --- | --- |
| `uptime_seconds` | `uptime` (seconds) | >= 0 |
| `free_heap_bytes` | `freeheap` (bytes) | >= 0 |
| `min_free_heap_bytes` | `minfreeheap` (bytes, ESP32 only) | >= 0 |
| `wifi.signal_percent` | `wifi.signal` | 0 to 100 |
| `wifi.rssi_dbm` | `wifi.rssi` (dBm, negative) | -127 to 0 |
| `wifi.channel` | `wifi.channel` | 0 to 255 |
| `filesystem.used_kb`, `filesystem.total_kb` | `fs.u`, `fs.t` (KB) | >= 0 |
| `filesystem.used_percent` | derived `used * 100 / total`, one decimal | only when `total > 0` and `used <= total`, else `null` |

`unavailable` lists the names (as in the table, for example `wifi.rssi_dbm`) of every value that is
`null`. An absent field is only listed (older firmware, or an ESP8266 without `minfreeheap`); a present
but malformed value (wrong type, `bool`, out of range, a non-object `wifi` or `fs`, inconsistent
filesystem totals) is also `null` and adds one warning. Normalization never fails the call.

## Palette colours (`wled_get_palettes`)

The optional boolean `include_colors` (default `false`) reads `/json/palx`. With the default the
request and response are exactly as before and `/json/palx` is not requested.

| ID | Rule |
| --- | --- |
| READ-PAL-01 | Opt-in only. With `include_colors=true`, palettes that have data gain `colors`, and `data` gains `colors_status` (`available` or `unavailable`), `colors_reason` (`null` or a reason) and `colors_source` (`device`, `cache` or `null`). |
| READ-PAL-02 | Bounds: pages are read one after another under the existing per-device lock and deadline, at most 32 pages (8 palettes each) and only as many as `/json/pal` needs; at most 18 stops per palette (the firmware gradient maximum). Hitting a cap adds one warning. The page index is built by the server. |
| READ-PAL-03 | Cache: one unit per device, separate from the names, with the existing TTL (`http.catalog_cache_seconds`; 0 stores nothing) and invalidation by the `(ver, vid)` of the fresh info read; `refresh=true` bypasses it. Failures are not cached. |
| READ-PAL-04 | Unsupported or malformed answers never fail the call: names are returned, `ok` stays true, `colors_status` is `unavailable` with one warning, and no partial colours are shown (all pages or none). |
| READ-PAL-05 | Read-only: only `GET /json/palx?page=N`; nothing is written and palette upload or removal is not part of this contract. |

`colors` is a list of stops: `{"position": 0-255, "rgb": [r, g, b]}` or, for references the firmware stores
instead of a colour, `{"slot": "r"|"c1"|"c2"|"c3"}` (random and colour slots 1 to 3; no RGB is invented).
Palettes without data have no `colors`. IDs that `/json/pal` does not list are ignored with one warning;
palettes without data add one warning with a count.

| `colors_reason` | Cause |
| --- | --- |
| `palx_unsupported` | HTTP 404: firmware without `/json/palx` (update to WLED 16.0.0 or later; names remain available). |
| `palx_malformed` | Invalid JSON or shape, an out-of-range value, an unknown slot name, or another non-timeout error answer. |
| `palx_busy` | HTTP 503: the controller was busy; retry later. |
| `timeout`, `unreachable` | Failure on any page; the whole colour read is discarded. Reads are idempotent and may be repeated. |

The resource `wled://devices/{controller}/palettes` stays names-only.

## Scenarios

| ID | Scenario | Tests |
| --- | --- | --- |
| S-238-1 | Full info gives every field, units and derived percent | `tests/test_read_extras.py` (diagnostics) |
| S-238-2 | Missing and malformed fields are null, listed, warned only when malformed | `tests/test_read_extras.py` (diagnostics) |
| S-238-3 | No identifiers in `runtime`; two reads; `raw.info` unchanged | `tests/test_read_extras.py` |
| S-238-4 | Default `wled_get_palettes` makes no `/json/palx` request | `tests/test_read_extras.py` (palettes) |
| S-238-5 | Pages, stops, slots, caps and count mismatch | `tests/test_read_extras.py` (palettes) |
| S-238-6 | 404, malformed answers and a timeout on a later page | `tests/test_read_extras.py` (palettes) |
| S-238-7 | Cache hit, refresh, version change, TTL 0, failures not cached | `tests/test_read_extras.py` (palettes) |
| S-238-8 | Only GET and a server-built page index; no identifiers in palette output | `tests/test_read_extras.py` (palettes) |
