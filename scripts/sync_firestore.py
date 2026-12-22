#!/usr/bin/env python3
"""
Firestore & Vercel Dashboard synchronization helper for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

Reads brand/config.json, episodes/ledger.json, and episodes/<slug>/episode.json,
normalizes Israel-timezone publish hours and style metadata, and syncs to Firestore
directly via firebase-admin (preferred locally) or via POST /api/ingest.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from zoneinfo import ZoneInfo

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
TZ_ISRAEL = ZoneInfo("Asia/Jerusalem")

HEBREW_WEEKDAYS = {
    6: "יום ראשון",   # Sunday
    0: "יום שני",     # Monday
    1: "יום שלישי",   # Tuesday
    2: "יום רביעי",   # Wednesday
    3: "יום חמישי",   # Thursday
    4: "יום שישי",    # Friday
    5: "יום שבת",     # Saturday
}

# Verified initial IG publish timestamps for early episodes lacking published_at in ledger.json
KNOWN_IG_TIMESTAMPS = {
    "18053457677821085": "2026-12-15T22:38:15+00:00",
    "17918841030481980": "2026-12-16T08:53:04+00:00",
}


def normalize_iso_timestamp(value: str | None) -> str | None:
    if not value:
        return None
    fixed = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", value.strip())
    if fixed.endswith("Z"):
        fixed = fixed[:-1] + "+00:00"
    dt = datetime.fromisoformat(fixed)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_ISRAEL)
    return dt.astimezone(timezone.utc).isoformat()


def get_israel_time_fields(iso_ts: str | None) -> tuple[int | None, str | None]:
    if not iso_ts:
        return None, None
    normalized = normalize_iso_timestamp(iso_ts)
    if not normalized:
        return None, None
    dt_il = datetime.fromisoformat(normalized).astimezone(TZ_ISRAEL)
    return dt_il.hour, HEBREW_WEEKDAYS.get(dt_il.weekday())


def classify_style_label(mode: str, cuts_count: int, ep_format: str = "monologue") -> str:
    if mode == "video":
        return "וידאו AI מלא"
    if ep_format == "dialogue":
        return "דיאלוג שתי דמויות · קצב מהיר"
    if cuts_count >= 10:
        return "תמונות מונפשות · קצב מהיר"
    return "תמונות מונפשות · קצב מאוזן"


def infer_topic_category(topic: str, hook_title: str = "") -> str:
    t = f"{topic} {hook_title}".lower()
    if any(w in t for w in ("מוח", "שוכח", "שכחת", "זוכר", "זיכרון", "חלום", "פסיכולוג", "לשכוח")):
        return "מוח ופסיכולוגיה"
    if any(w in t for w in ("קול", "גוף", "אוזן", "עיניים", "שינה", "לב", "דופק", "גולגולת")):
        return "גוף האדם ומדע"
    if any(w in t for w in ("כסף", "בנק", "מס", "חשמל", "קנייה", "סופר")):
        return "כסף וצרכנות"
    if any(w in t for w in ("טלפון", "וואטסאפ", "אינטרנט", "בינה", "מחשב", "מסך")):
        return "טכנולוגיה ויומיום"
    return "עובדות מפתיעות"


def load_json_file(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def get_firestore_client():
    import firebase_admin
    from firebase_admin import credentials, firestore

    if not firebase_admin._apps:
        key_path = PROJECT_ROOT / "firebase-key.json"
        b64_env = os.environ.get("FIREBASE_SERVICE_ACCOUNT_B64")
        gac_env = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        if key_path.exists():
            cred = credentials.Certificate(str(key_path))
        elif gac_env and Path(gac_env).exists():
            cred = credentials.Certificate(gac_env)
        elif b64_env:
            sa_dict = json.loads(base64.b64decode(b64_env).decode("utf-8"))
            cred = credentials.Certificate(sa_dict)
        else:
            raise FileNotFoundError(
                "No Firebase credentials found (expected firebase-key.json or FIREBASE_SERVICE_ACCOUNT_B64)."
            )
        firebase_admin.initialize_app(cred)
    return firestore.client()


def build_episode_payload(entry: dict[str, Any], now_iso: str) -> dict[str, Any]:
    slug = str(entry["slug"])
    ep_json = load_json_file(PROJECT_ROOT / "episodes" / slug / "episode.json", {}) or {}
    cuts = ep_json.get("cuts") or ep_json.get("scenes") or []
    cuts_count = len(cuts)
    motions = sorted({str(c["motion"]) for c in cuts if isinstance(c, dict) and c.get("motion")})
    mode = str(entry.get("mode") or ep_json.get("mode") or "image_animated")
    ep_format = str(entry.get("format") or ep_json.get("format") or ("dialogue" if ep_json.get("dialogue_turns") else "monologue"))

    media_id = entry.get("instagram_media_id")
    raw_published_at = entry.get("published_at")
    if not raw_published_at and media_id and str(media_id) in KNOWN_IG_TIMESTAMPS:
        raw_published_at = KNOWN_IG_TIMESTAMPS[str(media_id)]
    published_at = normalize_iso_timestamp(raw_published_at)
    hour_il, weekday_il = get_israel_time_fields(published_at)

    topic = str(entry.get("topic") or ep_json.get("topic") or "")
    hook_title = str(entry.get("hook_title") or ep_json.get("hook_title") or "")
    doc: dict[str, Any] = {
        "slug": slug,
        "episode_number": int(entry.get("episode_number") or ep_json.get("episode_number") or 0),
        "topic": topic,
        "hook_title": hook_title,
        "mode": mode,
        "format": ep_format,
        "style_label": classify_style_label(mode, cuts_count, ep_format),
        "topic_category": str(entry.get("topic_category") or infer_topic_category(topic, hook_title)),
        "duration_seconds": float(entry.get("duration_seconds") or ep_json.get("duration") or 0.0),
        "cuts_count": cuts_count,
        "motions": motions,
        "speed_factor": float(ep_json.get("speed_factor") or 1.0),
        "published": bool(entry.get("published", False)),
        "status": str(entry.get("status") or ("published" if entry.get("published") else "draft")),
        "published_at": published_at,
        "publish_hour_il": hour_il,
        "day_of_week_il": weekday_il,
        "cloudinary_url": entry.get("cloudinary_url"),
        "instagram_media_id": media_id,
        "permalink": entry.get("permalink"),
        "youtube_video_id": entry.get("youtube_video_id"),
        "youtube_url": entry.get("youtube_url"),
        "tiktok_url": entry.get("tiktok_url"),
    }
    return {k: v for k, v in doc.items() if v is not None or k in ("published_at", "publish_hour_il", "day_of_week_il")}


def build_channel_payload(
    config: dict[str, Any],
    followers_count: int | None = None,
    follows_count: int | None = None,
    media_count: int | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "brand_name": config.get("brand_name", "תשאלו את דוד ויקי"),
        "instagram_handle": config.get("instagram_handle", "ask.dod.wiki"),
        "instagram_page_id": str(config.get("instagram_page_id", "17841450981020700")),
        "autopilot_schedule": "09:00 Asia/Jerusalem (א'-ו')",
        "last_synced_at": now_iso or datetime.now(timezone.utc).isoformat(),
    }
    if config.get("buffer_youtube_channel_id"):
        payload["youtube_connected"] = True
    if config.get("buffer_tiktok_channel_id"):
        payload["tiktok_connected"] = True
    if followers_count is not None:
        payload["followers_count"] = followers_count
    if follows_count is not None:
        payload["follows_count"] = follows_count
    if media_count is not None:
        payload["media_count"] = media_count
    return payload


def sync_via_firestore_admin(
    channel_payload: dict[str, Any],
    episode_docs: list[dict[str, Any]],
    create_snapshot: bool,
    force_zero_metrics: bool = False,
) -> dict[str, Any]:
    db = get_firestore_client()
    now_iso = datetime.now(timezone.utc).isoformat()

    channel_ref = db.collection("meta").document("channel")
    existing_channel_snap = channel_ref.get()
    existing_channel = existing_channel_snap.to_dict() if existing_channel_snap.exists else {}
    merged_channel = {**existing_channel, **channel_payload}
    merged_channel.setdefault("followers_count", 0)
    merged_channel.setdefault("follows_count", 0)
    merged_channel.setdefault("media_count", sum(1 for ep in episode_docs if ep.get("published")))
    merged_channel.setdefault("youtube_connected", False)
    merged_channel.setdefault("youtube_subscribers", 0)
    merged_channel.setdefault("tiktok_connected", False)
    merged_channel.setdefault("tiktok_followers", 0)
    merged_channel.setdefault("insights_permission_status", "blocked_by_zapier_scope")
    channel_ref.set(merged_channel, merge=True)

    existing_ep_snaps = {doc.id: doc.to_dict() or {} for doc in db.collection("episodes").stream()}
    batch = db.batch()
    total_views = 0
    total_likes = 0
    total_comments = 0

    for ep in episode_docs:
        slug = ep["slug"]
        existing = existing_ep_snaps.get(slug, {})
        existing_metrics = existing.get("metrics") or {}
        ig_metrics = dict(existing_metrics.get("instagram") or {})

        if not ig_metrics or force_zero_metrics:
            ig_metrics = {
                "views": None,
                "reach": None,
                "likes": 0,
                "comments_count": 0,
                "shares": None,
                "saved": None,
                "avg_watch_time_s": None,
                "updated_at": now_iso,
            }

        ep_final = dict(ep)
        if not ep_final.get("published_at") and existing.get("published_at"):
            ep_final["published_at"] = existing["published_at"]
            hour_il, weekday_il = get_israel_time_fields(existing["published_at"])
            ep_final["publish_hour_il"] = hour_il
            ep_final["day_of_week_il"] = weekday_il

        ep_final["metrics"] = {**existing_metrics, "instagram": ig_metrics}
        batch.set(db.collection("episodes").document(slug), ep_final, merge=True)

        if ep_final.get("published"):
            total_views += int(ig_metrics.get("views") or 0)
            total_likes += int(ig_metrics.get("likes") or 0)
            total_comments += int(ig_metrics.get("comments_count") or 0)

    snapshot_id = None
    if create_snapshot:
        snapshot_id = now_iso.replace(":", "-").replace(".", "-")
        batch.set(
            db.collection("snapshots").document(snapshot_id),
            {
                "captured_at": now_iso,
                "instagram_followers": int(merged_channel.get("followers_count") or 0),
                "instagram_media_count": int(merged_channel.get("media_count") or 0),
                "total_views": total_views,
                "total_likes": total_likes,
                "total_comments": total_comments,
                "youtube_subscribers": int(merged_channel.get("youtube_subscribers") or 0),
                "tiktok_followers": int(merged_channel.get("tiktok_followers") or 0),
            },
        )

    batch.commit()
    return {
        "mode": "firestore_admin",
        "episodes_synced": len(episode_docs),
        "snapshot_id": snapshot_id,
        "followers_count": merged_channel.get("followers_count"),
        "media_count": merged_channel.get("media_count"),
    }


def sync_via_ingest_api(
    channel_payload: dict[str, Any],
    episode_docs: list[dict[str, Any]],
    create_snapshot: bool,
) -> dict[str, Any]:
    ingest_url = os.environ.get("DOD_WIKI_INGEST_URL", "https://ask-dod-wiki.vercel.app/api/ingest")
    ingest_secret = os.environ.get("DOD_WIKI_INGEST_SECRET") or os.environ.get("INGEST_SECRET")
    if not ingest_secret:
        raise RuntimeError("Missing DOD_WIKI_INGEST_SECRET env var for API ingest.")

    now_iso = datetime.now(timezone.utc).isoformat()
    payload: dict[str, Any] = {
        "channel": channel_payload,
        "episodes": episode_docs,
    }
    if create_snapshot:
        payload["snapshot"] = {
            "captured_at": now_iso,
            "instagram_followers": int(channel_payload.get("followers_count") or 0),
            "instagram_media_count": int(
                channel_payload.get("media_count") or sum(1 for e in episode_docs if e.get("published"))
            ),
            "total_views": 0,
            "total_likes": 0,
            "total_comments": 0,
        }

    resp = requests.post(
        ingest_url,
        json=payload,
        headers={"Authorization": f"Bearer {ingest_secret}"},
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Ingest API failed ({resp.status_code}): {resp.text[:400]}")
    return {"mode": "ingest_api", **resp.json()}


def sync_all(
    *,
    followers_count: int | None = None,
    follows_count: int | None = None,
    media_count: int | None = None,
    create_snapshot: bool = False,
    via_api: bool = False,
    force_zero_metrics: bool = False,
) -> dict[str, Any]:
    config = load_json_file(PROJECT_ROOT / "brand" / "config.json", {}) or {}
    ledger = load_json_file(PROJECT_ROOT / "episodes" / "ledger.json", {"episodes": []}) or {"episodes": []}
    now_iso = datetime.now(timezone.utc).isoformat()

    channel_payload = build_channel_payload(
        config,
        followers_count=followers_count,
        follows_count=follows_count,
        media_count=media_count,
        now_iso=now_iso,
    )
    episode_docs = [build_episode_payload(entry, now_iso) for entry in ledger.get("episodes", []) if entry.get("slug")]

    if via_api:
        return sync_via_ingest_api(channel_payload, episode_docs, create_snapshot)

    try:
        return sync_via_firestore_admin(channel_payload, episode_docs, create_snapshot, force_zero_metrics)
    except FileNotFoundError:
        return sync_via_ingest_api(channel_payload, episode_docs, create_snapshot)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sync ask_dod_wiki episodes & channel metrics to Firestore.")
    parser.add_argument("--followers", type=int, default=None, help="Set Instagram followers_count in meta/channel")
    parser.add_argument("--follows", type=int, default=None, help="Set Instagram follows_count in meta/channel")
    parser.add_argument("--media-count", type=int, default=None, help="Set Instagram media_count in meta/channel")
    parser.add_argument("--snapshot", action="store_true", help="Also write a point-in-time document into snapshots/")
    parser.add_argument("--via-api", action="store_true", help="Sync through Vercel POST /api/ingest instead of direct Firestore")
    parser.add_argument("--force-zero-metrics", action="store_true", help="Reset IG metrics skeleton on synced episodes")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = sync_all(
        followers_count=args.followers,
        follows_count=args.follows,
        media_count=args.media_count,
        create_snapshot=args.snapshot,
        via_api=args.via_api,
        force_zero_metrics=args.force_zero_metrics,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
