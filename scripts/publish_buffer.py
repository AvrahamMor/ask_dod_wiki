#!/usr/bin/env python3
"""
Upload and immediately publish rendered Shorts / TikTok videos via Buffer's GraphQL & TUS APIs.
Reads BUFFER_API_KEY from the process environment or Windows User registry.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUFFER_GRAPHQL_URL = "https://api.buffer.com"
BUFFER_UPLOAD_URL = "https://uploads.buffer.com/uploads"


def resolve_buffer_api_key() -> str:
    """Resolve BUFFER_API_KEY from env or Windows User registry without storing secrets in repo files."""
    key = os.environ.get("BUFFER_API_KEY")
    if key:
        return key.strip()
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                val, _ = winreg.QueryValueEx(k, "BUFFER_API_KEY")
                if val:
                    os.environ["BUFFER_API_KEY"] = str(val).strip()
                    return os.environ["BUFFER_API_KEY"]
        except OSError:
            pass
    raise RuntimeError("BUFFER_API_KEY environment variable is not set.")


def _graphql(
    api_key: str,
    query: str,
    variables: dict[str, Any] | None = None,
    timeout: int = 30,
    max_attempts: int = 3,
) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.post(
                BUFFER_GRAPHQL_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={"query": query, "variables": variables or {}},
                timeout=timeout,
            )
            if not resp.ok:
                if resp.status_code >= 500 and attempt < max_attempts:
                    last_exc = RuntimeError(f"Buffer GraphQL HTTP {resp.status_code}: {resp.text[:500]}")
                    time.sleep(5 * attempt)
                    continue
                raise RuntimeError(f"Buffer GraphQL HTTP {resp.status_code}: {resp.text[:500]}")
            payload = resp.json()
            if payload.get("errors"):
                raise RuntimeError(f"Buffer GraphQL error: {json.dumps(payload['errors'], ensure_ascii=False)}")
            return payload.get("data") or {}
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(5 * attempt)
                continue
            raise
    raise RuntimeError(f"Buffer GraphQL failed after {max_attempts} attempts: {last_exc}")


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _http_with_retry(method: str, url: str, *, max_attempts: int = 3, **kwargs: Any) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = requests.request(method, url, **kwargs)
            if resp.ok or resp.status_code < 500:
                return resp
            last_exc = RuntimeError(f"HTTP {resp.status_code} for {url}")
        except requests.RequestException as exc:
            last_exc = exc
        if attempt < max_attempts:
            time.sleep(5 * attempt)
    raise RuntimeError(f"{method} {url} failed after {max_attempts} attempts: {last_exc}")


def upload_video_to_buffer(
    video_path: Path,
    organization_id: str,
    api_key: str,
    ready_timeout_s: int = 120,
) -> dict[str, Any]:
    """Upload a local MP4 via Buffer's TUS endpoint and wait until the asset status is ready."""
    if not video_path.exists():
        raise FileNotFoundError(f"Missing video file: {video_path}")

    file_size = video_path.stat().st_size
    metadata = (
        f"filename {_b64(video_path.name)},"
        f"organizationId {_b64(organization_id)},"
        f"filetype {_b64('video/mp4')}"
    )
    create_resp = _http_with_retry(
        "POST",
        BUFFER_UPLOAD_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Tus-Resumable": "1.0.0",
            "Upload-Length": str(file_size),
            "Upload-Metadata": metadata,
        },
        timeout=30,
    )
    if create_resp.status_code not in (200, 201):
        raise RuntimeError(f"Buffer TUS create failed ({create_resp.status_code}): {create_resp.text[:400]}")

    location = create_resp.headers.get("Location")
    if not location:
        raise RuntimeError("Buffer TUS create succeeded without a Location header.")
    if location.startswith("/"):
        location = "https://uploads.buffer.com" + location

    chunk_size = 32 * 1024 * 1024
    offset = 0
    asset_info: dict[str, Any] = {}
    with video_path.open("rb") as f:
        while offset < file_size:
            f.seek(offset)
            chunk = f.read(chunk_size)
            if not chunk:
                break
            patch_resp = _http_with_retry(
                "PATCH",
                location,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Tus-Resumable": "1.0.0",
                    "Upload-Offset": str(offset),
                    "Content-Type": "application/offset+octet-stream",
                },
                data=chunk,
                timeout=300,
            )
            if patch_resp.status_code not in (200, 204):
                raise RuntimeError(
                    f"Buffer TUS PATCH failed at offset {offset} ({patch_resp.status_code}): {patch_resp.text[:400]}"
                )
            offset = int(patch_resp.headers.get("Upload-Offset") or (offset + len(chunk)))
            if patch_resp.text:
                try:
                    asset_info = patch_resp.json()
                except ValueError:
                    pass

    asset_id = asset_info.get("id")
    if not asset_id:
        raise RuntimeError(f"Buffer TUS upload finished without an asset ID: {asset_info}")

    if asset_info.get("status") == "ready":
        return asset_info

    asset_query = """
    query GetAsset($input: AssetsInput!) {
      assets(input: $input) {
        edges {
          node {
            id
            status
          }
        }
      }
    }
    """
    deadline = time.monotonic() + ready_timeout_s
    while time.monotonic() < deadline:
        data = _graphql(api_key, asset_query, {"input": {"organizationId": organization_id, "ids": [asset_id]}})
        edges = (data.get("assets") or {}).get("edges") or []
        if edges:
            node = edges[0].get("node") or {}
            status = node.get("status")
            if status == "ready":
                asset_info["status"] = "ready"
                return asset_info
            if status == "failed":
                raise RuntimeError(f"Buffer asset processing failed for asset {asset_id}.")
        time.sleep(3)

    raise TimeoutError(f"Buffer asset {asset_id} did not reach ready status within {ready_timeout_s}s.")


def build_youtube_short_title(hook_title: str | None, topic: str | None, caption: str) -> str:
    """Format a valid <=100-char YouTube Shorts title."""
    raw = (
        (hook_title or "").strip()
        or (topic or "").strip()
        or (caption.splitlines()[0].strip() if caption else "")
        or "תשאלו את דוד ויקי"
    )
    if "#shorts" in raw.lower():
        return raw[:100]
    return f"{raw[:91].strip()} #Shorts"


def build_youtube_short_description(caption: str) -> str:
    """Ensure #Shorts is included in the YouTube description."""
    base = (caption or "תשאלו את דוד ויקי! #תשאלואתדודויקי").strip()
    if "#shorts" in base.lower():
        return base
    return f"{base}\n\n#Shorts"


def build_tiktok_caption(caption: str) -> str:
    """Adapt an episode caption cleanly for TikTok discovery."""
    base = (caption or "תשאלו את דוד ויקי! #תשאלואתדודויקי").strip()
    base = re.sub(r"#רילס\b", "#טיקטוקישראל", base)
    extra = [tag for tag in ("#טיקטוקישראל", "#פוריו", "#fyp") if tag not in base.lower()]
    if extra:
        base = f"{base} {' '.join(extra)}"
    return base[:2200]


def extract_youtube_video_id(url: str | None) -> str | None:
    """Extract the 11-char YouTube video ID from any youtube.com or youtu.be URL."""
    if not url:
        return None
    patterns = (
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"youtube\.com/shorts/([A-Za-z0-9_-]{11})",
        r"[?&]v=([A-Za-z0-9_-]{11})",
    )
    for pat in patterns:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def _resolve_asset_id(
    video_path: Path | None,
    organization_id: str,
    api_key: str,
    asset_id: str | None,
) -> str:
    if asset_id:
        return asset_id
    if not video_path:
        raise ValueError("Either video_path or asset_id must be provided.")
    asset_info = upload_video_to_buffer(video_path, organization_id, api_key)
    return str(asset_info["id"])


def _create_and_wait_buffer_post(
    api_key: str,
    post_input: dict[str, Any],
    *,
    platform_label: str,
    publish_timeout_s: int = 240,
) -> dict[str, Any]:
    """Run Buffer createPost mutation and wait until status reaches sent/scheduled or error."""
    mutation = """
    mutation CreateBufferPost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post {
            id
            status
            dueAt
            externalLink
            error {
              message
              rawError
            }
          }
        }
        ... on NotFoundError { message }
        ... on UnauthorizedError { message }
        ... on UnexpectedError { message }
        ... on RestProxyError { message }
        ... on LimitReachedError { message }
        ... on InvalidInputError { message }
      }
    }
    """
    res = _graphql(api_key, mutation, {"input": post_input}, timeout=60)
    payload = res.get("createPost") or {}
    post = payload.get("post")
    if not post:
        raise RuntimeError(f"Buffer createPost ({platform_label}) failed: {payload.get('message') or payload}")

    post_id = str(post["id"])
    status = post.get("status")
    external_link = post.get("externalLink")
    due_at = post.get("dueAt")
    terminal_statuses = ("scheduled", "sent", "error") if post_input.get("mode") == "customScheduled" else ("sent", "error")

    if status not in terminal_statuses:
        post_query = """
        query GetBufferPost($input: PostInput!) {
          post(input: $input) {
            id
            status
            dueAt
            externalLink
            sentAt
            error {
              message
              rawError
            }
          }
        }
        """
        deadline = time.monotonic() + publish_timeout_s
        while time.monotonic() < deadline:
            time.sleep(5)
            pdata = _graphql(api_key, post_query, {"input": {"id": post_id}})
            post = pdata.get("post") or {}
            status = post.get("status")
            due_at = post.get("dueAt")
            external_link = post.get("externalLink")
            if status in terminal_statuses:
                break

    if status == "error":
        err = post.get("error") or {}
        raise RuntimeError(
            f"Buffer failed publishing post {post_id} to {platform_label}: {err.get('message') or err}"
        )

    return {
        "ok": status in ("sent", "scheduled", "sending"),
        "buffer_post_id": post_id,
        "status": status,
        "due_at": due_at,
        "external_link": external_link,
    }


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    fixed = raw.strip()
    if fixed.endswith("Z"):
        fixed = fixed[:-1] + "+00:00"
    dt = datetime.fromisoformat(fixed)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_latest_channel_post_time(api_key: str, organization_id: str, channel_id: str) -> datetime | None:
    """Return the latest sentAt/dueAt UTC timestamp among active or sent posts on a Buffer channel."""
    q = """
    query LatestChannelPosts($input: PostsInput!) {
      posts(input: $input, first: 10) {
        edges {
          node {
            status
            sentAt
            dueAt
          }
        }
      }
    }
    """
    data = _graphql(
        api_key,
        q,
        {"input": {"organizationId": organization_id, "filter": {"channelIds": [channel_id], "status": ["sent", "scheduled", "sending"]}}},
    )
    latest: datetime | None = None
    for edge in (data.get("posts") or {}).get("edges") or []:
        node = edge.get("node") or {}
        for ts_key in ("sentAt", "dueAt"):
            dt = _parse_iso_utc(node.get(ts_key))
            if dt and (latest is None or dt > latest):
                latest = dt
    return latest


def compute_safe_due_at_iso(
    last_post_dt: datetime | None,
    *,
    min_gap_seconds: int = 86_520,
    now_utc: datetime | None = None,
) -> str | None:
    """
    Respect Buffer Free's rolling 24h channel limit (1 post / 24h on YouTube).
    Returns None when safe to publish immediately, or an ISO-8601 UTC timestamp for customScheduled.
    """
    if last_post_dt is None:
        return None
    now = now_utc or datetime.now(timezone.utc)
    unlock = last_post_dt.astimezone(timezone.utc) + timedelta(seconds=min_gap_seconds)
    if now >= unlock:
        return None
    return unlock.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _build_youtube_post_input(
    channel_id: str,
    asset_id: str,
    title: str,
    description: str,
    category_id: str,
    due_at_iso: str | None,
) -> dict[str, Any]:
    post_input: dict[str, Any] = {
        "channelId": channel_id,
        "text": description,
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at_iso else "shareNow",
        "needsApproval": False,
        "assets": [{"video": {"id": asset_id, "metadata": {"title": title}}}],
        "metadata": {
            "youtube": {
                "title": title,
                "type": "short",
                "categoryId": category_id,
                "privacy": "public",
                "madeForKids": False,
                "notifySubscribers": True,
                "embeddable": True,
            }
        },
    }
    if due_at_iso:
        post_input["dueAt"] = due_at_iso
    return post_input


def publish_youtube_short(
    video_path: Path | None,
    channel_id: str,
    organization_id: str,
    title: str,
    description: str,
    *,
    api_key: str | None = None,
    asset_id: str | None = None,
    category_id: str = "23",
    due_at_iso: str | None = None,
    auto_respect_24h_limit: bool = True,
    publish_timeout_s: int = 240,
) -> dict[str, Any]:
    """
    Upload a video (unless asset_id is supplied) and publish or safely schedule as a public YouTube Short via Buffer.
    Respects Buffer Free's rolling 24h YouTube limit by scheduling at last_post + 24h + 2m when needed.
    """
    tok = api_key or resolve_buffer_api_key()
    resolved_asset_id = _resolve_asset_id(video_path, organization_id, tok, asset_id)

    scheduled_iso = due_at_iso
    last_dt: datetime | None = None
    if scheduled_iso is None and auto_respect_24h_limit:
        last_dt = get_latest_channel_post_time(tok, organization_id, channel_id)
        scheduled_iso = compute_safe_due_at_iso(last_dt)

    try:
        res = _create_and_wait_buffer_post(
            tok,
            _build_youtube_post_input(channel_id, resolved_asset_id, title, description, category_id, scheduled_iso),
            platform_label="YouTube",
            publish_timeout_s=publish_timeout_s,
        )
    except RuntimeError as exc:
        err_lower = str(exc).lower()
        is_24h_limit = "24 hours" in err_lower or "daily posting limit" in err_lower
        if not scheduled_iso and auto_respect_24h_limit and is_24h_limit:
            anchor = last_dt or get_latest_channel_post_time(tok, organization_id, channel_id) or datetime.now(timezone.utc)
            fallback_iso = compute_safe_due_at_iso(anchor) or (
                datetime.now(timezone.utc) + timedelta(seconds=86_520)
            ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            res = _create_and_wait_buffer_post(
                tok,
                _build_youtube_post_input(channel_id, resolved_asset_id, title, description, category_id, fallback_iso),
                platform_label="YouTube",
                publish_timeout_s=publish_timeout_s,
            )
        else:
            raise

    yt_id = extract_youtube_video_id(res.get("external_link"))
    res["buffer_asset_id"] = resolved_asset_id
    res["youtube_video_id"] = yt_id
    res["youtube_url"] = f"https://www.youtube.com/shorts/{yt_id}" if yt_id else res.get("external_link")
    return res


def publish_tiktok_video(
    video_path: Path | None,
    channel_id: str,
    organization_id: str,
    caption: str,
    *,
    api_key: str | None = None,
    asset_id: str | None = None,
    due_at_iso: str | None = None,
    publish_timeout_s: int = 240,
) -> dict[str, Any]:
    """Upload a video (unless asset_id is supplied) and publish immediately or schedule it to TikTok via Buffer."""
    tok = api_key or resolve_buffer_api_key()
    resolved_asset_id = _resolve_asset_id(video_path, organization_id, tok, asset_id)
    post_input: dict[str, Any] = {
        "channelId": channel_id,
        "text": caption,
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at_iso else "shareNow",
        "needsApproval": False,
        "assets": [{"video": {"id": resolved_asset_id, "metadata": {"thumbnailOffset": 500}}}],
        "metadata": {
            "tiktok": {
                "isAiGenerated": False,
                "isBrandedContent": False,
                "isBrandOrganic": False,
            }
        },
    }
    if due_at_iso:
        post_input["dueAt"] = due_at_iso
    res = _create_and_wait_buffer_post(
        tok,
        post_input,
        platform_label="TikTok",
        publish_timeout_s=publish_timeout_s,
    )
    res["buffer_asset_id"] = resolved_asset_id
    res["tiktok_url"] = res.get("external_link")
    return res


def publish_instagram_reel(
    video_path: Path | None,
    channel_id: str,
    organization_id: str,
    caption: str,
    *,
    api_key: str | None = None,
    asset_id: str | None = None,
    due_at_iso: str | None = None,
    share_to_feed: bool = True,
    publish_timeout_s: int = 420,
) -> dict[str, Any]:
    """Upload a video (unless asset_id is supplied) and publish immediately or schedule an Instagram Reel via Buffer."""
    tok = api_key or resolve_buffer_api_key()
    resolved_asset_id = _resolve_asset_id(video_path, organization_id, tok, asset_id)
    post_input: dict[str, Any] = {
        "channelId": channel_id,
        "text": (caption or "")[:2200],
        "schedulingType": "automatic",
        "mode": "customScheduled" if due_at_iso else "shareNow",
        "needsApproval": False,
        "assets": [{"video": {"id": resolved_asset_id, "metadata": {"thumbnailOffset": 500}}}],
        "metadata": {
            "instagram": {
                "type": "reel",
                "shouldShareToFeed": share_to_feed,
                "isAiGenerated": False,
            }
        },
    }
    if due_at_iso:
        post_input["dueAt"] = due_at_iso
    res = _create_and_wait_buffer_post(
        tok,
        post_input,
        platform_label="Instagram",
        publish_timeout_s=publish_timeout_s,
    )
    res["buffer_asset_id"] = resolved_asset_id
    res["permalink"] = res.get("external_link")
    return res


def verify_buffer_channels(config: dict[str, Any], api_key: str | None = None) -> dict[str, Any]:
    """Verify configured Buffer channels exist and are unlocked."""
    org_id = config.get("buffer_organization_id")
    if not org_id:
        raise RuntimeError("buffer_organization_id is missing from brand/config.json.")
    tok = api_key or resolve_buffer_api_key()
    q = """
    query Channels($input: ChannelsInput!) {
      channels(input: $input) {
        id
        name
        service
        type
        isLocked
      }
    }
    """
    data = _graphql(tok, q, {"input": {"organizationId": org_id}}, timeout=30)
    by_id = {str(ch.get("id")): ch for ch in (data.get("channels") or []) if ch}
    configured = {
        "youtube": config.get("buffer_youtube_channel_id"),
        "tiktok": config.get("buffer_tiktok_channel_id"),
        "instagram": config.get("buffer_instagram_channel_id"),
    }
    summary: dict[str, Any] = {}
    for platform, ch_id in configured.items():
        if not ch_id:
            continue
        ch = by_id.get(str(ch_id))
        if not ch:
            raise RuntimeError(f"Configured Buffer {platform} channel {ch_id} was not found in organization {org_id}.")
        if ch.get("isLocked"):
            raise RuntimeError(f"Buffer {platform} channel {ch.get('name')} ({ch_id}) is locked.")
        summary[platform] = {
            "id": ch.get("id"),
            "name": ch.get("name"),
            "service": ch.get("service"),
            "type": ch.get("type"),
        }
    if not summary:
        raise RuntimeError("No Buffer channel IDs are configured in brand/config.json.")
    return {"ok": True, "organization_id": org_id, "channels": summary}


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish an episode Short / TikTok / Instagram Reel via Buffer.")
    parser.add_argument("--episode-dir", required=True, help="Episode directory containing episode.json & final_reel.mp4")
    parser.add_argument("--platform", choices=("youtube", "tiktok", "instagram", "both", "all"), default="youtube")
    parser.add_argument("--asset-id", default=None, help="Optional already-uploaded Buffer video asset ID")
    args = parser.parse_args()

    ep_dir = Path(args.episode_dir).resolve()
    ep_json = json.loads((ep_dir / "episode.json").read_text(encoding="utf-8"))
    config = json.loads((PROJECT_ROOT / "brand" / "config.json").read_text(encoding="utf-8"))

    org_id = config["buffer_organization_id"]
    api_key = resolve_buffer_api_key()
    caption = ep_json.get("caption", "")
    mp4_path = None if args.asset_id else (ep_dir / "final_reel.mp4")
    asset_id = _resolve_asset_id(mp4_path, org_id, api_key, args.asset_id)

    out: dict[str, Any] = {"asset_id": asset_id}
    if args.platform in ("youtube", "both", "all"):
        title = build_youtube_short_title(ep_json.get("hook_title"), ep_json.get("topic"), caption)
        desc = build_youtube_short_description(caption)
        out["youtube"] = publish_youtube_short(
            None,
            config["buffer_youtube_channel_id"],
            org_id,
            title,
            desc,
            api_key=api_key,
            asset_id=asset_id,
        )
    if args.platform in ("tiktok", "both", "all"):
        tt_caption = build_tiktok_caption(caption)
        out["tiktok"] = publish_tiktok_video(
            None,
            config["buffer_tiktok_channel_id"],
            org_id,
            tt_caption,
            api_key=api_key,
            asset_id=asset_id,
        )
    if args.platform in ("instagram", "all"):
        out["instagram"] = publish_instagram_reel(
            None,
            config["buffer_instagram_channel_id"],
            org_id,
            caption,
            api_key=api_key,
            asset_id=asset_id,
        )

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
