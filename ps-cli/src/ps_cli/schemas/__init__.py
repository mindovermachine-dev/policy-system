"""Packaged JSON Schema copies `ps-cli` validates a submitted seed file against locally.

Holds `ps-cli`'s own copy of the intake JSON Schema that `ps-service` packages, kept
byte-identical to it; a drift-guard test asserts the match.
"""

from __future__ import annotations
