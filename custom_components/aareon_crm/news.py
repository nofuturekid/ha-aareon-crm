"""Pure helpers for the landlord's news (Drupal JSON:API nodes)."""

from __future__ import annotations

import html
import re
from typing import Any

from .claims import PortalEvent

EVENT_PUBLISHED = "published"
EVENT_TYPES = [EVENT_PUBLISHED]
SUMMARY_LENGTH = 200
STATE_LENGTH = 255

_TAG_RE = re.compile(r"<[^>]*>")


def published(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Items with an id and `status` true, newest `created` first."""
    visible = [
        item
        for item in items
        if isinstance(item, dict)
        and item.get("id")
        and (item.get("attributes") or {}).get("status") is True
    ]
    return sorted(visible, key=lambda i: str(i["attributes"].get("created") or ""), reverse=True)


def plain_text(markup: str | None, limit: int) -> str | None:
    """HTML to one line of plain text, cut at `limit` characters."""
    if not markup:
        return None
    text = " ".join(html.unescape(_TAG_RE.sub(" ", markup)).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or None


def summary(item: dict[str, Any]) -> str | None:
    """The teaser the portal shows, else the start of the body."""
    body = item["attributes"].get("body") or {}
    return plain_text(body.get("summary") or body.get("value"), SUMMARY_LENGTH)


def link(base_url: str, item: dict[str, Any]) -> str:
    """The portal's own news page (its web app routes news by the node's UUID)."""
    return f"{base_url}/app/de/news-detail/{item['id']}"


def snapshot(items: list[dict[str, Any]]) -> list[str]:
    """IDs of the published items (nothing else is stored)."""
    return sorted(item["id"] for item in published(items))


def diff(previous: list[str], items: list[dict[str, Any]]) -> list[PortalEvent]:
    """A `published` event per item not seen before, oldest first."""
    known = set(previous)
    return [
        PortalEvent(
            EVENT_PUBLISHED,
            {
                "title": item["attributes"].get("title"),
                "date": item["attributes"].get("created"),
                "summary": summary(item),
            },
        )
        for item in reversed(published(items))
        if item["id"] not in known
    ]
