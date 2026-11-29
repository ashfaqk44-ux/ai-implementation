"""Fake chat model for offline tests. Plugs into LLMService(chat_model=...), so the real
service code (prompt rendering, spend guard, call log) runs; only the network call is replaced.

Tests never call a real model. Real-model tests are marked `live` (uv run pytest -m live).
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel

Answer = BaseModel | dict | Callable[[type[BaseModel], list], BaseModel | dict]


class FakeChatModel:
    """Returns scripted answers, one per call, in order.

    Each answer is a pydantic object, a dict (validated against the requested schema), or a
    function (schema, messages) -> answer. The last answer repeats when the script runs out.
    Every call's messages are kept in `self.calls`, so tests can check what the LLM was sent.
    """

    def __init__(self, *answers: Answer, tokens: tuple[int, int] = (100, 50)):
        if not answers:
            raise ValueError("FakeChatModel needs at least one answer")
        self.answers = list(answers)
        self.tokens = tokens
        self.calls: list[list] = []

    def with_structured_output(self, schema: type[BaseModel], **_: Any) -> "_FakeRunnable":
        return _FakeRunnable(self, schema)

    def _next(self, schema: type[BaseModel], messages: list) -> BaseModel:
        self.calls.append(messages)
        answer = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
        if callable(answer) and not isinstance(answer, BaseModel):
            answer = answer(schema, messages)
        return answer if isinstance(answer, schema) else schema.model_validate(
            answer.model_dump() if isinstance(answer, BaseModel) else answer)


class _FakeRunnable:
    def __init__(self, model: FakeChatModel, schema: type[BaseModel]):
        self.model, self.schema = model, schema

    def invoke(self, messages: list) -> dict:
        parsed = self.model._next(self.schema, messages)
        tin, tout = self.model.tokens
        raw = SimpleNamespace(usage_metadata={"input_tokens": tin, "output_tokens": tout})
        return {"raw": raw, "parsed": parsed, "parsing_error": None}
