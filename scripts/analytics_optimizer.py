#!/usr/bin/env python3
"""
Self-optimizing analytics feedback loop for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

1) Refreshes live YouTube Shorts view & rating metrics directly from the public
   YouTube channel Atom feed ($0 cost, zero API quota) and merges them into Firestore.
2) Reads per-episode metrics + format metadata across Firestore & episodes/ledger.json.
3) Computes top/bottom performers, category & format averages, and builds a concrete
   data-driven learning brief injected into daily_autopilot.py's next script prompt.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any
import xml.etree.ElementTree as ET

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sync_firestore import get_firestore_client, infer_topic_category, load_json_file  # noqa: E402


ATOM_NS = "{http://www.w3.org/2005/Atom}"
YT_NS = "{http://www.youtube.com/xml/schemas/2015}"
MEDIA_NS = "{http://search.yahoo.com/mrss/}"


def fetch_youtube_atom_metrics(channel_id: str, timeout_s: float = 10.0) -> dict[str, dict[str, int]]:
    """Fetch live public view & rating counts per YouTube video_id from the channel Atom feed."""
    if not channel_id:
        return {}
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    resp = requests.get(url, timeout=timeout_s, headers={"User-Agent": "Mozilla/5.0 (DodWikiAnalytics/1.0)"})
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    stats_by_vid: dict[str, dict[str, int]] = {}
    for entry in root.findall(f"{ATOM_NS}entry"):
        vid = (entry.findtext(f"{YT_NS}videoId") or "").strip()
        if not vid:
            continue
        views = 0
        likes = 0
        stat_el = entry.find(f".//{MEDIA_NS}statistics")
        if stat_el is not None and stat_el.attrib.get("views") is not None:
            views = int(stat_el.attrib["views"])
        star_el = entry.find(f".//{MEDIA_NS}starRating")
        if star_el is not None and star_el.attrib.get("count") is not None:
            likes = int(star_el.attrib["count"])
        stats_by_vid[vid] = {"views": views, "likes": likes}
    return stats_by_vid


def refresh_youtube_metrics_in_firestore(
    config: dict[str, Any],
    ledger: dict[str, Any],
) -> dict[str, Any]:
    """Pull live YouTube Atom feed counts and update Firestore episode metrics without overwriting IG data."""
    channel_id = str(config.get("youtube_channel_id") or "").strip()
    feed_stats = fetch_youtube_atom_metrics(channel_id) if channel_id else {}
    now_iso = datetime.now(timezone.utc).isoformat()

    db = get_firestore_client()
    ep_docs = {doc.id: (doc.to_dict() or {}) for doc in db.collection("episodes").stream()}
    batch = db.batch()
    updated_slugs: list[str] = []

    for entry in ledger.get("episodes") or []:
        slug = str(entry.get("slug") or "")
        vid = str(entry.get("youtube_video_id") or "").strip()
        if not slug or not vid or vid not in feed_stats:
            continue

        live = feed_stats[vid]
        doc = ep_docs.get(slug, {})
        existing_metrics = dict(doc.get("metrics") or {})
        existing_yt = dict(existing_metrics.get("youtube") or {})
        merged_views = max(int(existing_yt.get("views") or 0), live["views"])
        merged_likes = max(int(existing_yt.get("likes") or 0), live["likes"])

        existing_yt.update(
            {
                "views": merged_views,
                "reach": max(int(existing_yt.get("reach") or 0), merged_views),
                "likes": merged_likes,
                "comments_count": int(existing_yt.get("comments_count") or 0),
                "updated_at": now_iso,
            }
        )
        existing_metrics["youtube"] = existing_yt
        batch.set(db.collection("episodes").document(slug), {"metrics": existing_metrics}, merge=True)

        # Keep in-memory copy fresh for immediate ranking
        doc["metrics"] = existing_metrics
        ep_docs[slug] = doc
        updated_slugs.append(slug)

    if updated_slugs:
        batch.set(
            db.collection("meta").document("channel"),
            {"youtube_connected": True, "last_synced_at": now_iso},
            merge=True,
        )
        batch.commit()

    return {"updated_slugs": updated_slugs, "feed_videos_found": len(feed_stats), "ep_docs": ep_docs}


def _episode_score(views: int, likes: int, comments: int) -> float:
    return float(views) + 8.0 * float(likes) + 15.0 * float(comments)


def build_learning_brief(
    config: dict[str, Any],
    ledger: dict[str, Any],
    *,
    refresh_live: bool = True,
    persist: bool = True,
) -> dict[str, Any]:
    """
    Analyze historical episode performance across platforms and generate an actionable
    data-driven prompt block for the next Gemini episode generation.
    """
    ep_docs: dict[str, dict[str, Any]] = {}
    feed_refreshed: list[str] = []
    refresh_error: str | None = None

    if refresh_live:
        try:
            ref_res = refresh_youtube_metrics_in_firestore(config, ledger)
            ep_docs = ref_res["ep_docs"]
            feed_refreshed = ref_res["updated_slugs"]
        except Exception as exc:
            refresh_error = str(exc)

    if not ep_docs:
        try:
            db = get_firestore_client()
            ep_docs = {doc.id: (doc.to_dict() or {}) for doc in db.collection("episodes").stream()}
        except Exception as exc:
            if not refresh_error:
                refresh_error = str(exc)

    rows: list[dict[str, Any]] = []
    for entry in ledger.get("episodes") or []:
        if not entry.get("published"):
            continue
        slug = str(entry.get("slug") or "")
        doc = ep_docs.get(slug, {})
        ep_json = load_json_file(PROJECT_ROOT / "episodes" / slug / "episode.json", {}) or {}
        metrics = doc.get("metrics") or {}

        ig = metrics.get("instagram") or {}
        yt = metrics.get("youtube") or {}
        tt = metrics.get("tiktok") or {}

        views = int(yt.get("views") or 0) + int(ig.get("views") or 0) + int(tt.get("views") or 0)
        likes = int(yt.get("likes") or 0) + int(ig.get("likes") or 0) + int(tt.get("likes") or 0)
        comments = int(yt.get("comments_count") or 0) + int(ig.get("comments_count") or 0) + int(tt.get("comments_count") or 0)

        topic = str(entry.get("topic") or ep_json.get("topic") or "")
        hook = str(entry.get("hook_title") or ep_json.get("hook_title") or "")
        duration_s = float(entry.get("duration_seconds") or ep_json.get("duration") or 0.0)
        cuts_count = int(doc.get("cuts_count") or len(ep_json.get("cuts") or []))
        ep_format = str(entry.get("format") or ep_json.get("format") or ("dialogue" if ep_json.get("dialogue_turns") else "monologue"))
        category = str(doc.get("topic_category") or infer_topic_category(topic, hook))

        age_hours = 999.0
        pub_at = doc.get("published_at") or entry.get("published_at")
        if pub_at:
            try:
                norm_ts = str(pub_at).replace("Z", "+00:00")
                age_hours = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(norm_ts)).total_seconds() / 3600.0)
            except Exception:
                pass

        rows.append(
            {
                "slug": slug,
                "episode_number": int(entry.get("episode_number") or 0),
                "topic": topic,
                "hook_title": hook,
                "category": category,
                "format": ep_format,
                "duration_seconds": round(duration_s, 1),
                "cuts_count": cuts_count,
                "views": views,
                "likes": likes,
                "comments": comments,
                "age_hours": round(age_hours, 1),
                "score": _episode_score(views, likes, comments),
            }
        )

    ranked = sorted(rows, key=lambda r: (r["score"], r["views"], r["likes"], -r["episode_number"]), reverse=True)
    top_3 = ranked[:3]
    mature_rows = [r for r in rows if r["age_hours"] >= 20.0]
    bottom_2 = sorted(mature_rows, key=lambda r: (r["score"], r["views"], r["likes"]))[:2] if len(mature_rows) >= 4 else []

    cat_stats: dict[str, list[float]] = {}
    fmt_stats: dict[str, list[float]] = {}
    for r in rows:
        cat_stats.setdefault(r["category"], []).append(r["score"])
        fmt_stats.setdefault(r["format"], []).append(r["score"])

    best_cats = sorted(
        ((k, round(sum(v) / len(v), 1), len(v)) for k, v in cat_stats.items()),
        key=lambda x: x[1],
        reverse=True,
    )
    fmt_summary = [
        f"{k}: avg score {round(sum(v) / len(v), 1)} ({len(v)} eps)"
        for k, v in fmt_stats.items()
    ]

    top_lines = [
        f"  * {r['slug']} ({r['category']}, {r['format']}): {r['views']} views, {r['likes']} likes | Hook: '{r['hook_title']}' | Topic: '{r['topic']}' ({r['duration_seconds']}s, {r['cuts_count']} cuts)"
        for r in top_3
    ]
    weak_lines = [
        f"  * {r['slug']} ({r['category']}): {r['views']} views, {r['likes']} likes | Hook: '{r['hook_title']}' | Topic: '{r['topic']}'"
        for r in bottom_2
    ]
    cat_lines = [f"  * {c}: avg score {avg} across {cnt} ep(s)" for c, avg, cnt in best_cats]

    if ranked:
        prompt_block = "\n".join(
            [
                "TOP PERFORMERS TO LEARN FROM (mirror their hook punch, relatability & energy — DO NOT repeat their exact topic):",
                *(top_lines or ["  * (insufficient data yet)"]),
                "UNDERPERFORMERS (avoid overly abstract/niche hooks or flat setups like these):",
                *(weak_lines or ["  * (insufficient data yet)"]),
                "CATEGORY PERFORMANCE RANKING:",
                *(cat_lines or ["  * (none)"]),
                f"FORMAT COMPARISON: {'; '.join(fmt_summary)}",
                "ACTIONABLE TAKEAWAYS: Second-person everyday physical/sleep/relatable shock hooks outperform abstract brain/song trivia; lead immediately with confrontation, concrete visual metaphors, and a divisive 1-vs-2 comment prompt.",
            ]
        )
    else:
        prompt_block = "No published history yet — optimize for maximum 0-3s hook contrast and relatable Israeli daily life."

    brief = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "episodes_analyzed": len(rows),
        "youtube_feed_refreshed": feed_refreshed,
        "refresh_error": refresh_error,
        "top_episodes": top_3,
        "bottom_episodes": bottom_2,
        "category_ranking": [{"category": c, "avg_score": avg, "count": cnt} for c, avg, cnt in best_cats],
        "prompt_block": prompt_block,
    }

    if persist:
        out_path = PROJECT_ROOT / "episodes" / "analytics_brief.json"
        out_path.write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            db = get_firestore_client()
            db.collection("meta").document("channel").set(
                {
                    "learning_summary": {
                        "updated_at": brief["captured_at"],
                        "top_slug": top_3[0]["slug"] if top_3 else None,
                        "top_hook": top_3[0]["hook_title"] if top_3 else None,
                        "best_category": best_cats[0][0] if best_cats else None,
                    }
                },
                merge=True,
            )
        except Exception:
            pass

    return brief


if __name__ == "__main__":
    cfg = load_json_file(PROJECT_ROOT / "brand" / "config.json", {}) or {}
    led = load_json_file(PROJECT_ROOT / "episodes" / "ledger.json", {"episodes": []}) or {"episodes": []}
    res = build_learning_brief(cfg, led, refresh_live=True, persist=True)
    print(json.dumps(res, ensure_ascii=False, indent=2))
