# Decision digest: active shared rules

Read this file first at startup, resume and before a question. It is a short pointer to the
active shared decisions of [DECISIONS.md](DECISIONS.md), not a second source: if a row and the log
disagree, the log wins and the row is stale. Rule text is a one-line paraphrase; scope and
conditions are in the log entry.

Open [DECISIONS.md](DECISIONS.md) only for a cited ID, an unclear or conflicting rule, or history. The
issue-specific decision files under [decisions/](decisions/README.md) stay mandatory for the selected
issue, its milestone and its dependencies; they are not summarized here.

Superseded decisions (registry `## Superseded decisions` in the log; currently DEC-010, DEC-017
and ISSUE-7-OPEN-001) are not listed as active rows. A new, changed or superseded shared decision
updates its row in the same pull request. `scripts/check_agent_setup.py` (CI) fails when a row is
missing or extra, a scope differs from the log, or the hash no longer matches the log's Decision
cell; after re-confirming the rule text, take the new hash from
`python scripts/check_agent_setup.py --print-digest-hashes`. Rule wording itself is not verified,
and the file stays within 150 lines.

## Rules that bind current work

| ID | Scope | Rule | Hash |
| --- | --- | --- | --- |
| DEC-001 | Workflow | A short issue request starts the defined workflow; roles, paths, tests and review steps are not repeated by the owner. | h:85de63d5 |
| DEC-002 | Workflow | Stage is derived from labels, tracker and roadmap, not asked for; open and new work uses milestones (DEC-029). | h:9c31fec5 |
| DEC-003 | Project / transport scope | Support both Streamable HTTP and stdio via uvx, sharing one tool/domain contract. | h:a9852931 |
| DEC-004 | Stage 3 | Zones, signals, previews, explanations and effect search are stage 3 and do not block stage-2 publication. | h:b063028f |
| DEC-005 | Project documentation / issues | Neutral roles and synthetic examples; no personal names, private hostnames or installation context unless explicitly requested. | h:8006e256 |
| DEC-006 | Workflow | A completion agent reconciles issue checklists after a verified merge; a merge alone does not prove completion. | h:523746b6 |
| DEC-007 | Workflow / role maintenance | Shared role definitions serve Claude Code and Codex; edit only `agents/*.md`, generate adapters with sync. | h:fb1a757d |
| DEC-008 | Workflow / Claude Code only | Claude Code: the coordinator launches `wled_reviewer` with Opus on every delegation; Codex unaffected. | h:99c11c7f |
| DEC-009 | Project / public readiness | Repository stays public-ready (neutral content, user README, synthetic deployment examples); implies no visibility change or publication. | h:62ee561f |
| DEC-011 | Project / outbound license | Apache-2.0 with a NOTICE file naming the author; redistributions keep the attribution. | h:009f92b6 |
| DEC-012 | Project / identity | Name `wled-mcp`, always marked unofficial and unaffiliated, no WLED logo; reserves and publishes nothing. | h:7bff4ff0 |
| DEC-013 | Project / contact and security | Public contact is GitHub issues only, no e-mail; no security support, stated in `SECURITY.md`. | h:1adceebd |
| DEC-014 | Project / repository history | Keep the existing Git history and author identities; no rewrite, no fresh repository. | h:ee5ba488 |
| DEC-015 | Project / issue and PR review | Before the visibility change: repeatable read-only issue/PR scan plus one agent read-through, owner approves findings. | h:e666385d |
| DEC-016 | Project / public repository content | Agent tooling and decision records ship in the public repository. | h:b4917d62 |
| DEC-018 | Project / private denylist and branch rules | Private denylist is a local untracked file plus a CI secret; concrete terms never appear in committed files. | h:0452db7d |
| DEC-019 | Project / visibility timing | Visibility is decoupled from release; public once the #90 checklist is complete and the owner instructs it. | h:15704ad9 |
| DEC-020 | Project / support and version policy | Pre-1.0 `0.x`; WLED support from 16.0.0 in tiers; Linux supported, Windows/macOS experimental for users; best-effort responses. | h:5371568b |
| DEC-023 | Stage 2 / release staging | First public release is a GitHub release installable from Git; PyPI and other publication are decided by the owner afterwards. | h:c59d57b4 |
| DEC-024 | Project / main branch rules | Two rulesets on `main` (CI required; PR with one approval, owner bypass for PRs only); external PRs need owner approval to run. | h:440b80a6 |
| DEC-026 | Project / deployment | Stage a release directory on the machine that will run it, from a clean checkout of the tag or commit; never stage elsewhere and copy. | h:2fe50a6b |
| DEC-027 | Project / stages | Re-staged open work by value per effort (stage 2 close-out, stage 3 order); stage order replaced by the milestone order of DEC-029; items 5 to 8 remain open coordinator defaults. | h:63a06141 |
| DEC-028 | Project / workflow | Pragmatic delivery: good enough; bound scope, evidence (one or two runs) and review depth up front; nits go to the next PR; safety gates stay. | h:ee976424 |
| DEC-030 | Project / roadmap | A milestone closes only after a minor release plus README update unless the owner waives it; each publication step needs an explicit owner instruction. | h:de95949c |
| DEC-033 | Project / development platform | Windows is a supported development platform: Windows-only failures are defects to fix or skip with a stated reason; user tier unchanged. | h:c5cf0dba |
| DEC-035 | Project / discovery and enrollment (M8) | Discovery and enrollment: explicit calls only, bounded RFC 1918 unicast probe under hard server caps, inventory/range writes are `manage` tools, never a device write. | h:d6e37fdc |
| DEC-037 | Project / operations | A reinstall of the MCPHub itself is never authorized or part of a test, rollback or release step. | h:bd4f06c7 |
| DEC-039 | Workflow / branches | `main` is the integration line (short-lived feature branches, one PR at a time); releases are tags on a reviewed `main` commit. | h:ae832d61 |
| DEC-044 | Project / decision-record language | Owner answers are recorded only as English paraphrase, never quoted verbatim, in files, issue and PR text and comments. | h:916c0fb7 |
| DEC-045 | Project / device configuration | Configuration writes only to restore a backed-up configuration, never network, AP, Wi-Fi, Ethernet or security; hardware settings need a matching chip type and a request. | h:a3ad40df |

## Bounded approvals (scope and expiry shown)

| ID | Scope | Rule | Hash |
| --- | --- | --- | --- |
| DEC-021 | Stage 2 / workflow | Stage-2 plan: at most two implementation tracks, one coordinator per issue in an isolated worktree, sync by merging `main`; closed with stage 2, DEC-041 is the general rule. | h:b22830b3 |
| DEC-022 | Stage 2 / workflow | Proportionate review (nits do not start a round, sync keeps PASS after a diff check, light review for docs) applies generally via DEC-028; the standing merge approval (item 4) covered stage-2 PRs only. | h:e3cbb625 |
| DEC-029 | Project / roadmap | Milestones replace stages; item 4 standing merge approval covered M1 and M2 only (closed): other merges need per-PR owner approval; device-writing issues always do. | h:13aa5125 |
| DEC-041 | Workflow / parallelism | A request for a milestone or several issues authorizes the coordinator to plan and start at most two parallel tracks without asking; merge, hardware and owner gates unchanged. | h:73f8a155 |
| DEC-043 | Workflow / Backlog run of 2026-12-27 | Standing merge approval for the PRs of this Backlog run (device-writing code included) with a current-head PASS and green CI; hardware, deployment, publication and settings gates unchanged; expires with the run. | h:e2c6cf3e |

## Closed-scope records (milestone waivers and releases; no action)

| ID | Scope | Rule | Hash |
| --- | --- | --- | --- |
| DEC-031 | Project / roadmap | M2 release scope (tag, GitHub release, PyPI, registry; each step on explicit instruction); M2 only, release done. | h:affbea1e |
| DEC-032 | Project / roadmap | M3 closes without its own release (DEC-030 item 1 waived); M3 only. | h:edadf0b3 |
| DEC-034 | Project / roadmap | M4 closes without its own release (DEC-030 item 1 waived); M4 only. | h:f7d6332d |
| DEC-036 | Project / roadmap | M5 closes without its own release (DEC-030 item 1 waived); M5 only. | h:f1c4d758 |
| DEC-038 | Project / roadmap | M7 closes without its own release (DEC-030 item 1 waived); M7 only, shipped in 0.4.1. | h:e93bb5ac |
| DEC-040 | Project / roadmap | Release 0.4.1 counts as the DEC-030 release for M8; not a general rule for patch numbers. | h:f1d79ab1 |
| DEC-042 | Project / roadmap | M10 closes without its own release (DEC-030 item 1 waived); M10 only. | h:dd321f3f |
