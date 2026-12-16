"""Packaged JSON Schema copies used to validate REST-boundary request payloads.

Holds the intake JSON Schema that ``ps_service.domain_schema`` generates. `ps-cli` packages an
identical copy; ``python -m ps_service.domain_schema check`` compares both with the generated text.
"""

from __future__ import annotations
