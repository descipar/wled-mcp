# WLED 16.1.0 review and flashing coverage

Requirements of [#334](https://github.com/descipar/wled-mcp/issues/334). **Implemented, not yet in a wled-mcp release** (16.1.0 `tested`): the support
tiers are in [compatibility.md](compatibility.md) and the catalog in [effect-search.md](effect-search.md). Source:
proposals `2026-12-27-P1` and `2026-12-27-P5` of the [research report](../research/2026-12-27.md), selected by the
maintainer in the project session, 2026-12-27. Items marked *proposed default* are technical choices that were not
individually confirmed. Acceptance criteria are in the issue.

Pins: WLED v16.0.1 `29b389df1c1aaec6ff53aea742d17063b985906c` (tested baseline) and v16.1.0
`3104d5cc867b157d5836928af32085ca66786e32`.

## Compatibility review

| ID | Requirement |
| --- | --- |
| FWREV-01 | A source review of 16.1.0 is recorded in a new section of [SOURCES.md](../SOURCES.md). It covers every firmware fact the server relies on: the Issue-5, Issue-7, Issue-9, Issue-16, Issue-18, Issue-31, Issue-66, Issue-148 and Issue-239 evidence sections, the segment capability and 2D fields (#19), the live colour snapshot (#150), palette names and colours (including custom palette IDs), runtime diagnostics, discovery, and request acceptance on the JSON API write path. Each fact is marked unchanged, changed (with its consequence) or not determinable from source. Facts pinned only to v0.15.1 are compared with the 16.1.0 source directly. |
| FWREV-02 | Every changed fact that the server relies on has a mock test that models the 16.1.0 behavior. Existing tests of the earlier behavior keep passing. |
| FWREV-03 | If the review leaves no unresolved incompatibility and the hardware acceptance of ISSUE-334-DEC-002 passes: `TESTED` in `compat.py` contains 16.0.1 and 16.1.0, and the support matrix in [compatibility.md](compatibility.md) and the README support table say the same. Without the acceptance 16.1.0 would be `expected`. Other 16.1.x releases and suffixed builds stay `unknown`. |
| FWREV-04 | If the review finds an incompatibility that is not resolved here, 16.1.0 stays `unknown`, the finding is recorded and a Backlog issue is filed. *Proposed default:* a small fix that changes no tool contract and adds no per-version branch may be part of #334; anything else is a follow-up or goes back for a decision. |
| FWREV-05 | Before `16.1.0` is added to `firmware.reviewed` of the effect catalog, every curated entry is re-checked against the 16.1.0 source. `data_version` is bumped and the change list updated. *Proposed default:* a property that differs between the reviewed releases gets the worse value or is omitted. |

## Flashing coverage

Extends S3-EFFECT-01 and S3-EFFECT-02 ([STAGE-3.md](../STAGE-3.md)); matching rules and property definitions stay those
of [effect-search.md](effect-search.md).

| ID | Requirement |
| --- | --- |
| FLASH-01 | Curated entries with a `flashing` value exist for at least Strobe Rainbow (24), Strobe Mega (25), Blink Rainbow (26) and Lightning (57), from a source review of the effect functions (`verified`, `source_review`, evidence naming function and commit). |
| FLASH-02 | *Proposed default:* these further candidates are screened and either curated or recorded with the reason why not: Sparkle Dark (21), Sparkle+ (22), Chase Flash (31), Chase Flash Rnd (32) and the three effects new in 16.1.0 (220 to 222; Morse Code alternates on and off although its name does not say so). |
| FLASH-03 | No name-based heuristic and no bulk import. An effect without an entry or without the property stays unknown. |
| FLASH-04 | The tool note and contract keep the statement that `flashing` is no photosensitivity guarantee, and the documentation says that coverage is partial, so an unlisted effect is not known to be free of flashing. |

## Exclusions

The `tested` tier covers what the [acceptance record](../validation/hardening.md#issue-334-hardware-acceptance-of-wled-1610-2026-12-28)
lists for one RGB 1D controller, not its "not covered" items. The live observation under ISSUE-334-DEC-001 came before
it. No firmware update or flash. No new tool, parameter or per-version behavior. No name-based
flashing heuristic. Effect hints for ignored settings (`2026-12-27-P4`) are deferred and have no requirement. Write-side
warnings are [write-warnings.md](write-warnings.md).
