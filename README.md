# תשאלו את דוד ויקי (@ask.dod.wiki)

Automated Hebrew short-form video production and publishing pipeline for **תשאלו את דוד ויקי** (`@ask.dod.wiki`).

## Structure
- `brand/` — Brand config, character poses, theme music, and logo.
- `scripts/produce_episode.py` — TTS voiceover, word-level transcription, RTL ASS subtitles, AI scene generation, and FFmpeg animated 9:16 Reel rendering.
- `scripts/upload_cloudinary.py` — Uploads rendered Reels to Cloudinary.
- `scripts/daily_autopilot.py` — Daily unattended script generation, video production, Cloudinary upload, Zapier webhook publishing, and ledger cleanup.
- `scripts/mark_published.py` — Updates `episodes/ledger.json` and cleans heavy local media.
- `episodes/` — Episode metadata (`episode.json`, `subtitles.ass`, `ledger.json`).

## Required Environment Variables
- `GEMINI_API_KEY` — Google Gemini API key (script, TTS, transcription, and image generation).
- `ZAPIER_DOD_WIKI_WEBHOOK_URL` — Zapier Catch Hook URL for publishing Reels to Instagram.
