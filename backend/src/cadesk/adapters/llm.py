"""Gemini over its REST API (generativelanguage.googleapis.com), with function calling.

Kept to plain HTTP so it is easy to fake in tests. Used by the voice brain
(cadesk.gateway.brain) and partner Q&A (cadesk.actions.qa).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


class LlmError(Exception):
    pass


@dataclass
class FunctionCall:
    name: str
    args: dict[str, Any]


@dataclass
class LlmReply:
    text: str
    calls: list[FunctionCall]
    raw_content: dict[str, Any]  # the model turn, to send back in history


class GeminiClient:
    BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, api_key: str, model: str, http: httpx.Client | None = None) -> None:
        self.api_key = api_key
        self.model = model
        self.http = http or httpx.Client(timeout=30)

    def generate(
        self,
        *,
        system: str,
        contents: list[dict[str, Any]],
        functions: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> LlmReply:
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": temperature},
        }
        if functions:
            body["tools"] = [{"functionDeclarations": functions}]
        try:
            r = self.http.post(
                f"{self.BASE}/{self.model}:generateContent",
                headers={"x-goog-api-key": self.api_key},
                json=body,
            )
            r.raise_for_status()
            data = r.json()
            content = data["candidates"][0]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LlmError(f"Gemini call failed: {exc}") from exc
        parts = content.get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        calls = [FunctionCall(p["functionCall"]["name"], p["functionCall"].get("args", {}) or {})
                 for p in parts if "functionCall" in p]
        return LlmReply(text=text, calls=calls, raw_content=content)
