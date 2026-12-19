"""The error shape of an approval outcome: `{"error": {"code", "message"}}`.

When a signed approval's action does not take effect, the outcome stored on the approval, the
sign response and every status tool that returns the outcome carry the reason as an object with
a stable `code` and a caller-safe `message`, the same two fields as the REST error body. Outcomes
stored before the object form held a bare message string; `normalize_outcome` reads one of those
in the object form, so callers only ever see one shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

LEGACY_OUTCOME_ERROR_CODE: Final = "approval_failed"
"""The code given to an outcome stored with a bare message string, whose cause is not recorded."""


@dataclass(frozen=True, slots=True)
class OutcomeError:
    """Why a signed approval's action did not take effect.

    Attributes:
        code: The stable machine-readable code, lower snake case.
        message: Text safe to show the approver; it says what to do next.
    """

    code: str
    message: str

    def as_body(self) -> dict[str, object]:
        """Return the `{"code", "message"}` object stored under an outcome's `error` key."""
        return {"code": self.code, "message": self.message}

    def as_outcome(self) -> dict[str, object]:
        """Return the whole outcome of a failed action: `{"error": {"code", "message"}}`."""
        return {"error": self.as_body()}


def normalize_outcome_error(error: object) -> object:
    """Return an outcome's `error` value in the object form.

    Args:
        error: The value stored under an outcome's `error` key.

    Returns:
        `{"code": LEGACY_OUTCOME_ERROR_CODE, "message": error}` for a legacy string, else `error`
        unchanged.
    """
    if isinstance(error, str):
        return OutcomeError(LEGACY_OUTCOME_ERROR_CODE, error).as_body()
    return error


def normalize_outcome(outcome: dict[str, object] | None) -> dict[str, object] | None:
    """Return a stored approval outcome with its `error`, if any, in the object form.

    Args:
        outcome: The outcome read from an approval row, or `None` when none is stored yet.

    Returns:
        A new dict whose `error` value has passed through `normalize_outcome_error`, the
        outcome itself when it has no `error` key, or `None` for `None`. The argument is not
        changed.
    """
    if outcome is None or "error" not in outcome:
        return outcome
    return {**outcome, "error": normalize_outcome_error(outcome["error"])}
