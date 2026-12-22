"""Source guard: no log call writes raw exception text into a log field.

Inside an ``except ... as exc`` block, or a function taking an exception parameter, a call to
`emit_log_entry` must not put ``str(exc)``, ``repr(exc)``, ``exc`` itself, an f-string
interpolating ``exc``, or ``traceback.format_*`` output into ``extra``. Pass the exception
through `ps_service.logging.redaction.failure_detail` instead, or log only
``type(exc).__name__``. The same applies to the positional arguments of a stdlib
``logger.<level>(...)`` call. A new call that writes raw exception text fails this scan, which
names the file and line.
"""

from __future__ import annotations

import ast
from pathlib import Path

import ps_service

_SERVICE_ROOT = Path(ps_service.__file__).parent
_STDLIB_LEVELS = frozenset({"debug", "info", "warning", "error", "exception", "critical", "log"})
_RAW_TEXT_FUNCS = frozenset({"str", "repr", "format"})


def _is_log_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "emit_log_entry"
    return isinstance(func, ast.Attribute) and func.attr in _STDLIB_LEVELS | {"emit_log_entry"}


def _logged_values(node: ast.Call) -> list[ast.expr]:
    """The expressions a log call writes: `extra` for `emit_log_entry`, every arg otherwise."""
    if isinstance(node.func, ast.Name) or (
        isinstance(node.func, ast.Attribute) and node.func.attr == "emit_log_entry"
    ):
        return [keyword.value for keyword in node.keywords if keyword.arg == "extra"]
    return [*node.args, *(keyword.value for keyword in node.keywords if keyword.arg != "exc_info")]


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _is_raw_text_node(node: ast.AST, name: str) -> bool:
    """Whether one AST node is the exception, its text, or a formatted traceback."""
    if isinstance(node, ast.Call):
        func = node.func
        formats_a_traceback = (
            isinstance(func, ast.Attribute)
            and func.attr.startswith("format_")
            and _is_name(func.value, "traceback")
        )
        reads_the_text = (
            isinstance(func, ast.Name)
            and func.id in _RAW_TEXT_FUNCS
            and any(_is_name(arg, name) for arg in node.args)
        )
        return formats_a_traceback or reads_the_text
    if isinstance(node, ast.FormattedValue):
        return _is_name(node.value, name)
    if isinstance(node, ast.Dict):
        return any(_is_name(item, name) for item in node.values)
    if isinstance(node, ast.List | ast.Tuple):
        return any(_is_name(item, name) for item in node.elts)
    return False


def _writes_raw_text(value: ast.expr, name: str) -> bool:
    """Whether `value` contains the bound exception's text or a formatted traceback."""
    return _is_name(value, name) or any(_is_raw_text_node(node, name) for node in ast.walk(value))


def _exception_scopes(tree: ast.AST) -> list[tuple[str, list[ast.stmt]]]:
    """Each name bound to a caught exception, with the statements it is visible in.

    An ``except ... as exc`` block binds ``exc`` in its body. A function parameter annotated as
    an exception (``exc: Exception``, ``error: RestoreError | None``) binds it in the body.
    """
    scopes: list[tuple[str, list[ast.stmt]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.name is not None:
            scopes.append((node.name, node.body))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            scopes.extend(
                (arg.arg, node.body)
                for arg in args
                if arg.annotation is not None
                and any(word in ast.unparse(arg.annotation) for word in ("Exception", "Error"))
            )
    return scopes


def _raw_exception_text_sites(path: Path) -> list[int]:
    offending: set[int] = set()
    for name, body in _exception_scopes(ast.parse(path.read_text(encoding="utf-8"))):
        for statement in body:
            for node in ast.walk(statement):
                if not isinstance(node, ast.Call) or not _is_log_call(node):
                    continue
                if any(_writes_raw_text(value, name) for value in _logged_values(node)):
                    offending.add(node.lineno)
    return sorted(offending)


def test_no_log_call_in_the_service_writes_raw_exception_text() -> None:
    offenders = sorted(
        f"{path.relative_to(_SERVICE_ROOT)}:{line}"
        for path in _SERVICE_ROOT.rglob("*.py")
        for line in _raw_exception_text_sites(path)
    )

    assert offenders == [], "log raw exception text; use failure_detail(exc) or the class name"


def test_the_guard_flags_each_raw_text_shape(tmp_path: Path) -> None:
    """The scan is not vacuous: every forbidden shape is reported, the safe ones are not."""
    source = tmp_path / "sample.py"
    source.write_text(
        "def f():\n"
        "    try:\n"
        "        pass\n"
        "    except Exception as exc:\n"
        "        emit_log_entry(extra={'error': str(exc)})\n"  # 5
        "        emit_log_entry(extra={'error': repr(exc)})\n"  # 6
        "        emit_log_entry(extra={'error': f'boom {exc}'})\n"  # 7
        "        emit_log_entry(extra={'error': exc})\n"  # 8
        "        emit_log_entry(extra={'tb': ''.join(traceback.format_exception(exc))})\n"  # 9
        "        _LOG.warning('failed: %s', exc)\n"  # 10
        "        emit_log_entry(extra={'error': failure_detail(exc)})\n"
        "        emit_log_entry(extra={'type': type(exc).__name__})\n"
        "        _LOG.error('failed (%s)', type(exc).__name__)\n"
        "def g(error: Exception) -> None:\n"
        "    emit_log_entry(extra={'detail': str(error)})\n",  # 15
        encoding="utf-8",
    )

    assert _raw_exception_text_sites(source) == [5, 6, 7, 8, 9, 10, 15]
