# WLED MCP

An unofficial [MCP](https://modelcontextprotocol.io/) server that lets an AI agent read and control
[WLED](https://kno.wled.ge/) LED controllers by name: power, brightness, segments, effects,
palettes, presets, groups, scenes and zones. It talks to each controller's JSON API on your network,
validates every change before sending it and reads it back afterwards. It runs as a subprocess of
your MCP host (stdio) or as a separate HTTP service. It is not affiliated with, endorsed by or
supported by the WLED project or MCPHub.

<!-- mcp-name: io.github.descipar/wled-mcp -->

**Status:** early software with `0.x` versions that may break between releases
([CHANGELOG.md](https://github.com/descipar/wled-mcp/blob/main/CHANGELOG.md)). Releases are distributed on PyPI as
[`wled-mcp`](https://pypi.org/project/wled-mcp/); a release that is not listed there
installs from its Git tag. The server is listed in the official
[MCP Registry](https://registry.modelcontextprotocol.io/) as `io.github.descipar/wled-mcp`.
The container image is not published to GHCR. Hardware acceptance is partial: one controller
on WLED 16.0.1 and 16.1.0. No support is promised
([Support](https://github.com/descipar/wled-mcp/blob/main/README.md#support)).

## What it does

- Self-hosted: no cloud service, account, MQTT broker or public endpoint. Controllers are one startup
  address or a named inventory in a TOML file; nothing is discovered unless you ask.
- Discovery and enrollment (M8): `wled_discover_devices`,
  `wled_set_discovery_ranges` and `wled_add_device` find and add controllers on request; the writes
  touch only the inventory file ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/discovery.md)).
- State, catalogs and effect search: normalized state and capabilities, each device's own effect
  and palette catalogs, effects filtered by firmware metadata or searched by curated properties ([partial `flashing` coverage, no photosensitivity guarantee](https://github.com/descipar/wled-mcp/blob/main/docs/contract/effect-search.md#flashing-coverage)); runtime diagnostics and opt-in palette colours (not yet released).
- Typed changes: power, brightness, a patch of selected segments or a replacement of the complete
  layout, with effects and palettes by name or ID checked against the device's catalog first; nightlight, default transition and playlist advance (not yet released).
- Zones and rooms: a zone file maps a physical region to devices and LED ranges (changes outside
  it are refused); a stored group can be a room that `wled_apply_room` addresses
  as a whole ([rooms](https://github.com/descipar/wled-mcp/blob/main/docs/contract/rooms.md)).
- Presets, groups and scenes: persistent presets with snapshots, restore, bundles and playlists; named groups and
  multi-device scenes with a dry-run plan; multi-controller preset backup and restore ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/controller-backup.md)) and restore of backed-up settings, never network or security ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/configuration-restore.md); not yet released).
- Observe and explain (read-only): sampled live LED colours, an explanation of why a change may not
  show, and a static SVG layout preview. None proves a cause or colour accuracy.
- Temporary signals: a colour on chosen segments for a bounded time, then restored only if nobody
  changed it; best effort, not a scheduler ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/signals.md)).
- Agent guidance and profiles: safe-lighting instructions and precise field descriptions served
  over stdio and HTTP; server-enforced profiles (`read-only`, `control`, `full`) and optional tool groups that serve a
  smaller tool list ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/profiles.md#tool-groups));
  the HTTP service has a bearer credential with Host and Origin allowlists.
- Catalog resources: the device list and a controller's effect and palette catalogs
  can be read as MCP resources (`wled://devices`, `wled://devices/{controller}/effects`); tools stay the primary
  path, as some clients ignore resources ([contract](https://github.com/descipar/wled-mcp/blob/main/docs/contract/resources.md)).

All tools, each with its read-only, write or destructive hint, are listed in the
[tool contract](https://github.com/descipar/wled-mcp/blob/main/docs/TOOL-CONTRACT.md#tools-at-a-glance).

<!-- wled-coverage:start -->
WLED feature coverage: 70 % of the planned scope, 59 % of WLED overall ([method and list](https://github.com/descipar/wled-mcp/blob/main/docs/WLED-COVERAGE.md)).
<!-- wled-coverage:end -->
## Safety model

- **Validate first.** A complete request is checked against the current device state before
  the first write; unknown fields and out-of-range values are rejected. Omitted fields mean
  "unchanged", never "reset".
- **Patch versus replace.** `wled_patch_segments` changes only the named segments; only
  `wled_replace_layout` removes segments that are not listed.
- **Dry run and verification.** `dry_run=true` returns the plan without writing. Writes are
  read back; a write that timed out is reported as possibly applied, never retried blindly.
- **Snapshots.** Overwriting or deleting a preset first stores a durable snapshot in the
  data directory. Restores, imports, supplied-state stores (`wled_store_preset`) and
  playlist saves change the live output before they store, and the previous lighting is not
  restored.
- **No hidden reach.** No discovery unless requested, within hard caps (RFC 1918, at most a /24). Controllers are
  inventory entries, the startup address or a confirmed `wled_add_device`, never a call parameter.
- **Authorization.** The MCP host authorizes people; annotations are hints only. HTTP
  requires its own token and Host/Origin allowlists even behind a hub: hub authentication
  alone does not protect direct access. Keep it off the internet; see the
  [residual risks and bounded review](https://github.com/descipar/wled-mcp/blob/main/SECURITY.md#practical-limits) (one review pass, no audit).

## Try it

You need [uv](https://docs.astral.sh/uv/), an MCP host that can start a stdio server and a
WLED controller reachable over HTTP. Replace `<version>` with the version of the
[latest release](https://github.com/descipar/wled-mcp/releases/latest). The commands install
that release from [PyPI](https://pypi.org/project/wled-mcp/) and are for a POSIX shell;
Windows is experimental
([compatibility](https://github.com/descipar/wled-mcp/blob/main/docs/contract/compatibility.md)).

1. Check the installation (no device, no configuration):

   ```text
   uvx --isolated --python 3.13 --from wled-mcp==<version> wled-mcp --version
   ```

2. Register the server in your MCP host with the command `uvx` and these arguments, each one separate
   (`<controller-address>`: IPv4 address or DNS name, optionally `:port`; used only when a tool needs it):

   ```text
   --isolated --python 3.13 --from wled-mcp==<version> wled-mcp --transport stdio --controller-address <controller-address>
   ```

   Ask the agent to list your WLED devices (`wled_list_devices`). Every write tool accepts
   `dry_run=true` to preview a change without touching the lights.

For several named controllers or per-device limits, use an inventory file instead: create it (contacts
nothing), then register `--config <absolute path>/wled-mcp/devices.toml --data-dir <absolute path>/wled-mcp` in
place of `--controller-address <controller-address>`.

```text
mkdir -p "$HOME/wled-mcp"
uvx --isolated --python 3.13 --from wled-mcp==<version> wled-mcp config init --config "$HOME/wled-mcp/devices.toml" --device-id desk --device-name "Desk strip" --base-url http://<controller-address>
```

More devices, the [inventory format](https://github.com/descipar/wled-mcp/blob/main/docs/QUICKSTARTS.md#inventory), the Git-tag route, a
checksum-verified wheel, the MCPHub Registry install note and the HTTP service are in the
[quickstarts](https://github.com/descipar/wled-mcp/blob/main/docs/QUICKSTARTS.md); updates, rollback and removal are in
[docs/DEPLOYMENT.md](https://github.com/descipar/wled-mcp/blob/main/docs/DEPLOYMENT.md). Dependencies resolve within the declared
ranges ([dependency policy](https://github.com/descipar/wled-mcp/blob/main/docs/contract/dependencies.md)). GitHub releases also attach a Claude Desktop MCPB bundle (it needs uv on the PATH of Claude Desktop); it is built along with each release, not tested by the project and comes without warranty ([details](https://github.com/descipar/wled-mcp/blob/main/docs/MARKETPLACE.md#claude-desktop-mcpb-bundle)).

## Compatibility

What the checks cover; the evidence and the firmware tiers are in
[docs/contract/compatibility.md](https://github.com/descipar/wled-mcp/blob/main/docs/contract/compatibility.md). This is not a support commitment (see [Support](https://github.com/descipar/wled-mcp/blob/main/README.md#support)).

| Area | Status |
| --- | --- |
| Python 3.13 | supported |
| Linux amd64 | supported |
| Linux arm64 | supported |
| HTTP container image, amd64 and arm64 | supported |
| stdio via uvx on Linux | supported |
| Windows | experimental |
| macOS | experimental |
| WLED 16.0.1 | tested |
| WLED 16.1.0 | tested |
| WLED 16.x other than 16.0.1 and 16.1.0 | unknown |
| WLED below 16.0.0, including 0.15.x | unsupported |

Unsupported or unrecognized firmware is served with a warning and never refused; `wled_get_state` reports the tier in `diagnostics.firmware_support`.
16.1.0 is `tested` on one RGB 1D controller (not yet in a wled-mcp release).

## Limitations

Automated tests use mocks and synthetic loopback devices. Hardware acceptance is partial:
core features ran on one RGB controller with WLED 16.0.1 and 16.1.0, and an offline controller was checked
once ([evidence](https://github.com/descipar/wled-mcp/blob/main/docs/validation/hardware-checks.md)). Backup and restore had one partial run on two ESP32-C3 controllers (16.1.0). Multi-device scenes, tool profiles
and CCT, RGBW or physical 2D controllers have no hardware run, and zones, signals and the layout preview ran on one
controller only; details are in [docs/VALIDATION.md](https://github.com/descipar/wled-mcp/blob/main/docs/VALIDATION.md#known-limitations).

- Snapshots can be deleted on request (`wled_delete_snapshots`, irreversible); retention keeps 20 per controller.
- On WLED 16, storing, restoring or importing a preset changes the live output, and saving a
  playlist may start it.
- One writer per controller: locks are per process.
- Hand edits of the inventory need `wled-mcp config validate` and a restart; the M8 tools apply their own changes by in-process reload.
- No device authentication: WLED has none for its light API ("Anyone with your IP and port
  can control the lights", [WLED docs](https://kno.wled.ge/advanced/ota-lock/)). The server
  sends no device credentials and does not support a controller behind HTTP authentication.
  On one controller (WLED 16.0.1) with the settings PIN, the OTA lock or both enabled, the
  probed reads (state, effects, palettes, preset list and preset read) and a minimal write set
  (master state, segment patch, preset store and delete) worked unchanged; other writes under
  a lock were not run
  ([#128](https://github.com/descipar/wled-mcp/issues/128),
  [evidence](https://github.com/descipar/wled-mcp/blob/main/docs/validation/hardware-checks.md)).

## Documentation

| Document | Contents |
| --- | --- |
| [Quickstarts](https://github.com/descipar/wled-mcp/blob/main/docs/QUICKSTARTS.md) | Release directory, stdio and HTTP setup, inventory format |
| [Deployment](https://github.com/descipar/wled-mcp/blob/main/docs/DEPLOYMENT.md) | Both transports in detail: staging, verification, update, rollback, removal |
| [Tool contract](https://github.com/descipar/wled-mcp/blob/main/docs/TOOL-CONTRACT.md) | Tools, parameters, results, errors and mutation semantics |
| [WLED feature coverage](https://github.com/descipar/wled-mcp/blob/main/docs/WLED-COVERAGE.md) | WLED features with support status, owning issue or decision, and coverage figures |
| [Development](https://github.com/descipar/wled-mcp/blob/main/docs/DEVELOPMENT.md) | Local checks, build and launch, including PowerShell |
| [Validation](https://github.com/descipar/wled-mcp/blob/main/docs/VALIDATION.md) | Automated checks, opt-in hardware checks, recorded evidence, known limitations |
| [Contract examples](https://github.com/descipar/wled-mcp/blob/main/examples/contracts/README.md) | Synthetic request, result and snapshot examples |

## Support

There is no support commitment. Before opening an issue, see the [troubleshooting guide](https://github.com/descipar/wled-mcp/blob/main/docs/TROUBLESHOOTING.md). Questions and problems go to
[GitHub issues](https://github.com/descipar/wled-mcp/issues), which are answered best
effort, without any commitment to respond or fix. There is no security support; see
[SECURITY.md](https://github.com/descipar/wled-mcp/blob/main/SECURITY.md).

The server collects no telemetry, so the project does not know whether it is used. If you
run it, a short note on how you use it and what is missing is welcome as a
[usage feedback issue](https://github.com/descipar/wled-mcp/issues/new?template=usage-feedback.yml).
Please leave out secrets, hostnames and addresses.

## Project and contributing

Roadmap and maintainer documents are in
[docs/PROJECT.md](https://github.com/descipar/wled-mcp/blob/main/docs/PROJECT.md). How to report problems and propose changes is in
[CONTRIBUTING.md](https://github.com/descipar/wled-mcp/blob/main/CONTRIBUTING.md).

### How this project is developed

The maintainer develops this project with coding agents that follow a documented workflow
([AGENTS.md](https://github.com/descipar/wled-mcp/blob/main/AGENTS.md), [docs/AGENT-WORKFLOW.md](https://github.com/descipar/wled-mcp/blob/main/docs/AGENT-WORKFLOW.md),
[docs/DECISIONS.md](https://github.com/descipar/wled-mcp/blob/main/docs/DECISIONS.md)). Human contributions do not need this workflow.

## License

Licensed under the [Apache License 2.0](https://github.com/descipar/wled-mcp/blob/main/LICENSE). Redistributions, including modified
versions, must retain the copyright and attribution notice in [NOTICE](https://github.com/descipar/wled-mcp/blob/main/NOTICE).
The project is provided as is, without security support; see [SECURITY.md](https://github.com/descipar/wled-mcp/blob/main/SECURITY.md).
