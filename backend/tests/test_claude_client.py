"""Unit tests for Claude snippet generator and code fence stripping."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.claude_client import (
    GeneratorNotConfigured,
    SnippetGenerator,
    build_system_prompt,
    strip_code_fences,
)


def test_strip_code_fences_with_language():
    raw = "```python\ndef foo():\n    return 1\n```"
    assert strip_code_fences(raw) == "def foo():\n    return 1"


def test_strip_code_fences_without_language():
    raw = "```\nline1\n    line2\n```"
    assert strip_code_fences(raw) == "line1\n    line2"


def test_strip_code_fences_no_fences():
    raw = "def foo():\n    return 2"
    assert strip_code_fences(raw) == raw


def test_strip_code_fences_opening_only():
    raw = "```cpp\nint x = 1;"
    assert strip_code_fences(raw) == "int x = 1;"


def test_strip_code_fences_preserves_inner_fences():
    raw = "```markdown\nheader\n```python\nprint(1)\n```\nfooter\n```"
    assert strip_code_fences(raw) == "header\n```python\nprint(1)\n```\nfooter"


def test_strip_code_fences_empty():
    assert strip_code_fences("") == ""
    assert strip_code_fences("   \n  ") == ""
    assert strip_code_fences("```python\n```") == ""


async def test_generator_with_image_and_code_mode():
    create_mock = AsyncMock(
        return_value=SimpleNamespace(
            content=[SimpleNamespace(type="text", text="```python\nprint('ok')\n```")]
        )
    )
    fake_client = SimpleNamespace(messages=SimpleNamespace(create=create_mock))
    gen = SnippetGenerator(
        api_key="",
        model="claude-sonnet-4-20250514",
        max_tokens=2048,
        client=fake_client,
    )

    img_bytes = b"\x89PNG\r\nfake-image"
    result = await gen.generate(None, image=img_bytes, media_type="image/png", raw=False)
    assert result == "print('ok')"

    create_mock.assert_awaited_once()
    kwargs = create_mock.await_args.kwargs
    assert kwargs["model"] == "claude-sonnet-4-20250514"
    assert kwargs["max_tokens"] == 2048
    assert kwargs["system"] == build_system_prompt(raw=False)

    user_content = kwargs["messages"][0]["content"]
    assert user_content[0]["type"] == "image"
    assert user_content[0]["source"]["media_type"] == "image/png"
    assert user_content[0]["source"]["data"] == base64.b64encode(img_bytes).decode("ascii")
    assert "Transcribe the code" in user_content[1]["text"]


async def test_generator_raw_mode_text():
    create_mock = AsyncMock(
        return_value=SimpleNamespace(
            content=[SimpleNamespace(type="text", text="plain text output")]
        )
    )
    fake_client = SimpleNamespace(messages=SimpleNamespace(create=create_mock))
    gen = SnippetGenerator(api_key="", client=fake_client)

    result = await gen.generate("Write greeting", raw=True)
    assert result == "plain text output"
    kwargs = create_mock.await_args.kwargs
    assert kwargs["system"] == build_system_prompt(raw=True)


async def test_generator_not_configured_without_api_key():
    gen = SnippetGenerator(api_key="")
    with pytest.raises(GeneratorNotConfigured):
        await gen.generate("hello")


async def test_generator_requires_prompt_or_image():
    fake_client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock()))
    gen = SnippetGenerator(api_key="k", client=fake_client)
    with pytest.raises(ValueError):
        await gen.generate(None, image=None)


def test_system_prompt_enforces_middle_dev_single_file_and_no_comments():
    code_prompt = build_system_prompt(raw=False)
    assert "SINGLE file" in code_prompt
    assert "ZERO comments" in code_prompt
    assert "TODO" in code_prompt
    assert "res, ans, cur" in code_prompt
    assert "```" in code_prompt

    raw_prompt = build_system_prompt(raw=True)
    assert "same language" in raw_prompt
    assert "\\uXXXX" in raw_prompt
    assert "print(...)" in raw_prompt
    assert "ASCII" not in raw_prompt
    assert "```" in raw_prompt
