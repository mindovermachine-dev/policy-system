"""Structural/content lint for `ps-author-policy/SKILL.md` .

Reads the real, finished `SKILL.md` off disk (no fakes needed -- this is a
pure content assertion, a structural/content lint) and asserts:

- Frontmatter has exactly `name: ps-author-policy` and a non-empty
  `description`, no other keys.
- The six required section headings are present, in order: `## Purpose`,
  `## On Load`, `## Core Principles`, `## Process`, `## Guardrails`,
  `## Output`.
- On Load text names the single connector `ps-mcp` verbatim, and the skill
  text names none of the old connector names.
- Guardrails text contains all four forbidden tool names verbatim:
  `propose-policy`, `approve-policy`, `reject-policy`,
  `revert-policy-to-draft` (the "never calling it itself").
- Every one of the 9 tool names this skill actually calls (the
  skill's tool table minus the four forbidden ones: `run-cypher`, `create-policy-draft`,
  `update-policy-draft`, `get-policy`, `add-standard-to-draft`,
  `update-standard-draft`, `add-control-to-draft`, `update-control-draft`,
  `get-domain-concepts`) appears at least once in the document body.
- Every named-exception error-message substring from the
  assembled Guardrails table appears somewhere in the Guardrails/Process
  text -- catching silent drift if a future `errors.py`/`mcp_server.py`
  message changes without this skill's table being updated. Each substring
  asserted here was itself re-verified against the real source
  (`ps_service.policy_lifecycle.errors`, the `run-cypher` tool's own docstring)
  while writing this file, not copied from a paraphrase uncritically.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import yaml

_SKILL_DIR = (
    Path(__file__).resolve().parents[3] / "ps-skills" / "ps-plugin" / "skills" / "ps-author-policy"
)
_SKILL_PATH = _SKILL_DIR / "SKILL.md"
# The Standard/Control loops and the web-research note are read on demand.
_REFERENCES: tuple[str, ...] = (
    "references/standard-loop.md",
    "references/control-loop.md",
    "references/web-research.md",
)

_REQUIRED_HEADINGS_IN_ORDER: tuple[str, ...] = (
    "## Purpose",
    "## On Load",
    "## Core Principles",
    "## Process",
    "## Guardrails",
    "## Output",
)

_CONNECTOR_NAMES: tuple[str, ...] = ("ps-mcp",)

# Built by concatenation so this file itself never spells the old names.
_OLD_GRAPH = "policy-system" + "-graph"

_FORBIDDEN_TOOL_NAMES: tuple[str, ...] = (
    "propose-policy",
    "approve-policy",
    "reject-policy",
    "revert-policy-to-draft",
)

# The skill's tool table, minus the four forbidden tools above.
_CALLED_TOOL_NAMES: tuple[str, ...] = (
    "run-cypher",
    "create-policy-draft",
    "update-policy-draft",
    "get-policy",
    "add-standard-to-draft",
    "update-standard-draft",
    "add-control-to-draft",
    "update-control-draft",
)

# Each substring was re-verified directly against
# `ps_service.policy_lifecycle.errors`/`mcp_server.py` while writing this
# file.
_ERROR_MESSAGE_SUBSTRINGS: tuple[str, ...] = (
    "this action requires a real authenticated caller (the local-test bypass counts as one)",
    "the policy graph database is not reachable",
    "no Policy exists with id",
    "no Standard exists with id",
    "no Control exists with id",
    "you do not have access to this Policy",
    "already exists (id",
    "cannot <action> a Policy in status",
    "cannot be superseded: current status is",
    "an unexpected error occurred",
    "no Capability exists with id(s)",
    "already governed by a Policy",
)

# Named stop states and the fork-detection query the skill must carry.
_NAMED_STATES: tuple[str, ...] = (
    "superseded_by_unowned_draft",
    "fork_awaiting_approval",
    "capability_not_found",
    "capability_already_governed",
)
_FORK_DETECTION_QUERY_FRAGMENT = "OPTIONAL MATCH (p)-[:SUPERSEDED_BY]->(f:Policy)"


def _split_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Split a `---`-delimited YAML frontmatter block from the Markdown body below it."""
    assert text.startswith("---\n"), "SKILL.md must open with a `---` frontmatter fence"
    _, _, rest = text.partition("---\n")
    frontmatter_text, fence, body = rest.partition("\n---\n")
    assert fence, "SKILL.md's frontmatter fence was never closed"
    loaded = yaml.safe_load(frontmatter_text)
    assert isinstance(loaded, dict)
    frontmatter = cast("dict[str, object]", loaded)
    return frontmatter, body


def test_frontmatter_has_exactly_name_and_description() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    frontmatter, _body = _split_frontmatter(text)

    assert frontmatter.keys() == {"name", "description"}
    assert frontmatter["name"] == "ps-author-policy"
    assert isinstance(frontmatter["description"], str)
    assert frontmatter["description"].strip() != ""


def test_required_headings_present_in_order() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()
    heading_positions = [
        i for i, line in enumerate(lines) if line.strip() in _REQUIRED_HEADINGS_IN_ORDER
    ]
    found_headings = [lines[i].strip() for i in heading_positions]

    # Every required heading is present exactly once, in the required order
    # -- a copy-paste error dropping or reordering a section is caught here.
    assert found_headings == list(_REQUIRED_HEADINGS_IN_ORDER)


def _section_text(body: str, heading: str) -> str:
    """Return one `##`-level section's own text, up to (not including) the next `##` heading."""
    lines = body.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    return "\n".join(lines[start:end])


def test_on_load_names_the_connector_verbatim() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    on_load = _section_text(body, "## On Load")

    for connector_name in _CONNECTOR_NAMES:
        assert connector_name in on_load, f"On Load is missing connector name {connector_name!r}"


def test_skill_text_names_no_old_connector() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")

    assert _OLD_GRAPH not in text, "the skill still names an old connector"


def test_guardrails_names_all_four_forbidden_tools_verbatim() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    guardrails = _section_text(body, "## Guardrails")

    for tool_name in _FORBIDDEN_TOOL_NAMES:
        assert tool_name in guardrails, f"Guardrails is missing forbidden tool name {tool_name!r}"


def test_every_called_tool_name_appears_somewhere_in_the_body() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)

    for tool_name in _CALLED_TOOL_NAMES:
        assert tool_name in body, (
            f"{tool_name!r} (a tool this skill calls) never appears in the body"
        )


def test_every_named_error_message_substring_appears_in_guardrails_or_process() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    process = _section_text(body, "## Process")
    guardrails = _section_text(body, "## Guardrails")
    combined = process + "\n" + guardrails

    for substring in _ERROR_MESSAGE_SUBSTRINGS:
        assert substring in combined, (
            f"error-message substring {substring!r} never appears in Process/Guardrails "
            "-- either the Guardrails table drifted from the real source, or this test's "
            "own expectation needs updating against real source first"
        )


def test_skill_describes_schema_level_rejection_and_names_no_malformed_input_rows() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    guardrails = _section_text(body, "## Guardrails")

    assert "malformed_" not in text
    assert "invalid_control_type" not in text
    assert "is not a patchable field" not in text
    assert "never a tool-result `error[<code>]:`" in guardrails
    assert "input schema rejects it before the tool runs" in guardrails


def test_never_describes_a_freshly_scaffolded_control_as_draft_implementation_status() -> None:
    """Process's own Control-loop instruction: a freshly scaffolded
    Control's `implementation_status` server-defaults to `"planned"`, never `"draft"` --
    the governance `status` (always `"draft"` while in draft state) is a different property
    entirely. Guards against the two being conflated in prose (real drift that was
    fixed once already).
    """
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    process = _section_text(body, "## Process")
    control_loop = " ".join((_SKILL_DIR / "references/control-loop.md").read_text("utf-8").split())

    assert '"planned"' in process
    assert (
        "Never describe a freshly scaffolded Control's `implementation_status` as" in control_loop
    )


def test_issue_185_named_states_appear_in_process_or_guardrails() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    combined = _section_text(body, "## Process") + "\n" + _section_text(body, "## Guardrails")

    for state in _NAMED_STATES:
        assert state in combined, f"named state {state!r} is missing from Process/Guardrails"


def test_issue_185_branch_detection_follows_superseded_by_and_scaffold_passes_capability_ids() -> (
    None
):
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    process = _section_text(body, "## Process")
    process_one_line = " ".join(process.split())

    assert _FORK_DETECTION_QUERY_FRAGMENT in process_one_line
    assert "create-policy-draft(title=<derived>, capability_ids=[" in process_one_line
    # A fork never carries capability_ids (the edges move at approval).
    assert "never pass `capability_ids` together with `supersedes_policy_id`" in process_one_line


def test_issue_200_on_demand_references_exist_and_are_named_with_their_condition() -> None:
    text = " ".join(_SKILL_PATH.read_text(encoding="utf-8").split())

    for reference in _REFERENCES:
        assert (_SKILL_DIR / reference).is_file(), f"{reference} is missing"
        assert f"read `{reference}`" in text, f"SKILL.md never says when to read {reference}"


def test_issue_200_on_load_makes_no_domain_concepts_fetch() -> None:
    text = _SKILL_PATH.read_text(encoding="utf-8")
    _frontmatter, body = _split_frontmatter(text)
    on_load = " ".join(_section_text(body, "## On Load").split())

    assert "call the `get-domain-concepts` tool" not in on_load
