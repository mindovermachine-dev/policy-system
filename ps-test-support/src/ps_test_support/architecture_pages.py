"""The PS Service architecture pages, as text for the tests that check their content.

Purpose: the architecture is one index page and one page per component. A test names the component
whose page holds the rule it checks, or asks for all pages when the rule holds for each of them.

Side effects: reads the pages from the repository when a function is called.
"""

from __future__ import annotations

from pathlib import Path

SERVICE_PAGES = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "content"
    / "development"
    / "architecture"
    / "ps-service"
)


def component_path(component: str) -> Path:
    """Locate the page of one component.

    Args:
        component: Component name as the index page shows it, for example `Graph Write Gateway`.

    Returns:
        The path of the page.
    """
    return SERVICE_PAGES / component.lower().replace(" ", "-") / "index.md"


def component_page(component: str) -> str:
    """Read the page of one component.

    Args:
        component: Component name as the index page shows it.

    Returns:
        The page text.
    """
    return component_path(component).read_text(encoding="utf-8")


def index_page() -> str:
    """Read the index page.

    Returns:
        The page text.
    """
    return (SERVICE_PAGES / "index.md").read_text(encoding="utf-8")


def all_pages() -> str:
    """Read the index page and every component page.

    Returns:
        The text of the pages, the index first and the components by folder name.
    """
    components = sorted(SERVICE_PAGES.glob("*/index.md"))
    return "\n".join([index_page(), *(page.read_text(encoding="utf-8") for page in components)])
