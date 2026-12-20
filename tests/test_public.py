import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PublicContract(unittest.TestCase):
    def test_links(self):
        for path in [*ROOT.glob("README*.md"), *ROOT.glob("docs/*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                if not link.startswith("https:"):
                    target = (path.parent / link.split("#")[0]).resolve()
                    self.assertTrue(
                        target.is_relative_to(ROOT) and target.is_file(), link
                    )

    def test_optional_skill(self):
        p = ROOT / "skills/hanarelay/SKILL.md"
        self.assertTrue(p.is_file())
        text = p.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: hanarelay\n"))
        self.assertLessEqual(len(text.split("description: ")[1].splitlines()[0]), 60)
        for token in (
            "## When to use",
            "## Pitfalls",
            "## Verification",
            "unknown",
            "status",
            "no automatic retry",
        ):
            self.assertIn(token, text)

    def test_static_diagram(self):
        diagram = ET.parse(ROOT / "docs/architecture.svg")
        for e in diagram.iter():
            self.assertNotIn(e.tag.split("}")[-1], ("image", "script", "foreignObject"))
            for k, value in e.attrib.items():
                if k.endswith("href"):
                    self.assertTrue(value.startswith("#"))
