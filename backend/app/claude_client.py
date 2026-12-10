"""Anthropic Claude client for generating clean code/text snippets from text or images."""

from __future__ import annotations

import base64
from typing import Any

from anthropic import AsyncAnthropic


class GeneratorNotConfigured(RuntimeError):
    """Raised when ANTHROPIC_API_KEY is missing and no custom client was provided."""


def strip_code_fences(text: str) -> str:
    """Remove accidental outer Markdown code fences while preserving inner indentation."""
    cleaned = text.strip()
    if not cleaned:
        return ""

    lines = cleaned.splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
    elif len(lines) >= 2 and lines[-1].strip() == "```":
        lines = lines[:-1]

    return "\n".join(lines).strip("\r\n")


def build_system_prompt(raw: bool = False) -> str:
    """Build strict system prompt requiring raw code or raw text with no Markdown wrappers."""
    if raw:
        return (
            "You are a precision text transcription and macro assistant. "
            "Output ONLY the final plain text requested by the user. "
            "Do NOT wrap your response in Markdown code fences (```), do NOT add any "
            "introduction, commentary, labels, or explanations. "
            "Use plain ASCII characters only."
        )
    return (
        "You are a precision code generator and screenshot transcriber for a USB HID keyboard bridge. "
        "Output ONLY raw, ready-to-type source code. "
        "NEVER wrap your output in Markdown code fences (```), NEVER include language tags, "
        "introductions, explanations, or trailing notes. "
        "Use strictly printable ASCII characters. "
        "Use 4-space indentation unless the target language conventionally requires another indent style. "
        "If given a screenshot of code, transcribe the code accurately. "
        "If given a diagram or architecture image, implement it as clean source code."
    )


class SnippetGenerator:
    """Async wrapper around Anthropic Messages API with lazy client initialization."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        max_tokens: int = 4096,
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self.model = model
        self.max_tokens = max_tokens
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            if not self._api_key:
                raise GeneratorNotConfigured(
                    "ANTHROPIC_API_KEY is not configured. Set it in backend/.env."
                )
            self._client = AsyncAnthropic(api_key=self._api_key)
        return self._client

    async def generate(
        self,
        prompt: str | None = None,
        *,
        image: bytes | None = None,
        media_type: str = "image/jpeg",
        raw: bool = False,
    ) -> str:
        """Generate a clean code or text snippet from a text prompt and/or image."""
        clean_prompt = (prompt or "").strip()
        if not clean_prompt and image is None:
            raise ValueError("Either prompt text or an image must be provided")

        content: list[dict[str, Any]] = []
        if image is not None:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": base64.b64encode(image).decode("ascii"),
                    },
                }
            )

        if not clean_prompt:
            clean_prompt = (
                "Transcribe the text in this image exactly."
                if raw
                else "Transcribe the code in this image exactly."
            )
        content.append({"type": "text", "text": clean_prompt})

        client = self._get_client()
        response = await client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=build_system_prompt(raw=raw),
            messages=[{"role": "user", "content": content}],
        )

        parts: list[str] = []
        for block in getattr(response, "content", []) or []:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text", "")))
            elif getattr(block, "type", None) == "text":
                parts.append(str(getattr(block, "text", "")))

        return strip_code_fences("".join(parts))
