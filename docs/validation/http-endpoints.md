# HTTP endpoint validation

## #300: spike for per-endpoint tool sets (design C of #237)

**Verdict: GO.** The design of [per-endpoint-tool-sets.md](../contract/per-endpoint-tool-sets.md) is
feasible with public SDK API. It needs the corrections listed below; none changes the accepted
decision. Nothing is implemented or shipped by this record. Q4 (hub) is answered from public source
only; the deployed hub build is unverified.

### Method

- Throwaway prototype in the git-ignored `.agent-runs/300-spike/` (not product code, not in CI):
  `prototype.py` (SHA-256 `ecbce379e035a01d441480db885898d459213d2f52fa94e23a47ef2128095f4b`) and
  `spike_run.py` (`efd1ff09b4103b00147e698b803469656740844fe3d8b3532bd72d5ba0953362`).
- Product code: commit `26a7163c1ba03ee696763b47e310770a7b2979d3`, clean tree. Python 3.13.2,
  `mcp` 2.3.0, `starlette` 1.10.0, `uvicorn` 0.54.0, Windows development machine.
- Command: `uv run python .agent-runs/300-spike/spike_run.py <empty scratch directory>`.
- Listeners on `127.0.0.1:0`, mock device transport with `.invalid` hosts, synthetic tokens, no
  discovery call. The repository's test guards do not apply there, so the script installs its own:
  it refuses non-loopback `getaddrinfo` and connect, was self-checked once with a documentation
  address, and saw no other attempt.
- Endpoints: default `/mcp` (`full`, all groups), `/mcp/voice` (`control`, `presets`) and
  `/mcp/viewer` (`read-only`, `diagnostics`); `core` is always on.
- Result: 59 checks, 0 failed. A first run had 2 failures from a wrong tool count in the script
  (44 instead of 42); the expectation was corrected and the whole run repeated.

### Evidence

| Case | Result | What was shown |
| --- | --- | --- |
| S300-01 | pass | Three endpoints in one app over one `Resources` and one monitor: `initialize`, `tools/list` (42, 13 and 8 tools) and a mock call each, in flight at the same time. A write on `/mcp/voice` waited for the device lock held by a write on `/mcp`. |
| S300-02 | pass | Each session manager is entered and exited once, in reverse order. A failing second startup unwinds the first, never starts the third, opens no listener and ends with uvicorn's `SystemExit(3)` (the CLI maps `SystemExit` to exit 1; code reading). The existing startup log filter hid the exception text. Shutdown drained an in-flight write on a named endpoint before any manager stopped. A manager's `run()` works once per instance. |
| S300-03 | pass | Per endpoint: `tools/list`, instructions (`initialize` and `server/discover`), resources and templates match the effective policy, and the instructions name no hidden tool. 126 hidden-tool calls (both protocol eras) returned the unknown-tool answer byte for byte with no device request. Unknown resource URIs answer identically. All three catalog resources are `core` and `read`, so every endpoint serves them; a separately built server without one catalog tool treated that resource as unknown. |
| S300-04 | three leaks with `create_server` alone, each with a bounded fix | Table below. |
| S300-05 | measured once | After a discarded warm-up, all groups, `full`: servers and apps 0.2 ms for 1 and 0.6 ms for 9 (operations built once, 1.4 ms). First `tools/list` over loopback: 21 ms for one server, 19 to 21 ms each for nine (178 ms in total); second call 3.5 to 4.1 ms. |
| S300-06 | pass | 85 wrong-path or wrong-credential cases for each of 7 methods give one answer, byte-identical to today's missing-credential 401: another endpoint's credential, the default credential on a named or unknown path, a named credential on `/mcp`, and valid, wrong, missing, malformed or doubled credentials on unknown paths (`/mcp/`, trailing slash, other case, `..`). 595 rejections, no SDK call, no body read. Over a socket: identical apart from `Date`, encoded unknown names included, no redirect, and answered although the announced body was never sent. |
| S300-07 | pass | Outside `/mcp` (including `/mcpx` and `//mcp`): 401 for a missing or wrong credential, 404 for any valid one; Host and Origin still come first. Without named endpoints 2688 requests got today's answer, by an explicit branch to the unchanged guard. The branch is required: the prefix rule alone would turn today's 404 on `/mcp/<x>` into 401. |
| S300-08 | pass | Equal digests (default and named, or two named) are a build error without the value; so is a profile or group above the process policy. Every well-formed credential is compared with all three digests (call count; no timing measurement). |

404 outside the prefix reveals no endpoint names: such a path cannot match an endpoint, and the
answer is the same for every valid credential. The proposed reading of the guard order therefore
holds and needs no owner decision.

### Shared and process-wide state (S300-04)

| State | Verdict | Needed in the implementation |
| --- | --- | --- |
| `Resources.access`: write engines (G3), composite preflights, inventory writer | No widening, no leak: for every class an endpoint registers, process and endpoint policy give the same decision and refusal text (40 combinations of profile and device cap) | Nothing |
| Status `access` block | **Leak (shown):** a `read-only` endpoint reported profile `full`, all groups and `effective_class` `manage` | Status operation per endpoint with its policy (shown with the existing seams) |
| `ServiceMonitor` call counters | **Leak (shown):** another caller's control call was counted | Counter view per endpoint that delegates `is_configured`, `last_control`, device states and uptime to the shared monitor (shown). A plain new `ServiceMonitor` misses controllers added later (shown) |
| Last-control evidence in `wled_explain_lighting` | **Leak (shown):** a `read-only` endpoint read `wled_set_state` | Class-level label per reading endpoint. It must also cover `wled_signal_restore`, an operation name that is no registered tool |
| Device observations | Shared, device facts | Nothing |
| Device locks, catalog cache, snapshot, group, scene and zone stores | Shared by design (same devices and stores) | Nothing |
| Inventory reload and session enrollment (#307) | Shared by design: a controller added at one endpoint is at once visible to all (shown) and has no device cap | Say so in the docs |
| Signal records and slots (inspection) | Shared: an endpoint with `signals` can list and cancel any signal, and the limits are common | Say so in the docs |
| Discovery guard (inspection) | Shared on purpose (network caps): `DISCOVERY_BUSY` shows that some caller ran a scan recently | Say so in the docs |
| `CURRENT_TOOL_CLASS` (inspection) | Set and reset per call; the signal task sets its own | Nothing |
| Schema caches | Per server | Nothing |
| Listener concurrency limit (inspection) | One listener, so availability is shared | Say so in the docs |

### Design corrections (applied to the note)

1. `create_server` with the shared monitor is not enough: each endpoint needs its own status
   operation and counter view.
2. Paths are matched on the percent-decoded path, as `/mcp` is today: `/mcp/%76oice` with the
   `voice` credential reaches `voice`. Guard and router use the same value, so this opens nothing.
3. The uniform 401 for "any credential on an unknown path" applies under `/mcp/` only.
4. The class-level evidence label also covers the signal restore operation.
5. Alternative B (hub-side selection) was described too narrowly, see Q4.

Public SDK API used: `Server.streamable_http_app(streamable_http_path=...)`,
`Server.session_manager` and `StreamableHTTPSessionManager.run()`, entered in one composed
Starlette lifespan. No private SDK dependency. (The script also wraps the `Server.lifespan`
attribute, only to count and to inject the failure.)

### Q4: hub-side selection (public source only)

Read on 2026-12-27: <https://github.com/samanhappy/mcphub>, tag `v1.2.1` (the version recorded in
[DEPLOYMENT.md](../DEPLOYMENT.md#mcphub-notes)), commit
`6589992a9b44ce7d684ee8987e975d5c168f3ffb`. Source reading only; nothing was run, and newer tags
exist that were not read.

Upstream source `v1.2.1` shows:

- **Per group:** each server in a group can select tools, prompts and resources
  (`src/types/index.ts`, `IGroupServerConfig`); the group has its own route `/mcp/<group>`. The
  selection filters `tools/list` and is applied again when a call is resolved, which answers
  "Tool not available" (`src/services/mcpService.ts`, `filterToolsByGroup`, `resolveToolInGroup`).
- **Per key:** system bearer keys can be limited to groups or servers; a group-limited key is
  refused on the route without a group and on server routes (`src/services/sseService.ts`,
  `isBearerKeyAllowedForRequest`; the check does not apply to user-level keys). A key with access
  `all` may use every route, so a group selection alone is no per-client boundary.
- **Tool policies:** allow and deny rules by user, key, group, server and tool, checked for lists
  and calls (`src/utils/toolPolicy.ts`, `src/services/toolPolicyService.ts`).
- **Instructions:** a route that resolves to a single server forwards that server's instructions
  unfiltered, so they can name hidden tools; the route without a group and multi-server groups do
  not (`getMcpServerDescriptor`).
- **Resources:** filtered by the group's resource selection (default `all`), not by the tool
  selection or tool policies. `resources/read` forwards URIs the server lists in `resources/list`
  (and `ui://`), so this service's two templated catalog URIs would appear as templates but not be
  readable through that path.
- **Direct access** to the service with its own token bypasses all of this.

**Unverified:** the version and build deployed now, local changes, settings, key scoping and actual
behavior. The read-only check of a deployed hub that the issue asks for was not done, so that part
of the issue stays open.

**Revalidation point for ISSUE-237-DEC-001:** its condition "the hub offers equivalent
enforcement" needs a look, because upstream does enforce a selection for clients that only go
through a correctly scoped hub. This record's view: not equivalent, since the service itself stays
unrestricted and the deployed build is unverified. The spike does not change the decision.

### Proposed follow-up issues (not created)

Both proposed for milestone Backlog until a deployment needs them. The new configuration key should
not become usable before both are done, because the first alone would ship the three leaks.

1. Configuration (`[[http.endpoints]]`, ceiling and unique-credential startup errors), guard with
   the explicit no-endpoint branch, per-endpoint servers, composed lifespan, and the cross-path
   credential tests. Full-depth review.
2. Status, counters and evidence labels per endpoint; endpoint names in logs, startup event,
   `config validate` and `doctor`; documentation including the shared state above.

### Limits

- No product code, test or CI job exists for this behavior; the implementation needs its own tests.
- The prototype overrides the guard's private check method and copies its Host and Origin steps.
- No configuration parsing, `access.endpoint` field, log or doctor output, or evidence labels were
  built. Result texts that name other tools (as with tool groups today) were not audited.
- Timings are single values from one machine, not thresholds. No load, memory or timing-attack
  measurement. Loopback and mocks only; no hub, device or deployed service was contacted.
