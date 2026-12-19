"""Tests for `ps_service.mcp_interface.tool_errors`, the one way an MCP tool reports a failure."""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from ps_service.api.error_codes import API_ERROR_CODES, INTERNAL_ERROR_CODE, ApiErrorCode
from ps_service.mcp_interface.errors import McpGraphUnavailableError
from ps_service.mcp_interface.tool_errors import (
    MCP_ERROR_CODES,
    UNEXPECTED_ERROR_MESSAGE,
    is_tool_error,
    tool_error,
    tool_error_from,
)

if TYPE_CHECKING:
    from types import ModuleType

_SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "ps_service"
_TOOL_ERROR_PATTERN = re.compile(r"^error\[[a-z][a-z_]*\]: .+$", re.DOTALL)
_SCANNED_PACKAGES = ("mcp_interface", "query_engine")


def _instance_of(entry: ApiErrorCode) -> Exception:
    """An instance of the entry's type, built without its constructor, whose arguments vary."""
    error = entry.error_type.__new__(entry.error_type)
    error.args = ("a domain message",)
    return error


def test_tool_error_puts_the_code_in_brackets_before_the_message() -> None:
    assert tool_error("graph_unavailable", "the graph is down") == (
        "error[graph_unavailable]: the graph is down"
    )


@pytest.mark.parametrize("entry", API_ERROR_CODES, ids=lambda e: e.code)
def test_a_typed_rest_error_carries_its_rest_code(entry: ApiErrorCode) -> None:
    assert tool_error_from(_instance_of(entry)).startswith(f"error[{entry.code}]: ")


def test_an_mcp_only_error_carries_its_own_code_and_message() -> None:
    message = tool_error_from(McpGraphUnavailableError("the policy graph database is down"))

    assert message == "error[graph_unavailable]: the policy graph database is down"


def test_an_error_with_no_code_reports_internal_error_and_never_its_text() -> None:
    message = tool_error_from(RuntimeError("connection to db.internal:6379 refused"))

    assert message == UNEXPECTED_ERROR_MESSAGE
    assert message.startswith(f"error[{INTERNAL_ERROR_CODE}]: ")
    assert "6379" not in message


def test_no_mcp_only_type_also_has_a_rest_code() -> None:
    from ps_service.api.error_codes import api_error_code_for

    overlapping = [
        entry.error_type.__name__
        for entry in MCP_ERROR_CODES
        if api_error_code_for(_instance_of_type(entry.error_type)) is not None
    ]

    assert overlapping == []


def _instance_of_type(error_type: type[Exception]) -> Exception:
    return error_type.__new__(error_type)


def test_every_mcp_code_is_lower_snake_case() -> None:
    assert [e.code for e in MCP_ERROR_CODES if not re.match(r"^[a-z][a-z_]*$", e.code)] == []


def _source_files() -> list[Path]:
    return sorted(
        path for package in _SCANNED_PACKAGES for path in (_SOURCE_ROOT / package).glob("*.py")
    )


def _literal_starts(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values:
        return _literal_starts(node.values[0])
    return None


def test_no_mcp_or_query_engine_source_builds_an_error_string_by_hand() -> None:
    offenders: list[str] = []
    for path in _source_files():
        if path.name == "tool_errors.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            text = _literal_starts(node)
            if text is not None and text.startswith(("error:", "error[")):
                offenders.append(f"{path.name}:{getattr(node, 'lineno', '?')}")

    assert offenders == []


def _module_of(path: Path) -> ModuleType:
    return importlib.import_module(f"ps_service.{path.parent.name}.{path.stem}")


def _types_named_by(module: ModuleType, node: ast.expr) -> list[type[BaseException]]:
    if isinstance(node, ast.Tuple):
        return [t for element in node.elts for t in _types_named_by(module, element)]
    if isinstance(node, ast.Starred):
        return _types_named_by(module, node.value)
    named: object = eval(ast.unparse(node), vars(module))  # noqa: S307 -- evaluates a name from the module's own source, in its own namespace
    if isinstance(named, tuple):
        return [t for t in named if isinstance(t, type)]  # pyright: ignore[reportUnknownVariableType]  # a tuple of exception classes
    assert isinstance(named, type)
    return [named]


def _calls_tool_error_from(handler: ast.ExceptHandler) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "tool_error_from"
        for node in ast.walk(handler)
    )


def test_every_error_a_tool_reports_through_tool_error_from_has_a_code() -> None:
    uncoded: set[str] = set()
    for path in _source_files():
        module = _module_of(path)
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ExceptHandler) and node.type and _calls_tool_error_from(node):
                for error_type in _types_named_by(module, node.type):
                    instance = error_type.__new__(error_type)
                    if tool_error_from(instance) == UNEXPECTED_ERROR_MESSAGE:  # pyright: ignore[reportArgumentType]  # caught types are Exception subclasses
                        uncoded.add(f"{path.name}: {error_type.__name__}")

    assert sorted(uncoded) == []


def test_tool_errors_match_the_documented_format() -> None:
    samples = [tool_error_from(_instance_of(entry)) for entry in API_ERROR_CODES]
    samples.append(UNEXPECTED_ERROR_MESSAGE)

    assert [s for s in samples if not _TOOL_ERROR_PATTERN.match(s)] == []


@pytest.mark.parametrize(
    "text", ["error[graph_unavailable]: the graph is down", UNEXPECTED_ERROR_MESSAGE]
)
def test_is_tool_error_recognises_the_documented_format(text: str) -> None:
    assert is_tool_error(text)


@pytest.mark.parametrize(
    "text",
    [
        "error: an old-style failure",
        "error[]: no code",
        "the word error[x]: in the middle of a result",
    ],
)
def test_is_tool_error_rejects_any_other_text(text: str) -> None:
    assert not is_tool_error(text)
