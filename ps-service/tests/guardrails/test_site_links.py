"""Hold links to and within the documentation site to the pages and headings that exist.

`scripts/check_doc_links.py` checks relative links to files. It skips absolute links, and the
anchors of links to a folder, which is how the site links its pages. This guard covers three kinds:

- an address of the published site, in any tracked text file, names a page of `docs/content`;
- a relative link between site pages names a page, not only a folder;
- a link from a site page to a document on GitHub names a file of this repository.

When the link has an anchor, the page or document must have that heading. Nothing is fetched. This
file is exempt, because its own patterns look like addresses.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from guardrails.migration_sources import REPO_ROOT

CONTENT = REPO_ROOT / "docs" / "content"
GIT_TIMEOUT_SECONDS = 30
_SITE_ADDRESS = re.compile(
    r"https://docs\.mindovermachine\.dev/policy-system/([\w/-]*)(?:#([\w-]+))?"
)
_GITHUB_DOCUMENT = re.compile(
    r"https://github\.com/mindovermachine-dev/policy-system/blob/main/([\w./-]+)(?:#([\w-]+))?"
)
_RELATIVE_LINK = re.compile(r"\]\((\.{1,2}/[\w./-]*|)(?:#([\w-]+))?\)")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$")


def _anchors(document: Path) -> set[str]:
    """Return the anchor of every heading outside fenced code, numbered when it repeats."""
    anchors: set[str] = set()
    seen: dict[str, int] = {}
    fenced = False
    for line in document.read_text("utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        heading = None if fenced else _HEADING.match(line)
        if heading is None:
            continue
        text = re.sub(r"[`*]", "", heading.group(1).strip().lower())
        slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchors.add(f"{slug}-{count}" if count else slug)
    return anchors


def _page(folder: Path) -> Path | None:
    """Return the site page that a folder of `docs/content` serves, or None."""
    return next((p for p in (folder / "index.md", folder / "index.mdx") if p.is_file()), None)


def _problem(document: Path | None, anchor: str | None) -> str | None:
    """Return why a link to `document` and `anchor` is broken, or None when it is not."""
    if document is None or not document.is_file():
        return "no such page"
    if anchor and document.suffix in {".md", ".mdx"} and anchor not in _anchors(document):
        return "no such heading"
    return None


def _tracked_files() -> list[Path]:
    git = shutil.which("git")
    assert git is not None, "git executable not found on PATH"
    listed = subprocess.run(  # noqa: S603 - absolute git path from shutil.which, list argv, no shell
        [git, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
    )
    files = {REPO_ROOT / name for name in listed.stdout.split("\0") if name}
    return sorted(path for path in files if path.is_file() and path != Path(__file__).resolve())


def test_every_address_of_the_published_site_names_a_page_and_heading() -> None:
    broken: list[str] = []
    found = 0
    for path in _tracked_files():
        for match in _SITE_ADDRESS.finditer(path.read_text("utf-8", errors="ignore")):
            found += 1
            problem = _problem(_page(CONTENT / match.group(1)), match.group(2))
            if problem:
                broken.append(f"{path.relative_to(REPO_ROOT)}: {match.group(0)}: {problem}")

    assert found, "no address of the site found, so this check proves nothing"
    assert broken == []


def test_every_link_of_a_site_page_names_a_page_or_document_and_heading() -> None:
    broken: list[str] = []
    for page in sorted([*CONTENT.rglob("*.md"), *CONTENT.rglob("*.mdx")]):
        text = page.read_text("utf-8")
        targets = [
            (match, _page((page.parent / match.group(1)).resolve()) if match.group(1) else page)
            for match in _RELATIVE_LINK.finditer(text)
        ]
        targets += [
            (match, REPO_ROOT / match.group(1)) for match in _GITHUB_DOCUMENT.finditer(text)
        ]
        for match, document in targets:
            problem = _problem(document, match.group(2))
            if problem:
                broken.append(f"{page.relative_to(REPO_ROOT)}: {match.group(0)}: {problem}")

    assert broken == []
