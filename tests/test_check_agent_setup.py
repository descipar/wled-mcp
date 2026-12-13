"""Issues #281 and #282: superseded citations and active-rules digest drift (synthetic trees)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_agent_setup

ROOT = Path(__file__).resolve().parents[1]

LOG = """# Log

## Superseded decisions

| ID | Replaced by | Applies to |
| --- | --- | --- |
| DEC-010 | DEC-029 | open and new work |

## Active shared decisions

### DEC-010 - Old rule

### DEC-029 - New rule
"""


class SupersededCitationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.write("docs/DECISIONS.md", LOG)

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def errors(self):
        return check_agent_setup.check_superseded(self.root)

    def test_active_citation_is_flagged_with_file_and_line(self):
        self.write("agents/coordinator.md", "intro\nFollow DEC-010 for every issue.\n")
        self.assertEqual(
            self.errors(),
            [
                "agents/coordinator.md:2: superseded decision DEC-010 cited as active "
                "(replaced by DEC-029)"
            ],
        )

    def test_citation_that_names_the_supersession_or_replacement_passes(self):
        self.write(
            "AGENTS.md",
            "DEC-029 supersedes DEC-010 for open work.\n"
            "DEC-010 was Superseded.\n"
            "Use DEC-029 instead of DEC-010.\n",
        )
        self.assertEqual(self.errors(), [])

    def test_replacement_id_must_be_named_exactly_on_the_line(self):
        # DEC-0290 and ISSUE-5-DEC-029 merely contain the replacing ID as text.
        self.write("AGENTS.md", "Follow DEC-010 and DEC-0290.\nUse DEC-010 with ISSUE-5-DEC-029.\n")
        self.assertEqual(len(self.errors()), 2)
        self.write("AGENTS.md", "Follow DEC-010 and DEC-029.\n")
        self.assertEqual(self.errors(), [])

    def test_registry_row_with_linked_ids_is_parsed(self):
        self.write(
            "docs/DECISIONS.md",
            LOG.replace("| DEC-010 | DEC-029 |", "| [DEC-010](#dec-010) | [`DEC-029`](#dec-029) |"),
        )
        self.write("AGENTS.md", "Follow DEC-010.\n")
        self.assertEqual(
            self.errors(),
            ["AGENTS.md:1: superseded decision DEC-010 cited as active (replaced by DEC-029)"],
        )

    def test_longer_ids_containing_the_text_are_not_flagged(self):
        self.write(
            "docs/AGENT-WORKFLOW.md",
            "See ISSUE-12-DEC-010 and DEC-0100 and (DEC-010x) as unrelated IDs.\n",
        )
        self.assertEqual(self.errors(), [])

    def test_history_files_are_not_scanned(self):
        self.write("docs/STAGE-2.md", "DEC-010 applied here.\n")
        self.write("docs/decisions/stage-1.md", "### DEC-010 old\nDEC-010 cited.\n")
        self.assertEqual(self.errors(), [])

    def test_registry_row_without_replacement_or_heading_is_flagged(self):
        self.write(
            "docs/DECISIONS.md",
            LOG.replace("| DEC-010 | DEC-029 |", "| DEC-010 | DEC-777 |"),
        )
        self.assertEqual(self.errors(), ["superseded registry: DEC-777 has no decision heading"])
        self.write("docs/DECISIONS.md", LOG.replace("| DEC-029 |", "| later |"))
        self.assertEqual(
            self.errors(), ["docs/DECISIONS.md: superseded DEC-010 has no replacing decision ID"]
        )
        self.write("docs/DECISIONS.md", LOG.replace("### DEC-010 - Old rule\n", ""))
        self.assertEqual(self.errors(), ["superseded registry: DEC-010 has no decision heading"])

    def test_missing_or_empty_registry_is_an_error(self):
        self.write("docs/DECISIONS.md", "# Log\n")
        self.assertEqual(
            self.errors(), ["docs/DECISIONS.md: missing section '## Superseded decisions'"]
        )
        self.write("docs/DECISIONS.md", "# Log\n\n## Superseded decisions\n\n## Other\n")
        self.assertEqual(
            self.errors(), ["docs/DECISIONS.md: '## Superseded decisions' lists no decisions"]
        )


DIGEST_LOG = """# Log

## Active shared decisions

| ID | Scope | Decision | Authority / record |
| --- | --- | --- | --- |
| DEC-001 | Workflow | Start the workflow. | [PR](https://example.invalid/1) |
| DEC-002 | Project | Keep it neutral. | Recorded |
| DEC-010 | Stage | Old stage rule. | Recorded |

## Superseded decisions

| ID | Replaced by | Applies to |
| --- | --- | --- |
| DEC-010 | DEC-002 | open work |

### DEC-002 - Neutral

### DEC-010 - Old
"""


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.log = DIGEST_LOG
        self.rows = {
            "DEC-001": ("Workflow", "Start the workflow."),
            "DEC-002": ("Project", "Keep it neutral."),
        }
        self.write_all()

    def digest_text(self, rows=None, extra=""):
        lines = ["# Digest", "", "| ID | Scope | Rule | Hash |", "| --- | --- | --- | --- |"]
        for decision, (scope, text) in (self.rows if rows is None else rows).items():
            digest_hash = check_agent_setup.rule_hash(text)
            lines.append(f"| {decision} | {scope} | one line | h:{digest_hash} |")
        return "\n".join(lines) + "\n" + extra

    def write_all(self, digest=None):
        for relative, text in (
            ("docs/DECISIONS.md", self.log),
            ("docs/DECISIONS-DIGEST.md", self.digest_text() if digest is None else digest),
        ):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def errors(self):
        return check_agent_setup.check_digest(self.root)

    def test_matching_digest_passes_and_ignores_the_superseded_row(self):
        self.assertEqual(self.errors(), [])

    def test_active_decision_without_a_row_is_flagged(self):
        self.write_all(self.digest_text({"DEC-001": self.rows["DEC-001"]}))
        self.assertEqual(
            self.errors(), ["docs/DECISIONS-DIGEST.md: active decision DEC-002 has no digest row"]
        )

    def test_row_for_an_unknown_decision_is_flagged(self):
        rows = {**self.rows, "DEC-099": ("Project", "Made up.")}
        self.write_all(self.digest_text(rows))
        self.assertEqual(
            self.errors(),
            ["docs/DECISIONS-DIGEST.md: DEC-099 is not an active shared decision of the log"],
        )

    def test_superseded_decision_as_an_active_row_is_flagged(self):
        rows = {**self.rows, "DEC-010": ("Stage", "Old stage rule.")}
        self.write_all(self.digest_text(rows))
        self.assertEqual(
            self.errors(),
            ["docs/DECISIONS-DIGEST.md: superseded decision DEC-010 listed as an active row"],
        )

    def test_scope_drift_is_flagged(self):
        rows = {**self.rows, "DEC-001": ("Stage 2 / workflow", self.rows["DEC-001"][1])}
        self.write_all(self.digest_text(rows))
        self.assertEqual(
            self.errors(),
            [
                "docs/DECISIONS-DIGEST.md: DEC-001 scope 'Stage 2 / workflow' differs from the "
                "log's 'Workflow'"
            ],
        )

    def test_edited_log_rule_makes_the_hash_stale(self):
        self.log = self.log.replace("Start the workflow.", "Start the workflow, then stop.")
        self.write_all(self.digest_text())
        (error,) = self.errors()
        self.assertIn("DEC-001 rule changed in the log", error)
        self.assertIn(f"h:{check_agent_setup.rule_hash('Start the workflow, then stop.')}", error)

    def test_malformed_and_duplicate_rows_are_flagged(self):
        extra = "| DEC-001 | Workflow | dup | h:00000000 |\n| DEC-002 | Project | bad | zzz |\n"
        self.write_all(self.digest_text({"DEC-001": self.rows["DEC-001"]}, extra))
        errors = self.errors()
        self.assertEqual(len(errors), 3)
        self.assertTrue(any("DEC-002 must be |" in error for error in errors))
        self.assertTrue(any("duplicate digest row DEC-001" in error for error in errors))

    def test_line_budget_and_missing_digest_are_flagged(self):
        self.write_all(self.digest_text(extra="filler\n" * 150))
        self.assertEqual(
            self.errors(),
            ["docs/DECISIONS-DIGEST.md: 156 lines exceed the budget of 150"],
        )
        (self.root / "docs/DECISIONS-DIGEST.md").unlink()
        (error,) = self.errors()
        self.assertTrue(error.startswith("docs/DECISIONS-DIGEST.md: "))

    def test_printed_stub_rows_carry_the_current_hashes(self):
        digest_hash = check_agent_setup.rule_hash
        self.assertEqual(
            check_agent_setup.digest_hashes(self.root),
            [
                f"| DEC-001 | Workflow | <rule> | h:{digest_hash('Start the workflow.')} |",
                f"| DEC-002 | Project | <rule> | h:{digest_hash('Keep it neutral.')} |",
            ],
        )


class RealTreeTests(unittest.TestCase):
    def test_repository_guidance_has_no_superseded_citation(self):
        self.assertEqual(check_agent_setup.check_superseded(ROOT), [])

    def test_repository_digest_matches_the_decision_log(self):
        self.assertEqual(check_agent_setup.check_digest(ROOT), [])
        rows, errors = check_agent_setup._active_rows(ROOT)
        self.assertEqual(errors, [])
        registry, _ = check_agent_setup._registry(ROOT)
        self.assertEqual(len(check_agent_setup.digest_hashes(ROOT)), len(set(rows) - set(registry)))

    def test_registry_lists_the_initial_full_supersessions(self):
        registry, errors = check_agent_setup._registry(ROOT)
        self.assertEqual(errors, [])
        self.assertEqual(registry["DEC-010"], "DEC-029")
        self.assertEqual(registry["ISSUE-7-OPEN-001"], "ISSUE-7-DEC-006")


class HandoffMarkerTests(unittest.TestCase):
    """#283: the handoff marker is spelled identically in every place a session reads it."""

    MARKER = "<!-- wled-handoff v1 issue=<N> -->"

    def test_marker_and_attribution_are_consistent_across_files(self):
        for rel in (
            "docs/agent-workflow/handoff.template.md",
            "docs/AGENT-WORKFLOW.md",
            "agents/coordinator.md",
            ".claude/agents/wled_coordinator.md",
        ):
            with self.subTest(file=rel):
                text = (ROOT / rel).read_text(encoding="utf-8")
                self.assertIn(self.MARKER, text)
        template = (ROOT / "docs/agent-workflow/handoff.template.md").read_text(encoding="utf-8")
        self.assertIn("Agent handoff (wled_coordinator); evidence, not approval", template)


if __name__ == "__main__":
    unittest.main()
