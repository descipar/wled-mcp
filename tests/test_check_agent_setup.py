"""Issue #281: guidance must not cite a superseded decision as active (synthetic trees)."""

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


class RealTreeTests(unittest.TestCase):
    def test_repository_guidance_has_no_superseded_citation(self):
        self.assertEqual(check_agent_setup.check_superseded(ROOT), [])

    def test_registry_lists_the_initial_full_supersessions(self):
        registry, errors = check_agent_setup._registry(ROOT)
        self.assertEqual(errors, [])
        self.assertEqual(registry["DEC-010"], "DEC-029")
        self.assertEqual(registry["ISSUE-7-OPEN-001"], "ISSUE-7-DEC-006")


if __name__ == "__main__":
    unittest.main()
