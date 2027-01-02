"""Every relative link in the published pages points to a file, and to a heading, that exists."""

from __future__ import annotations

import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PAGES = [ROOT / "README.md", ROOT / "SECURITY.md", *sorted((ROOT / "docs").glob("*.md"))]
LINK = re.compile(r"\]\((?!https?://)(?P<file>[^)#\s]*)(?:#(?P<anchor>[^)\s]+))?\)")


def _anchors(page: Path) -> set[str]:
    """GitHub's heading anchors: lower case, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"^```.*?^```", "", page.read_text(), flags=re.MULTILINE | re.DOTALL)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in re.findall(r"^#{1,6} (.+?)\s*$", text, re.MULTILINE)}


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_relative_links_resolve(page: Path) -> None:
    for match in LINK.finditer(page.read_text()):
        target = (page.parent / match["file"]).resolve() if match["file"] else page
        assert target.is_file(), match[0]
        if match["anchor"]:
            assert match["anchor"] in _anchors(target), match[0]


def test_the_readme_links_every_docs_page() -> None:
    readme = PAGES[0].read_text()
    assert all(f"(docs/{page.name})" in readme for page in PAGES[2:])
