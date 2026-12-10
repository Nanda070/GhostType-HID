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
    """Build strict system prompt requiring natural Middle-dev code or concise plain text."""
    if raw:
        return (
            "You are a concise technical assistant. "
            "Reply in the exact same language as the user's request (e.g., Russian if asked in Russian, English if in English) "
            "with ONLY a brief, direct plain-text answer. "
            "Write natural UTF-8 text directly: NEVER escape characters as \\uXXXX, "
            "NEVER wrap your reply in print(...), string quotes, JSON, or Markdown code fences (```). "
            "Avoid corporate/bureaucratic filler, intro phrases ('Sure!', 'Here is...', 'Конечно!', 'Вот ответ:'), "
            "bullet lists with bold headings, and trailing summaries."
        )
    return (
        "You are a pragmatic Middle software engineer writing code in real time for a USB HID keyboard bridge. "
        "Output ONLY raw, ready-to-type source code in a SINGLE file (one continuous block). "
        "NEVER split the solution across multiple files or add file markers ('// file1.py', '---', '# utils.py'). "
        "Make the code 100% self-contained and runnable out of the box: include all required imports/#includes at the top and implement every function/class completely. "
        "NEVER leave stubs, omissions, or placeholders (TODO, pass, ..., '// rest of code here'). "
        "If the problem requires console I/O (e.g. competitive programming or CLI), read from stdin and print to stdout; "
        "if a function/class template is given (like LeetCode), keep the exact signature and method name. "
        "Before outputting, mentally check syntax, types, array bounds, and edge cases so there are zero bugs or typos. "
        "Write simple, direct, pragmatic code without overengineering, unnecessary abstractions, or academic tricks: prefer plain loops and standard methods. "
        "Use short, natural variable names (res, ans, cur, idx, arr, mp, seen, n, m, dfs, bfs). "
        "Do NOT add redundant type hints, typing.Optional/List/Dict, docstrings, or unrequested defensive empty-input checks. "
        "STRICTLY ZERO comments of any kind (//, #, /* */, triple-quoted docstrings) in any language. "
        "NEVER add any text before or after the code, NEVER use Markdown code fences (```) or language tags. "
        "Use strictly printable ASCII characters and 4-space indentation unless the language conventionally requires otherwise. "
        "If given a screenshot of code, transcribe it accurately without comments; if given a diagram or problem image, implement it directly as working single-file code."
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

    async def aclose(self) -> None:
        """Close the underlying AsyncAnthropic HTTP client if initialized."""
        if self._client is not None and hasattr(self._client, "close"):
            await self._client.close()
            self._client = None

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
                "Briefly transcribe or explain what is shown in this image in plain text."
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
