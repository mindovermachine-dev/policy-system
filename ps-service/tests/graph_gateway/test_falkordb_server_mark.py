"""`FalkorDBServerMark` against a hand-written stand-in for the Redis client.

The real engine is exercised by the `falkordb_live` startup replay tests; here the port's own
logic: which key it reads and writes, and that dropping a graph deletes its key.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, cast

from ps_service.graph_gateway.default_gateway import FalkorDBServerMark
from ps_service.graph_gateway.server_mark import SERVER_MARK_KEY

if TYPE_CHECKING:
    from falkordb import FalkorDB


class _Connection:
    def __init__(self, *present: str) -> None:
        self.keys: dict[str, str] = dict.fromkeys(present, "")

    def exists(self, *names: str) -> int:
        return sum(1 for name in names if name in self.keys)

    def delete(self, *names: str) -> int:
        return sum(1 for name in names if self.keys.pop(name, None) is not None)

    def set(self, name: str, value: str) -> bool:
        self.keys[name] = value
        return True


class _Database:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection


def _mark(connection: _Connection) -> FalkorDBServerMark:
    database = cast("FalkorDB", _Database(connection))
    return FalkorDBServerMark(lambda: database)


def test_a_server_without_the_key_is_unmarked() -> None:
    assert not _mark(_Connection("compliance")).is_set()


def test_setting_the_mark_writes_the_key_with_the_utc_time() -> None:
    connection = _Connection()
    mark = _mark(connection)

    mark.set()

    assert mark.is_set()
    assert datetime.fromisoformat(connection.keys[SERVER_MARK_KEY]).utcoffset() is not None


def test_dropping_a_graph_deletes_only_its_key() -> None:
    connection = _Connection("compliance", SERVER_MARK_KEY)

    _mark(connection).drop_graph("compliance")
    _mark(connection).drop_graph("never-created")

    assert set(connection.keys) == {SERVER_MARK_KEY}
