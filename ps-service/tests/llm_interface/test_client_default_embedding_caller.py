"""Tests for ps_service.llm_interface.client.default_embedding_caller."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from litellm.types.utils import EmbeddingResponse

from ps_service.llm_interface.client import default_embedding_caller

if TYPE_CHECKING:
    from collections.abc import Coroutine


def test_default_embedding_caller_forwards_args_to_litellm_embedding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    response = EmbeddingResponse()

    # Signature mirrors the real `litellm.embedding`, which itself takes `input`
    # (A002 is ignored tree-wide under tests/ per pyproject per-file-ignores).
    def fake_embedding(*, model: str, input: list[str], timeout: float) -> EmbeddingResponse:
        captured["model"] = model
        captured["input"] = input
        captured["timeout"] = timeout
        return response

    monkeypatch.setattr("ps_service.llm_interface.client.litellm.embedding", fake_embedding)

    text_input = ["hello world"]
    result = default_embedding_caller(model="fake-embed-model", inputs=text_input, timeout=30.0)

    assert captured["model"] == "fake-embed-model"
    assert captured["input"] == text_input
    assert captured["timeout"] == 30.0
    assert result is response


def test_default_embedding_caller_rejects_a_coroutine_and_closes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def never_awaited() -> EmbeddingResponse:
        return EmbeddingResponse()

    coroutine = never_awaited()

    def fake_embedding(
        *, model: str, input: list[str], timeout: float
    ) -> Coroutine[object, object, EmbeddingResponse]:
        del model, input, timeout
        return coroutine

    monkeypatch.setattr("ps_service.llm_interface.client.litellm.embedding", fake_embedding)

    with pytest.raises(TypeError, match="EmbeddingResponse"):
        default_embedding_caller(model="fake-embed-model", inputs=["hello"], timeout=30.0)

    assert coroutine.cr_frame is None  # closed: no "never awaited" RuntimeWarning
