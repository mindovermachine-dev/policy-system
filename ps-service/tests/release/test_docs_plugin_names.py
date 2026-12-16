"""The guides carry no stale `ps-*` plugin/connector names and their links resolve.

Reads the real markdown files off disk; no fakes. The old connector names are built by
concatenation so the repo-wide grep for the old names stays empty. Deliberately structural: it does
not assert that any particular wording or section exists, so the guides stay free to be
rewritten. Renaming a heading is fine as long as the links to it are updated.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from ps_test_support.architecture_pages import all_pages

_OLD_GRAPH = "policy-system" + "-graph"
_OLD_MARKETPLACE = "policy-system" + "-marketplace"
_OLD_SKILLS_DIR = "ps-skills/" + "policy-system"
_OLD_INSTALL = "plugin install " + "policy-system"
_OLD_LISTING = "plugin:" + "policy-system"
_OLD_TOOLPREFIX = "plugin_" + "policy-system"
OLD_PATTERNS = (
    _OLD_GRAPH,
    _OLD_MARKETPLACE,
    _OLD_SKILLS_DIR,
    _OLD_INSTALL,
    _OLD_LISTING,
    _OLD_TOOLPREFIX,
)

_REPO = Path(__file__).resolve().parents[3]
_ARTIFACTS = _REPO / "docs" / "artifacts"
_INSTALL = _ARTIFACTS / "installation-guide.md"
_USE_PAGES = tuple(sorted((_REPO / "docs" / "content" / "use").rglob("*.md")))
_CLIENT_SETUP = _REPO / "docs" / "content" / "install" / "client" / "index.mdx"
_OPERATE_PAGES = tuple(sorted((_REPO / "docs" / "content" / "operate").rglob("*.md")))
_SKILLS_README = _REPO / "ps-skills" / "readme.md"
_GUIDES = (_INSTALL, _CLIENT_SETUP, *_USE_PAGES, *_OPERATE_PAGES)
_LINKED_FILES = (*_GUIDES, _SKILLS_README)


def _doc_id(path: Path) -> str:
    return path.relative_to(_REPO).as_posix()


_LINK = re.compile(r"\]\((?:\./([\w.-]+\.md))?#([^)\s]+)\)")

# Fragments that cannot be retargeted; empty means every link in these files resolves.
_KNOWN_BROKEN: frozenset[tuple[str, str]] = frozenset()


def _slug(heading: str) -> str:
    h = heading.strip().replace("`", "").lower()
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def _heading_slugs(path: Path) -> set[str]:
    seen: Counter[str] = Counter()
    slugs: set[str] = set()
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        match = None if in_fence else re.match(r"^#{1,6} (.+)$", line)
        if match:
            base = _slug(match.group(1))
            slugs.add(base if seen[base] == 0 else f"{base}-{seen[base]}")
            seen[base] += 1
    return slugs


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("guide", _GUIDES, ids=_doc_id)
def test_guide_has_no_old_connector_names(guide: Path) -> None:
    text = _text(guide)
    assert [p for p in OLD_PATTERNS if p in text] == []


@pytest.mark.parametrize("doc", _LINKED_FILES, ids=_doc_id)
def test_every_markdown_fragment_link_resolves(doc: Path) -> None:
    broken: list[str] = []
    for match in _LINK.finditer(_text(doc)):
        target = doc.parent / match.group(1) if match.group(1) else doc
        fragment = match.group(2)
        if (doc.name, fragment) in _KNOWN_BROKEN:
            continue
        if not target.exists() or fragment not in _heading_slugs(target):
            broken.append(match.group(0))
    assert broken == []


def test_architecture_doc_has_no_old_connector_names() -> None:
    text = all_pages()
    assert [p for p in OLD_PATTERNS if p in text] == []
    assert "`policy-system` plugin" not in text
