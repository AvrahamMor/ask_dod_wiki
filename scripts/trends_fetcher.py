#!/usr/bin/env python3
"""
Free ($0) daily Israeli hot-trends & science/tech/health buzz fetcher
for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

Fetches public RSS feeds (Google Trends IL, Google News HE Science/Tech/Health, Geektime),
pre-filters tragic/violent/partisan headlines, and builds a clean trend brief for Gemini.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import requests


TREND_FEEDS: tuple[tuple[str, str], ...] = (
    ("Google Trends IL", "https://trends.google.com/trending/rss?geo=IL"),
    ("מדע (Google News IL)", "https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=he&gl=IL&ceid=IL:he"),
    ("טכנולוגיה ודיגיטל (Ynet)", "https://www.ynet.co.il/Integration/StoryRss544.xml"),
    ("בריאות וגוף (Ynet)", "https://www.ynet.co.il/Integration/StoryRss1208.xml"),
    ("Geektime IL", "https://www.geektime.co.il/feed/"),
)

# Pre-filter heavy tragedy/war/violent crime headlines unsuitable for comedy shorts
SENSITIVE_SUBSTRINGS: tuple[str, ...] = (
    "נהרג",
    "הרוג",
    "נרצח",
    "רצח",
    "פיגוע",
    "התנקש",
    "ירי",
    "נורה",
    "מצבו אנוש",
    "נקבע מותו",
    "מוות",
    "מתה",
    "התאבד",
    "חטופ",
    "מלחמה",
    "תקיפה בעזה",
    "טילים",
    "קטלני",
    "קטלנית",
    "אסון",
    "הלוויה",
    "אונס",
    "תקיפה מינית",
    "טרור",
    "סרטן",
    "אשפוז",
    "גידול ממאיר",
)


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    txt = html.unescape(raw)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    # Trim trailing publisher suffix like " - YNET" or " - הארץ"
    txt = re.sub(r"\s+-\s+[^-]{2,28}$", "", txt).strip()
    return txt


def _is_safe_comedy_headline(title: str) -> bool:
    if not title or len(title) < 4:
        return False
    low = title.lower()
    return not any(bad in low for bad in SENSITIVE_SUBSTRINGS)


def fetch_rss_items(source_name: str, url: str, limit: int = 10, timeout_s: float = 8.0) -> list[dict[str, str]]:
    """Fetch and normalize items from a public RSS/Atom feed."""
    resp = requests.get(
        url,
        timeout=timeout_s,
        headers={"User-Agent": "Mozilla/5.0 (DodWikiTrendBot/1.0)"},
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    results: list[dict[str, str]] = []
    seen_titles: set[str] = set()

    # Standard RSS <channel>/<item>
    for item in root.findall(".//item"):
        title = _clean_text(item.findtext("title"))
        if not title or title in seen_titles or not _is_safe_comedy_headline(title):
            continue
        seen_titles.add(title)
        results.append({"source": source_name, "title": title})
        if len(results) >= limit:
            return results

    # Fallback Atom <entry>
    atom_ns = "{http://www.w3.org/2005/Atom}"
    for entry in root.findall(f".//{atom_ns}entry"):
        title = _clean_text(entry.findtext(f"{atom_ns}title"))
        if not title or title in seen_titles or not _is_safe_comedy_headline(title):
            continue
        seen_titles.add(title)
        results.append({"source": source_name, "title": title})
        if len(results) >= limit:
            return results

    return results


def fetch_safe_daily_trends(max_per_feed: int = 7, max_total: int = 24) -> dict[str, object]:
    """Fetch safe daily trending/science/tech/health topics in Israel cleanly in parallel."""
    items_by_source: dict[str, list[dict[str, str]]] = {}
    errors: dict[str, str] = {}

    with ThreadPoolExecutor(max_workers=len(TREND_FEEDS)) as pool:
        future_map = {
            pool.submit(fetch_rss_items, src_name, url, max_per_feed): src_name
            for src_name, url in TREND_FEEDS
        }
        for fut in as_completed(future_map):
            src_name = future_map[fut]
            try:
                rows = fut.result()
                if rows:
                    items_by_source[src_name] = rows
            except Exception as exc:
                errors[src_name] = str(exc)

    merged: list[dict[str, str]] = []
    seen_norm: set[str] = set()
    for src_name, _ in TREND_FEEDS:
        for row in items_by_source.get(src_name, []):
            norm = re.sub(r"\W+", "", row["title"].lower())
            if norm and norm not in seen_norm:
                seen_norm.add(norm)
                merged.append(row)
                if len(merged) >= max_total:
                    break
        if len(merged) >= max_total:
            break

    lines = [f"- [{row['source']}] {row['title']}" for row in merged]
    prompt_block = (
        "\n".join(lines)
        if lines
        else "- (No live trend feeds reachable right now; pick an evergreen relatable Israeli everyday mystery)"
    )

    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "sources_ok": list(items_by_source.keys()),
        "errors": errors,
        "items": merged,
        "prompt_block": prompt_block,
    }


def save_trends_cache(cache_path: Path, data: dict[str, object]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    brief = fetch_safe_daily_trends()
    print(json.dumps(brief, ensure_ascii=False, indent=2))
