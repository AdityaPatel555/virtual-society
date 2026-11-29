"""Optional, zero-cost, strictly allowlisted Wikipedia summary lookup."""

import os
import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

_WIKIPEDIA_API_BASE = "https://en.wikipedia.org/api/rest_v1/page/summary/"
_WIKIPEDIA_SEARCH_URL = "https://en.wikipedia.org/w/api.php"
_USER_AGENT = "VirtualSocietyPrototype/0.1 (local educational simulation)"
_STOPWORDS = frozenset(
    {
        "should",
        "would",
        "could",
        "does",
        "what",
        "when",
        "where",
        "why",
        "how",
        "universities",
        "allow",
        "people",
        "think",
        "about",
        "into",
        "from",
        "with",
        "that",
        "this",
        "they",
        "their",
    }
)


@dataclass(frozen=True, slots=True)
class ResearchSnippet:
    """Grounded public summary retrieved strictly from Wikipedia."""

    title: str
    summary: str
    url: str


def _extract_lookup_query(question: str) -> str | None:
    words = [
        w
        for w in re.findall(r"[A-Za-z0-9-]+", question)
        if len(w) >= 3 and w.lower() not in _STOPWORDS
    ]
    if not words:
        return None
    return " ".join(words[:4])


async def fetch_public_wikipedia_context(
    question: str,
    *,
    visibility: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ResearchSnippet | None:
    """Fetch a bounded public Wikipedia summary when enabled and online.

    Strictly skips external lookups for ``private`` discussions and fails closed (``None``)
    when offline or disabled so discussions never block or invent citations.
    """
    if visibility != "public":
        return None
    enabled = os.getenv("VIRTUAL_SOCIETY_ENABLE_WIKIPEDIA", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not enabled:
        return None

    query = _extract_lookup_query(question)
    if not query:
        return None

    try:
        async with httpx.AsyncClient(transport=transport, timeout=2.5) as client:
            search_resp = await client.get(
                _WIKIPEDIA_SEARCH_URL,
                params={
                    "action": "opensearch",
                    "search": query,
                    "limit": "1",
                    "namespace": "0",
                    "format": "json",
                },
                headers={"User-Agent": _USER_AGENT},
            )
            search_resp.raise_for_status()
            search_data = search_resp.json()
            if (
                not isinstance(search_data, list)
                or len(search_data) < 2
                or not isinstance(search_data[1], list)
                or not search_data[1]
            ):
                return None

            title = str(search_data[1][0]).strip()
            if not title:
                return None

            summary_resp = await client.get(
                f"{_WIKIPEDIA_API_BASE}{quote(title.replace(' ', '_'), safe='')}",
                headers={"User-Agent": _USER_AGENT},
            )
            summary_resp.raise_for_status()
            summary_data = summary_resp.json()
            extract = str(summary_data.get("extract", "")).strip()
            page_url = (
                summary_data.get("content_urls", {}).get("desktop", {}).get("page")
                or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='')}"
            )
            if not extract or not str(page_url).startswith("https://en.wikipedia.org/"):
                return None
            return ResearchSnippet(
                title=title,
                summary=extract[:380].strip(),
                url=str(page_url),
            )
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return None
