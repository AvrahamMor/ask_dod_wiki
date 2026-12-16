#!/usr/bin/env python3
"""Record a published episode in episodes/ledger.json and optionally clean heavy local media."""

import argparse
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description="Update ledger and clean heavy media after Instagram publish.")
    parser.add_argument("--episode-dir", required=True, help="Episode directory")
    parser.add_argument("--instagram-id", required=True, help="Published Instagram media ID")
    parser.add_argument("--permalink", required=True, help="Published Instagram Reel permalink")
    parser.add_argument("--cloudinary-url", required=True, help="Cloudinary video URL")
    parser.add_argument("--cleanup", action="store_true", help="Remove heavy local mp4/wav/jpg files to save disk space")
    args = parser.parse_args()

    ep_dir = Path(args.episode_dir).resolve()
    ep_json = ep_dir / "episode.json"
    ep = json.loads(ep_json.read_text(encoding="utf-8"))

    ledger_path = PROJECT_ROOT / "episodes" / "ledger.json"
    if ledger_path.exists():
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    else:
        ledger = {"episodes": []}

    entry = {
        "episode_number": ep.get("episode_number"),
        "slug": ep.get("slug", ep_dir.name),
        "mode": ep.get("mode", "image_animated"),
        "topic": ep.get("topic"),
        "hook_title": ep.get("hook_title"),
        "cloudinary_url": args.cloudinary_url,
        "instagram_media_id": args.instagram_id,
        "permalink": args.permalink,
        "status": "published",
        "published": True,
    }

    existing_idx = next((i for i, x in enumerate(ledger["episodes"]) if x.get("slug") == entry["slug"]), None)
    if existing_idx is not None:
        ledger["episodes"][existing_idx] = entry
    else:
        ledger["episodes"].append(entry)

    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Updated ledger: {entry['slug']} -> {args.permalink}")

    if args.cleanup:
        removed = []
        for pattern in ("*.mp4", "*.wav", "*.jpg", "*.png"):
            for f in ep_dir.glob(pattern):
                f.unlink()
                removed.append(f.name)
        print("Cleaned heavy local files:", removed)


if __name__ == "__main__":
    main()
