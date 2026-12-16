#!/usr/bin/env python3
"""Upload a rendered Reel MP4 to Cloudinary using the configured unsigned upload preset."""

import argparse
import json
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def upload_video(video_path: Path, cloud_name: str, upload_preset: str, folder: str = "dod_wiki_reels") -> dict:
    """Upload MP4 video to Cloudinary and return JSON response including secure_url."""
    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/video/upload"
    with video_path.open("rb") as f:
        resp = requests.post(
            url,
            data={"upload_preset": upload_preset, "folder": folder},
            files={"file": (video_path.name, f, "video/mp4")},
            timeout=300,
        )
    if not resp.ok:
        raise RuntimeError(f"Cloudinary upload failed ({resp.status_code}): {resp.text[:500]}")
    return resp.json()


def main():
    parser = argparse.ArgumentParser(description="Upload local Reel MP4 to Cloudinary.")
    parser.add_argument("--episode-dir", required=True, help="Episode directory containing final_reel.mp4")
    args = parser.parse_args()

    ep_dir = Path(args.episode_dir).resolve()
    mp4_path = ep_dir / "final_reel.mp4"
    if not mp4_path.exists():
        raise FileNotFoundError(f"Missing {mp4_path}")

    config = json.loads((PROJECT_ROOT / "brand" / "config.json").read_text(encoding="utf-8"))
    cloud_name = config["cloudinary_cloud_name"]
    preset = config["cloudinary_upload_preset"]

    res = upload_video(mp4_path, cloud_name, preset)
    secure_url = res["secure_url"]
    (ep_dir / "cloudinary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("CLOUDINARY_URL:", secure_url)
    print("PUBLIC_ID:", res.get("public_id"))
    print("BYTES:", res.get("bytes"))


if __name__ == "__main__":
    main()
