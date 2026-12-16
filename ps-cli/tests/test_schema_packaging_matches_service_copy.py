"""`ps-cli`'s packaged intake schema must stay byte-identical to the copy in `ps-service`.

The workspace shares no internal package between `ps-service` and `ps-cli`, so each packages its own
copy of the schema that `ps_service.domain_schema` generates. If they differ, `ps-cli` accepts a
file that the service refuses, or the reverse.
"""

from __future__ import annotations

from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_SCHEMA_NAME = "internal_regulation_intake_v1.schema.json"
_SERVICE_COPY = _REPO_ROOT / "ps-service" / "src" / "ps_service" / "api" / "schemas" / _SCHEMA_NAME
_CLI_COPY = _REPO_ROOT / "ps-cli" / "src" / "ps_cli" / "schemas" / _SCHEMA_NAME


def test_packaged_schema_copy_is_byte_identical_to_the_service_copy() -> None:
    assert _CLI_COPY.read_bytes() == _SERVICE_COPY.read_bytes()
