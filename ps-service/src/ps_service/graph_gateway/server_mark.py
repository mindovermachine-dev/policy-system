"""The mark that a FalkorDB server's graphs were rebuilt from the mutation log.

Startup replay judges each graph by probing it: an empty graph is rebuilt, one that holds nodes
is left alone or caught up. That fails on a server that started empty while an older PS Service
was still running: what the older one wrote there is a graph with a few nodes and the applied
marker at the head, and the probe takes it as healthy. The FalkorDB 6.4 upgrade starts such a
server on purpose, because Valkey cannot load the old save files.

So startup replay also reads one plain key on the server. Without it, every logged graph that is
not halfway through a replay is dropped and rebuilt, and the key is set once every graph has been
dealt with. The key is saved with the graphs, so a server that restarts from its save file keeps
it. Only a PS Service that knows the key sets it, which is why an older one cannot vouch for a
server it wrote into.

The service composes the real port over its FalkorDB connection (`default_gateway`); the tests
inject an in-memory one.
"""

from __future__ import annotations

from typing import Protocol

SERVER_MARK_KEY = "ps:graph-log:rebuilt"
"""The key on the FalkorDB server; its value is the UTC time it was set, for operators only."""


class ServerMark(Protocol):
    """Read and set the server's mark, and drop a graph that must be rebuilt."""

    def is_set(self) -> bool:
        """Whether the server holds the mark.

        Returns:
            True when `SERVER_MARK_KEY` exists on the server.
        """
        ...

    def drop_graph(self, graph: str) -> None:
        """Delete a graph, indexes included; a graph that does not exist is skipped.

        Args:
            graph: Name of the graph.

        Side Effects:
            Deletes the graph's key on the server.
        """
        ...

    def set(self) -> None:
        """Set the mark.

        Side Effects:
            Writes `SERVER_MARK_KEY` on the server.
        """
        ...
