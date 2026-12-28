# Compatibility and support matrix

What this server is tested on and how it treats WLED firmware versions. Introduced by
[#21](https://github.com/descipar/wled-mcp/issues/21) (S2-COMPAT-02); decisions DEC-020 (support
and version policy), DEC-013 (no support commitment) and ISSUE-21-DEC-002 (technical defaults,
[decision log](../decisions/stage-2.md)). Version and schema-evolution rules:
[versioning.md](versioning.md).

"Supported" means "covered by the checks listed here", not a support commitment: responses are
best effort and there is no security support (DEC-013, [README](../../README.md#support)).

## Support matrix

The README shows the first two columns; `tests/test_readme.py` checks that both agree.

<!-- support-matrix:start -->
| Area | Status | Evidence |
| --- | --- | --- |
| Python 3.13 | supported | CI `checks` job on both Linux runners; `requires-python` is `>=3.13,<3.14` |
| Linux amd64 | supported | CI `checks (ubuntu-latest, 3.13)`: lint, types, tests, `check_distribution.py` |
| Linux arm64 | supported | CI `checks (ubuntu-24.04-arm, 3.13)` on a native arm64 runner, same steps |
| HTTP container image, amd64 and arm64 | supported | CI `container` job per native architecture: image build, `--version`, loopback HTTP `tools/list`, `wled_list_devices`, clean stop |
| stdio via uvx on Linux | supported | `check_distribution.py` in both `checks` jobs: clean wheel install and uvx stdio handshake |
| Windows | experimental | No CI job; development platform notes in [DEVELOPMENT.md](../DEVELOPMENT.md#platform-notes) |
| macOS | experimental | No CI job; not run |
| WLED 16.0.1 | tested | Hardware acceptance on one RGB controller ([VALIDATION.md](../VALIDATION.md#issue-12-hardware-acceptance-2026-11-06)) |
| WLED 16.1.0 | tested | Source review ([SOURCES.md](../SOURCES.md#issue-334-wled-1610-review)) and hardware acceptance on one RGB controller ([record and limits](../validation/hardening.md#issue-334-hardware-acceptance-of-wled-1610-2026-12-28)); not yet in a wled-mcp release |
| WLED 16.x other than 16.0.1 and 16.1.0 | unknown | No claim; no source review recorded |
| WLED below 16.0.0, including 0.15.x | unsupported | Served with a warning, never refused |
<!-- support-matrix:end -->

CI (`.github/workflows/ci.yml`):

- `checks` on `ubuntu-latest` (amd64) and `ubuntu-24.04-arm` (arm64), Python 3.13, on every push
  and pull request: ruff, ruff format, mypy, agent setup, lock, private identifiers, `pytest`,
  `check_distribution.py`.
- `container` on the same runners, for pull requests and pushes to `main`: stages a non-release
  build and runs `scripts/check_container.py` (empty synthetic inventory: the image builds, starts,
  authenticates, serves the tool list and stops cleanly; no device or performance evidence).
- Both architectures run natively; no emulation is presented as evidence.
- No check is technically required yet; required-check enforcement comes with the DEC-018 branch
  ruleset after the visibility change (owner action, #90). Until then review treats these jobs as
  required.
- Run evidence: [validation/stage-2-release.md](../validation/stage-2-release.md).

Python 3.14 is declared only after it passes in CI and `requires-python`.

## WLED firmware tiers

DEC-020 sets the floor at WLED 16.0.0. `src/wled_mcp/compat.py` classifies `info.ver`:

| Tier | Versions | Meaning | Warning |
| --- | --- | --- | --- |
| `tested` | 16.0.1, 16.1.0 | Recorded hardware evidence | no |
| `expected` | none at present | Source-reviewed and mock-tested, without hardware evidence | no |
| `unknown` | every other release from 16.0.0 on | No claim either way | no |
| `unsupported` | below 16.0.0, including every 0.x release and any suffixed 16.0.0: pre-releases (`16.0.0-b1`) and builds (`16.0.0+mod`, `16.0.0-custom`) | Outside the support policy | yes |
| `unrecognized` | no leading ASCII-numeric `MAJOR.MINOR.PATCH` (other Unicode digits included) | Support cannot be determined | yes |

- `wled_get_state` reports `data.diagnostics.firmware_support` =
  `{"tier": ..., "minimum_supported": "16.0.0"}` and, for `unsupported` and `unrecognized`, one
  warning as the first entry of `warnings` (it does not repeat the device-supplied version, which
  stays in `data.firmware.version`).
- The tier is informational: no tool refuses a request because of it, no write plan, payload or
  verification depends on it, and other tools do not report it. `wled-mcp doctor`
  ([CLI](cli.md#doctor)) reads the tier from the `wled_get_state` result and uses
  `support_warning`.
- A version is promoted only with recorded evidence: to `tested` with a hardware record, to
  `expected` with a recorded source review plus mock tests. Promotion edits `TESTED` or `EXPECTED`
  in `compat.py` and the matrix above in the same change.

### Firmware behavior baseline

The server has no per-version behavior. Its WLED model is "baseline profile 0": derived from the
WLED v0.15.1 source; on 16.0.1 and 16.1.0 no difference that needs handling was observed beyond the following. The one 16-specific difference that needs
handling, the top-level `bs` blending key that WLED 16 stores in presets, is accepted as light state
on every firmware (ISSUE-66-DEC-001; TD-21-7): a 0.15.x controller is served like a supported one,
only with the warning. The [16.1.0 source review](../SOURCES.md#issue-334-wled-1610-review) (#334)
found changes that need no version-specific behavior. A version-specific branch needs a reviewed 16.x
difference that does first.

### Secured controllers

The server sends no device credentials and has no unlock path. One controller (WLED 16.0.1) in
three states (settings PIN and OTA lock both enabled, PIN only, OTA lock only) answered the probed
read tools normally (state, effects, palettes, preset list, preset read; others not probed)
([validation/hardware-checks.md](../validation/hardware-checks.md),
[#128](https://github.com/descipar/wled-mcp/issues/128)). The minimal write set (master state,
segment patch, preset store and delete) was applied and verified in each state; other writes under
a lock were not run. A refused read (HTTP 401 or 403, for example from a proxy) is
`INVALID_RESPONSE` with the status code and is not retried (`tests/test_state_catalogs.py`); HTTP
authentication in front of a controller stays unsupported.

## Evidence

- Firmware tiers and transports: `tests/test_compat.py` (every tier, one warning, identical stdio
  and HTTP envelopes, identical writes on 0.15.1 and 16.0.1).
- Contract and data compatibility with retained releases: `tests/test_upgrade_compat.py`,
  fixtures in `tests/fixtures/compat/`.
- CI runs and limits: [validation/stage-2-release.md](../validation/stage-2-release.md).
