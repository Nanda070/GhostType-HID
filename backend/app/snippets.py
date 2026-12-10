"""In-memory LRU store for generated snippets controlled via Telegram inline buttons."""

from __future__ import annotations

import secrets
from collections import OrderedDict
from dataclasses import dataclass


@dataclass
class Snippet:
    sid: str
    text: str
    mode: str
    profile: str
    wpm: int
    chat_id: int
    message_id: int | None = None
    buffer_id: str | None = None


class SnippetStore:
    """Bounded LRU store mapping short snippet IDs to Snippet objects."""

    def __init__(self, max_items: int = 200) -> None:
        if max_items < 1:
            raise ValueError("max_items must be >= 1")
        self._max_items = max_items
        self._items: OrderedDict[str, Snippet] = OrderedDict()

    def add(
        self,
        *,
        text: str,
        mode: str = "ide",
        profile: str = "fast",
        wpm: int = 80,
        chat_id: int = 0,
        message_id: int | None = None,
        buffer_id: str | None = None,
    ) -> Snippet:
        sid = secrets.token_hex(4)
        snippet = Snippet(
            sid=sid,
            text=text,
            mode=mode,
            profile=profile,
            wpm=wpm,
            chat_id=chat_id,
            message_id=message_id,
            buffer_id=buffer_id,
        )
        self._items[sid] = snippet
        self._items.move_to_end(sid)
        while len(self._items) > self._max_items:
            self._items.popitem(last=False)
        return snippet

    def get(self, sid: str) -> Snippet | None:
        snippet = self._items.get(sid)
        if snippet is not None:
            self._items.move_to_end(sid)
        return snippet

    def __len__(self) -> int:
        return len(self._items)
