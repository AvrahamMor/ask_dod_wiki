#!/usr/bin/env python3
"""
Daily unattended runner for 'תשאלו את דוד ויקי' (@ask.dod.wiki).
Intended to be launched daily at 09:00 (Asia/Jerusalem) via Windows Task Scheduler:
  1) Picks the next episode number & a fresh topic avoiding episodes/ledger.json history
  2) Generates episodes/epNNN/episode.json using Gemini structured output
  3) Produces final_reel.mp4 via scripts/produce_episode.py
  4) Uploads MP4 to Cloudinary via scripts/upload_cloudinary.py
  5) Triggers the live Zapier Webhook workflow to publish to @ask.dod.wiki
  6) Updates episodes/ledger.json, cleans heavy local media, and writes episodes/latest_status.md
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from analytics_optimizer import build_learning_brief  # noqa: E402
from produce_episode import find_ffmpeg_tools, get_client, get_media_duration, load_config  # noqa: E402
from publish_buffer import (  # noqa: E402
    build_tiktok_caption,
    build_youtube_short_description,
    build_youtube_short_title,
    publish_instagram_reel,
    publish_tiktok_video,
    publish_youtube_short,
    resolve_buffer_api_key,
    upload_video_to_buffer,
    verify_buffer_channels,
)
from sync_firestore import sync_all  # noqa: E402
from trends_fetcher import fetch_safe_daily_trends, save_trends_cache  # noqa: E402
from upload_cloudinary import upload_video  # noqa: E402

POSE_FILES = (
    "pose_host.jpg",
    "pose_shocked.jpg",
    "pose_angry.jpg",
    "pose_facepalm.jpg",
    "pose_smug.jpg",
)
ASKER_POSE_FILES = (
    "asker_curious.jpg",
    "asker_confused.jpg",
    "asker_mindblown.jpg",
)
LOOP_FILES = (
    "loop_angry.mp4",
    "loop_shocked.mp4",
    "loop_smug.mp4",
    "loop_facepalm.mp4",
)
SCENE_FILES = (
    "scene_1.jpg",
    "scene_2.jpg",
    "scene_3.jpg",
    "scene_4.jpg",
    "scene_5.jpg",
)
ALLOWED_MOTIONS = ("zoom_in", "zoom_out", "pan_right", "pan_left", "shake_angry")

ImageKey = Literal[
    "pose_host.jpg",
    "pose_shocked.jpg",
    "pose_angry.jpg",
    "pose_facepalm.jpg",
    "pose_smug.jpg",
    "scene_1.jpg",
    "scene_2.jpg",
    "scene_3.jpg",
    "scene_4.jpg",
    "scene_5.jpg",
]
AllImageKey = Literal[
    "pose_host.jpg",
    "pose_shocked.jpg",
    "pose_angry.jpg",
    "pose_facepalm.jpg",
    "pose_smug.jpg",
    "asker_curious.jpg",
    "asker_confused.jpg",
    "asker_mindblown.jpg",
    "scene_1.jpg",
    "scene_2.jpg",
    "scene_3.jpg",
    "scene_4.jpg",
    "scene_5.jpg",
]
MotionType = Literal["zoom_in", "zoom_out", "pan_right", "pan_left", "shake_angry"]
SfxType = Literal["", "whoosh", "pop", "ding", "boom"]
SpeakerType = Literal["asker", "dod_wiki"]


class TopicImageSpec(BaseModel):
    filename: Literal["scene_1.jpg", "scene_2.jpg", "scene_3.jpg", "scene_4.jpg", "scene_5.jpg"]
    prompt: str = Field(description="9:16 3D cartoon prompt in English.")


class CutSpec(BaseModel):
    image_key: ImageKey
    motion: MotionType
    weight: float = Field(description="Relative weight (0.6-1.5).")
    sfx: SfxType = Field(default="", description="SFX at cut entry.")
    anchor_phrase: str = Field(default="", description="2-4 verbatim Hebrew words from script.")


class EpisodeDraft(BaseModel):
    topic: str = Field(description="Curiosity question in Hebrew.")
    hook_title: str = Field(description="3-5 word Hebrew hook.")
    trend_source: str = Field(default="", description="Optional trend headline that inspired the topic, or 'evergreen'.")
    script: str = Field(description="175-205 word Hebrew script.")
    caption: str = Field(description="Hebrew IG/TikTok caption.")
    topic_images: list[TopicImageSpec]
    cuts: list[CutSpec]


class DialogueTurnSpec(BaseModel):
    speaker: SpeakerType = Field(description="Use 'asker' (Ori, curious nephew) or 'dod_wiki' (grumpy uncle).")
    text: str = Field(description="Spoken Hebrew dialogue turn with no speaker label, brackets, or emojis.")


class DialogueCutSpec(BaseModel):
    turn_index: int = Field(description="0-based index into dialogue_turns.")
    image_key: AllImageKey
    motion: MotionType
    weight: float = Field(description="Relative weight (0.6-1.5).")
    sfx: SfxType = Field(default="", description="SFX at cut entry.")
    anchor_phrase: str = Field(default="", description="2-4 verbatim Hebrew words from that turn (empty for short turns).")


class DialogueEpisodeDraft(BaseModel):
    topic: str = Field(description="Curiosity question in Hebrew.")
    hook_title: str = Field(description="3-5 word Hebrew hook.")
    trend_source: str = Field(default="", description="Optional trend headline that inspired the topic, or 'evergreen'.")
    dialogue_turns: list[DialogueTurnSpec]
    caption: str = Field(description="Hebrew IG/TikTok caption.")
    topic_images: list[TopicImageSpec]
    cuts: list[DialogueCutSpec]


def setup_logging() -> logging.Logger:
    log_path = PROJECT_ROOT / "episodes" / "autopilot.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("dod_wiki_autopilot")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    return logger


def load_ledger() -> dict:
    ledger_path = PROJECT_ROOT / "episodes" / "ledger.json"
    if ledger_path.exists():
        return json.loads(ledger_path.read_text(encoding="utf-8"))
    return {"episodes": []}


def save_ledger(ledger: dict) -> None:
    ledger_path = PROJECT_ROOT / "episodes" / "ledger.json"
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


def next_episode_info(ledger: dict) -> tuple[int, str]:
    episodes = ledger.get("episodes") or []
    published_slugs = {ep.get("slug") for ep in episodes if ep.get("published")}
    max_num = max((int(ep.get("episode_number") or 0) for ep in episodes), default=0)
    num = max_num + 1
    while f"ep{num:03d}" in published_slugs:
        num += 1
    return num, f"ep{num:03d}"


def resolve_image_path(slug: str, key: str) -> str:
    if key in POSE_FILES:
        return f"brand/poses/{key}"
    if key in ASKER_POSE_FILES:
        return f"brand/poses_asker/{key}"
    if key in LOOP_FILES:
        return f"brand/loops/{key}"
    return f"episodes/{slug}/{key}"


def _clean_dialogue_turns(raw_turns: list[DialogueTurnSpec]) -> list[dict[str, str]]:
    """Normalize consecutive same-speaker turns and strip stray labels/emojis."""
    merged: list[dict[str, str]] = []
    for t in raw_turns:
        txt = re.sub(r"^(?:אורי|דוד ויקי)\s*[:\-]\s*", "", t.text.strip()).strip()
        if not txt:
            continue
        if merged and merged[-1]["speaker"] == t.speaker:
            merged[-1]["text"] = f"{merged[-1]['text']} {txt}".strip()
        else:
            merged.append({"speaker": t.speaker, "text": txt})
    return merged


def _build_validated_dialogue_cuts(
    raw_cuts: list[DialogueCutSpec],
    turns: list[dict[str, str]],
    slug: str,
) -> list[dict]:
    """
    Guarantee strict turn-order visual integrity:
    - 'asker' turns ONLY show ASKER_POSE_FILES (Ori lip-sync poses).
    - 'dod_wiki' turns ONLY show POSE_FILES or SCENE_FILES (never Ori's face).
    - Every turn has at least 1 cut, and all 5 custom scenes appear cleanly across Dod Wiki turns.
    """
    num_turns = len(turns)
    cuts_by_turn: dict[int, list[dict]] = {i: [] for i in range(num_turns)}

    for idx, c in enumerate(raw_cuts):
        ti = max(0, min(num_turns - 1, int(c.turn_index)))
        spk = turns[ti]["speaker"]
        key = str(c.image_key)
        if spk == "asker":
            if key not in ASKER_POSE_FILES:
                key = ASKER_POSE_FILES[ti % len(ASKER_POSE_FILES)]
            anchor = ""
        else:
            if key not in POSE_FILES and key not in SCENE_FILES:
                key = "pose_angry.jpg" if idx % 2 == 0 else "pose_host.jpg"
            anchor = c.anchor_phrase.strip() if c.anchor_phrase else ""
            if anchor and key in SCENE_FILES and anchor not in turns[ti]["text"]:
                anchor_tokens = [w for w in anchor.split() if len(w) >= 2]
                if not any(tok in turns[ti]["text"] for tok in anchor_tokens):
                    anchor = ""
        entry = {
            "turn_index": ti,
            "image": resolve_image_path(slug, key),
            "motion": c.motion,
            "weight": round(max(0.5, min(1.6, float(c.weight))), 2),
        }
        if c.sfx:
            entry["sfx"] = c.sfx
        if anchor:
            entry["anchor_phrase"] = anchor
        cuts_by_turn[ti].append(entry)

    # Ensure every turn has at least one matching cut
    dod_explanation_turns = [i for i, t in enumerate(turns) if t["speaker"] == "dod_wiki"]
    for ti in range(num_turns):
        if not cuts_by_turn[ti]:
            spk = turns[ti]["speaker"]
            fallback_img = ASKER_POSE_FILES[ti % len(ASKER_POSE_FILES)] if spk == "asker" else "pose_angry.jpg"
            cuts_by_turn[ti].append(
                {
                    "turn_index": ti,
                    "image": resolve_image_path(slug, fallback_img),
                    "motion": "zoom_in" if spk == "asker" else "shake_angry",
                    "weight": 0.9,
                    "sfx": "pop",
                }
            )

    # Ensure all 5 custom scene_1..scene_5 appear in Dod Wiki turns (not dropped by Gemini)
    dod_cuts_flat = [c for ti in dod_explanation_turns for c in cuts_by_turn[ti]]
    used_scenes = {Path(c["image"]).name for c in dod_cuts_flat if Path(c["image"]).name in SCENE_FILES}
    missing_scenes = [s for s in SCENE_FILES if s not in used_scenes]
    if missing_scenes and dod_explanation_turns:
        # Insert missing scenes evenly into longest Dod Wiki turns
        longest_ti = max(dod_explanation_turns, key=lambda i: len(turns[i]["text"]))
        for s_name in missing_scenes:
            cuts_by_turn[longest_ti].append(
                {
                    "turn_index": longest_ti,
                    "image": resolve_image_path(slug, s_name),
                    "motion": "zoom_in",
                    "weight": 0.95,
                    "sfx": "whoosh",
                }
            )

    ordered: list[dict] = []
    for ti in range(num_turns):
        for c in cuts_by_turn[ti]:
            # Avoid duplicate consecutive images inside a turn
            if ordered and ordered[-1]["image"] == c["image"] and turns[ti]["speaker"] == "dod_wiki":
                alt = "pose_shocked.jpg" if "pose_host" in c["image"] else "pose_host.jpg"
                c["image"] = resolve_image_path(slug, alt)
            ordered.append(c)
    return ordered


def generate_episode_json(
    config: dict,
    ledger: dict,
    ep_num: int,
    slug: str,
    forced_topic: str | None = None,
    ep_format: str = "dialogue",
    trends_brief: dict | None = None,
    learning_brief: dict | None = None,
) -> dict:
    """Ask Gemini script_model to produce a validated episode.json (dialogue or monologue) informed by trends & analytics."""
    client = get_client(timeout_ms=120_000)
    past = [
        f"- ep {ep.get('episode_number')}: {ep.get('topic')} (hook: {ep.get('hook_title')})"
        for ep in (ledger.get("episodes") or [])
        if ep.get("topic")
    ]
    past_block = "\n".join(past) if past else "- (none yet)"
    char_prompt = config["character_prompt"]
    trends_section = ""
    if not (forced_topic and forced_topic.strip()) and trends_brief and trends_brief.get("prompt_block"):
        trends_section = f"""
TODAY'S LIVE ISRAELI HOT TRENDS & VIRAL BUZZ:
{trends_brief['prompt_block']}
TREND SELECTION RULE: Check if one of today's safe Science/Tech/Health/Consumer buzz topics can spark an awesome, relatable, family-friendly everyday Israeli curiosity question (NEVER pick politics, war, violence, crime, or severe illness!). If a great comedic science/psychology angle jumps out from today's trends, use it and set `trend_source` to that headline; otherwise choose an irresistible everyday curiosity mystery matching top-performing channel patterns and set `trend_source` to "evergreen".
"""
    learning_section = ""
    if learning_brief and learning_brief.get("prompt_block"):
        learning_section = f"""
CHANNEL PERFORMANCE MEMORY (LEARN FROM REAL DATA):
{learning_brief['prompt_block']}
"""

    topic_rule = (
        f'1. topic: Focus specifically on this requested Hebrew topic/angle: "{forced_topic.strip()}". Keep the title crisp and engaging in Hebrew.'
        if forced_topic and forced_topic.strip()
        else "1. topic: A hyper-relatable, provocative everyday Israeli curiosity / brain-trick / consumer-trap / body-quirk / tech-habit question in Hebrew that sparks instant recognition or debate."
    )

    if ep_format == "dialogue" and config.get("asker_voice_id"):
        asker_name = config.get("asker_name", "אורי")
        prompt = f"""You are the head viral comedy writer for 'תשאלו את דוד ויקי' (@ask.dod.wiki), a Hebrew Shorts & Instagram Reels channel optimized for high watch-time, shares, and comments.
FORMAT: 2-CHARACTER FAST COMEDY DIALOGUE (like "סמוך על צביקה") between:
- `{asker_name}` (`speaker: "asker"`): Curious, naive, overly enthusiastic 21-year-old Israeli nephew in a sky-blue hoodie asking relatable questions and reacting in disbelief.
- `דוד ויקי` (`speaker: "dod_wiki"`): Grumpy, cynical, sarcastic yet brilliant 50-year-old Israeli uncle who roasts his nephew then drops mind-blowing science/psychology.

Past episodes (DO NOT repeat or closely overlap these topics):
{past_block}
{learning_section}{trends_section}
Create Episode #{ep_num} (slug: {slug}) following these exact rules:
{topic_rule}
2. hook_title: 3 to 5 explosive Hebrew curiosity/shock words ending with ?! or ! (must stop scrollers in 1 second).
3. dialogue_turns: 4 to 6 brisk alternating comedy turns totaling 175 to 205 Hebrew words (~61.5-68 seconds spoken, must exceed 61 seconds!).
   - Turn 0 (`asker`, 13-22 words): Explosive direct everyday question IMMEDIATELY in the first second (no "היי דוד" greetings — jump straight into the absurd question like "רגע דוד ויקי, איך לעזאזל...").
   - Turn 1 (`dod_wiki`, ~60-78 words): Grumpy roast + shocking Reason/Truth #1 with concrete relatable Israeli metaphor.
   - Turn 2 (`asker`, 10-18 words): Quick confused/disbelieving comedic interruption ("רגע אז...?!").
   - Turn 3 (`dod_wiki`, ~58-75 words): Mind-blowing Reason/Truth #2 + sharp reality punchline.
   - Turn 4 (`asker`, 6-12 words) + Turn 5 (`dod_wiki`, 20-28 words): Ori reacts shocked/amazed, and Dod Wiki closes seamlessly with a sharp binary comment debate ("כתבו 1 אם... או 2 אם...") + share/follow nudge ("שלחו לחבר... ותלחצו עוקב לפני שמחר דוד ויקי שובר עוד מיתוס").
   Pure natural spoken Israeli Hebrew ONLY in `text` (NEVER include speaker names/prefixes like "אורי:", NO brackets, NO stage directions, NO emojis, NO English letters, NO Arabic/Cyrillic characters).
4. caption: 2-4 punchy Hebrew lines with an engaging comment prompt + share line ("שלחו לחבר...") + relevant hashtags including #תשאלואתדודויקי #מדע #פסיכולוגיה #עובדות #רילס #הומורישראלי.
5. topic_images: Exactly 5 entries for filenames scene_1.jpg through scene_5.jpg. Each prompt MUST be in English, illustrate the EXACT concrete visual gag/metaphor spoken during Dod Wiki's turns (literal funny visual storytelling, avoid text/signs), preserve Dod Wiki's exact character look ({char_prompt}) when Dod Wiki appears, and end with: "Vertical 9:16 composition, vibrant stylized 3D cartoon, NO text, NO letters, NO numbers, NO watermarks anywhere in the image."
6. cuts: 18 to 26 rapid punchy cuts referencing `turn_index` in ascending chronological order (0 to len(dialogue_turns)-1):
   - When `turn_index` belongs to `"asker"`, `image_key` MUST ONLY be one of `asker_curious.jpg`, `asker_confused.jpg`, `asker_mindblown.jpg`!
   - When `turn_index` belongs to `"dod_wiki"`, `image_key` MUST ONLY alternate across Dod Wiki poses (`pose_angry.jpg`, `pose_shocked.jpg`, `pose_facepalm.jpg`, `pose_host.jpg`, `pose_smug.jpg`) AND ALL 5 custom scenes (`scene_1.jpg`..`scene_5.jpg` — every scene_1..scene_5 MUST appear on a dod_wiki turn!).
   - WORD-TO-IMAGE SYNC: Every `scene_1..scene_5` cut MUST set `anchor_phrase` to 2-4 exact consecutive Hebrew words copied VERBATIM from `dialogue_turns[turn_index].text`! Keep opening cuts fast (weight 0.6-0.85) with `sfx` ("whoosh", "pop", "ding", "boom") on hooks, speaker switches, and scene reveals.
"""
        schema = DialogueEpisodeDraft.model_json_schema()
    else:
        prompt = f"""You are the head viral comedy writer for 'תשאלו את דוד ויקי' (@ask.dod.wiki), a Hebrew Shorts & Instagram Reels channel optimized for high watch-time, shares, and comments.
Character persona: Grumpy, cynical, sarcastic yet brilliant 50-year-old Israeli uncle who roasts you for falling for everyday myths/traps, then drops mind-blowing real science/psychology in punchy spoken Israeli Hebrew.

Past episodes (DO NOT repeat or closely overlap these topics):
{past_block}
{learning_section}{trends_section}
Create Episode #{ep_num} (slug: {slug}) following these exact rules:
{topic_rule}
2. hook_title: 3 to 5 explosive Hebrew curiosity/shock words ending with ?! or ! (must make scrollers stop in 1 second — e.g. "המוח שלך משקר לך?!" or "הטעות הכי יקרה בקפה!").
3. script: 175 to 205 Hebrew words (~61.5-66 seconds at snappy comedic speed — must stay over 61 seconds!).
   - SECONDS 0-3 (CRITICAL HOOK): Start IMMEDIATELY on the first word with a shocking second-person confrontation, myth-shatter, or absurd truth (NO greeting, NO slow setup!).
   - MIDDLE: Snappy short sentences, funny everyday Israeli analogies, clear mind-blowing explanation, rhythmic tension and comedic outrage.
   - FINAL 5 SECONDS (ENGAGEMENT TRIGGER): End seamlessly with a sharp binary comment debate ("כתבו 1 אם... או 2 אם...") + explicit share/follow nudge ("שלחו לחבר שתמיד נופל בזה ותלחצו עוקב לפני שמחר דוד ויקי שובר עוד מיתוס").
   Pure natural spoken Israeli Hebrew ONLY (never mix in Arabic, Russian, or gibberish words; avoid English letters; no brackets, no stage directions, no emojis, no speaker labels).
4. caption: 2-4 punchy Hebrew lines with an engaging comment prompt + share line ("שלחו לחבר...") + relevant hashtags including #תשאלואתדודויקי #מדע #פסיכולוגיה #עובדות #רילס #הומורישראלי.
5. topic_images: Exactly 5 entries for filenames scene_1.jpg through scene_5.jpg. Each prompt MUST be in English, illustrate the EXACT concrete visual gag/metaphor/example spoken at that beat of the script (literal funny visual storytelling — close-ups, cute metaphors, clear cause-and-effect, POV shots; avoid generic static standing and avoid text/signs), preserve the exact character look ({char_prompt}) when Dod Wiki appears, and end with: "Vertical 9:16 composition, vibrant stylized 3D cartoon, NO text, NO letters, NO numbers, NO watermarks anywhere in the image."
6. cuts: 20 to 26 rapid punchy cuts alternating cleanly between:
   - Talking cartoon poses with crisp pixel-locked sprite lip-sync & blinks (pose_angry.jpg, pose_shocked.jpg, pose_facepalm.jpg, pose_host.jpg — emphasize pose_angry.jpg, pose_shocked.jpg, and pose_facepalm.jpg for exaggerated comedic energy!)
   - All 5 custom comic scenes (scene_1.jpg .. scene_5.jpg — every scene_1..scene_5 must appear at least once!)
   - Optional calm reaction pose_smug.jpg for closing beat.
   (Do NOT include loop_*.mp4 entries.)
   WORD-TO-IMAGE SYNC RULE (CRITICAL): Every cut for scene_1..scene_5 AND the closing pose_smug/CTA cut MUST set `anchor_phrase` to 2-4 exact consecutive Hebrew words copied VERBATIM from `script` where that exact scene/punchline is spoken (in strict chronological order from start to end of `script`!), so the visual snaps on screen at the EXACT millisecond that phrase is spoken. Intermediate filler reaction cuts leave `anchor_phrase` as "".
   OPENING PACING RULE: Cuts #1, #2, and #3 MUST be rapid-fire cuts (weight 0.55-0.75) starting on pose_shocked.jpg or pose_angry.jpg with motion zoom_in and sfx pop, moving straight into scene_1.jpg with sfx whoosh so the first 5 seconds explode with energy. Keep remaining cuts fast too (weights 0.65 to 1.15). Never put two identical image_keys back-to-back. Vary motion across zoom_in, zoom_out, pan_right, pan_left, shake_angry, and use sfx ("whoosh", "pop", "ding", "boom") on hooks, scene reveals, and punchlines.
"""
        schema = EpisodeDraft.model_json_schema()

    model_name = config.get("autopilot_script_model", "gemini-4-hydrogen")
    last_err: Exception | None = None
    validated_payload: dict | None = None
    for attempt in range(1, 4):
        interaction = client.interactions.create(
            model=model_name,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
        )
        if not interaction.output_text:
            last_err = RuntimeError(f"Gemini returned empty text from {model_name} (attempt {attempt})")
            continue
        try:
            if ep_format == "dialogue" and config.get("asker_voice_id"):
                cand = DialogueEpisodeDraft.model_validate_json(interaction.output_text)
                turns = _clean_dialogue_turns(cand.dialogue_turns)
                if len(turns) < 4:
                    raise ValueError(f"Too few dialogue turns ({len(turns)}); need at least 4")
                if turns[0]["speaker"] != "asker":
                    raise ValueError("Dialogue must start with speaker='asker'")
                if turns[-1]["speaker"] != "dod_wiki":
                    raise ValueError("Dialogue must close with speaker='dod_wiki'")
                full_script = " ".join(t["text"] for t in turns)
                for field_name, val in (
                    ("topic", cand.topic),
                    ("hook_title", cand.hook_title),
                    ("script", full_script),
                    ("caption", cand.caption),
                ):
                    if re.search(r"[\u0600-\u06FF\u0400-\u04FF\u4E00-\u9FFF]", val):
                        raise ValueError(f"Unexpected non-Hebrew script character in {field_name}: {val!r}")
                    if not re.search(r"[\u0590-\u05FF]", val):
                        raise ValueError(f"Missing Hebrew text in {field_name}: {val!r}")
                word_count = len(full_script.split())
                if word_count < 145 or word_count > 235:
                    raise ValueError(f"Dialogue word count {word_count} outside safe range [145, 235]")
                seen_scenes = {item.filename for item in cand.topic_images}
                if seen_scenes != set(SCENE_FILES):
                    raise ValueError(f"topic_images missing scenes: {set(SCENE_FILES) - seen_scenes}")
                if len(cand.cuts) < 12:
                    raise ValueError(f"Too few cuts ({len(cand.cuts)}); need at least 12")
                prompts_by_file = {item.filename: item.prompt for item in cand.topic_images}
                topic_images = [
                    {"path": f"episodes/{slug}/{fname}", "prompt": prompts_by_file[fname]}
                    for fname in SCENE_FILES
                ]
                cuts = _build_validated_dialogue_cuts(cand.cuts, turns, slug)
                validated_payload = {
                    "episode_number": ep_num,
                    "slug": slug,
                    "mode": "image_animated",
                    "format": "dialogue",
                    "trend_source": cand.trend_source.strip(),
                    "topic": cand.topic.strip(),
                    "hook_title": cand.hook_title.strip(),
                    "speed_factor": 1.06,
                    "min_duration_s": 61.5,
                    "audio_delay_s": 0.14,
                    "tail_s": 0.65,
                    "dialogue_turns": turns,
                    "script": full_script,
                    "caption": cand.caption.strip(),
                    "topic_images": topic_images,
                    "cuts": cuts,
                }
            else:
                candidate = EpisodeDraft.model_validate_json(interaction.output_text)
                for field_name, val in (
                    ("topic", candidate.topic),
                    ("hook_title", candidate.hook_title),
                    ("script", candidate.script),
                    ("caption", candidate.caption),
                ):
                    if re.search(r"[\u0600-\u06FF\u0400-\u04FF\u4E00-\u9FFF]", val):
                        raise ValueError(f"Unexpected non-Hebrew script character in {field_name}: {val!r}")
                    if not re.search(r"[\u0590-\u05FF]", val):
                        raise ValueError(f"Missing Hebrew text in {field_name}: {val!r}")
                word_count = len(candidate.script.split())
                if word_count < 145 or word_count > 235:
                    raise ValueError(f"Script word count {word_count} outside safe range [145, 235]")
                seen_scenes = {item.filename for item in candidate.topic_images}
                if seen_scenes != set(SCENE_FILES):
                    raise ValueError(f"topic_images missing scenes: {set(SCENE_FILES) - seen_scenes}")
                if len(candidate.cuts) < 14:
                    raise ValueError(f"Too few cuts ({len(candidate.cuts)}); need at least 14")
                prompts_by_file = {item.filename: item.prompt for item in candidate.topic_images}
                topic_images = [
                    {"path": f"episodes/{slug}/{fname}", "prompt": prompts_by_file[fname]}
                    for fname in SCENE_FILES
                ]
                cuts = []
                for c in candidate.cuts:
                    cut_entry = {
                        "image": resolve_image_path(slug, c.image_key),
                        "motion": c.motion,
                        "weight": round(max(0.5, min(1.6, float(c.weight))), 2),
                    }
                    if c.sfx:
                        cut_entry["sfx"] = c.sfx
                    if c.anchor_phrase and c.anchor_phrase.strip():
                        cut_entry["anchor_phrase"] = c.anchor_phrase.strip()
                    cuts.append(cut_entry)
                validated_payload = {
                    "episode_number": ep_num,
                    "slug": slug,
                    "mode": "image_animated",
                    "format": "monologue",
                    "trend_source": candidate.trend_source.strip(),
                    "topic": candidate.topic.strip(),
                    "hook_title": candidate.hook_title.strip(),
                    "speed_factor": 1.06,
                    "min_duration_s": 61.5,
                    "audio_delay_s": 0.14,
                    "tail_s": 0.65,
                    "script": candidate.script.strip(),
                    "caption": candidate.caption.strip(),
                    "topic_images": topic_images,
                    "cuts": cuts,
                }
            break
        except Exception as exc:
            last_err = exc
    if validated_payload is None:
        raise RuntimeError(f"Failed to generate valid Hebrew episode after 3 attempts: {last_err}")

    return validated_payload


def trigger_zapier_webhook(webhook_url: str, payload: dict) -> dict:
    resp = requests.post(webhook_url, json=payload, timeout=30)
    if not resp.ok:
        raise RuntimeError(f"Zapier webhook failed ({resp.status_code}): {resp.text[:500]}")
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text}


def cleanup_heavy_media(ep_dir: Path) -> list[str]:
    removed = []
    for pattern in ("*.mp4", "*.webm", "*.wav", "*.jpg", "*.png"):
        for f in ep_dir.glob(pattern):
            f.unlink()
            removed.append(f.name)
    hf_dir = ep_dir / "hf_overlay"
    if hf_dir.exists():
        shutil.rmtree(hf_dir, ignore_errors=True)
        removed.append("hf_overlay/")
    return removed


def resolve_webhook_url(config: dict, *, required: bool = False) -> str | None:
    """Resolve an optional legacy Zapier Catch Hook URL from env, Windows User registry, or local config."""
    url = os.environ.get("ZAPIER_DOD_WIKI_WEBHOOK_URL") or config.get("zapier_publish_webhook_url")
    if url:
        return url
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                val, _ = winreg.QueryValueEx(k, "ZAPIER_DOD_WIKI_WEBHOOK_URL")
                if val:
                    os.environ["ZAPIER_DOD_WIKI_WEBHOOK_URL"] = val
                    return val
        except OSError:
            pass
    if required:
        raise RuntimeError("ZAPIER_DOD_WIKI_WEBHOOK_URL environment variable is not set.")
    return None


def wait_for_internet(
    hosts: tuple[str, ...] = ("api.cloudinary.com", "api.buffer.com", "generativelanguage.googleapis.com"),
    timeout_s: float = 150.0,
    logger: logging.Logger | None = None,
) -> bool:
    """Wait for DNS / network readiness when a laptop wakes from sleep or boots after 09:00."""
    deadline = time.monotonic() + timeout_s
    attempt = 0
    while True:
        attempt += 1
        try:
            for host in hosts:
                socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            return True
        except OSError as exc:
            if time.monotonic() >= deadline:
                if logger:
                    logger.warning("Network readiness timed out after %.0fs: %s", timeout_s, exc)
                return False
            if logger and attempt in (1, 6, 12):
                logger.info("Waiting for Wi-Fi / DNS connectivity (%s)...", exc)
            time.sleep(5)


def write_status_report(status: str, details: list[str]) -> None:
    report_path = PROJECT_ROOT / "episodes" / "latest_status.md"
    now_str = datetime.now(ZoneInfo("Asia/Jerusalem")).strftime("%Y-%m-%d %H:%M:%S %Z")
    body = f"# Dod Wiki Autopilot — {status}\n\n- **Updated:** `{now_str}`\n" + "\n".join(
        f"- {line}" for line in details
    ) + "\n"
    report_path.write_text(body, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily automated Dod Wiki Reel producer & publisher.")
    parser.add_argument("--dry-run", action="store_true", help="Verify pipeline and webhook dry_run without publishing.")
    parser.add_argument("--skip-media", action="store_true", help="With --dry-run, skip TTS/image/FFmpeg/Cloudinary.")
    parser.add_argument("--force", action="store_true", help="Run even if an episode was already published today.")
    parser.add_argument("--topic", default=None, help="Optional explicit Hebrew topic/angle for this episode.")
    parser.add_argument(
        "--format",
        choices=["auto", "dialogue", "monologue"],
        default="auto",
        help="Episode speech format ('auto' picks 2-character dialogue when asker_voice_id is configured).",
    )
    parser.add_argument("--no-trends", action="store_true", help="Skip morning Israeli trend RSS fetch.")
    args = parser.parse_args()

    if args.skip_media and not args.dry_run:
        parser.error("--skip-media can only be used together with --dry-run.")

    logger = setup_logging()
    lock_path = PROJECT_ROOT / "episodes" / ".autopilot.lock"
    if lock_path.exists():
        age_s = datetime.now().timestamp() - lock_path.stat().st_mtime
        if age_s < 7200:
            logger.warning("Existing lock file found at %s (age %.0fs); refusing concurrent run.", lock_path, age_s)
            return 1
        logger.warning("Removing stale lock file at %s (age %.0fs).", lock_path, age_s)
        lock_path.unlink()

    lock_path.write_text(str(datetime.now(ZoneInfo("Asia/Jerusalem")).isoformat()), encoding="utf-8")
    try:
        config = load_config()
        webhook_url = resolve_webhook_url(config, required=False)

        today_il = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
        ledger = load_ledger()

        if not args.dry_run and not args.force:
            already = [
                ep for ep in (ledger.get("episodes") or [])
                if ep.get("published") and ep.get("published_date") == today_il
            ]
            if already:
                slug_done = already[-1].get("slug")
                logger.info("Episode %s already published for %s; skipping.", slug_done, today_il)
                return 0

        wait_for_internet(logger=logger)

        ep_num, slug = next_episode_info(ledger)
        ep_dir = PROJECT_ROOT / "episodes" / slug
        ep_dir.mkdir(parents=True, exist_ok=True)
        ep_json_path = ep_dir / "episode.json"
        final_mp4 = ep_dir / "final_reel.mp4"

        ep_format = args.format
        if ep_format == "auto":
            ep_format = "dialogue" if config.get("asker_voice_id") else "monologue"

        resumed_rendered = (
            not args.dry_run
            and not args.force
            and not args.topic
            and ep_json_path.exists()
            and final_mp4.exists()
            and final_mp4.stat().st_size > 1_000_000
        )

        if resumed_rendered:
            episode = json.loads(ep_json_path.read_text(encoding="utf-8"))
            logger.info(
                "Resuming already-rendered %s (%d bytes, skipping duplicate Gemini generation & render)",
                slug,
                final_mp4.stat().st_size,
            )
        else:
            trends_brief = None
            if not args.no_trends and not args.topic:
                try:
                    trends_brief = fetch_safe_daily_trends()
                    save_trends_cache(PROJECT_ROOT / "episodes" / "latest_trends.json", trends_brief)
                    logger.info(
                        "Fetched daily IL trends (%d items from %s)",
                        len(trends_brief.get("items") or []),
                        ", ".join(trends_brief.get("sources_ok") or []),
                    )
                except Exception as tr_exc:
                    logger.warning("Trend fetcher failed (non-fatal): %s", tr_exc)

            learning_brief = None
            try:
                learning_brief = build_learning_brief(config, ledger, refresh_live=True, persist=True)
                logger.info(
                    "Analytics optimizer brief ready (%d episodes analyzed; YT refreshed=%s)",
                    learning_brief.get("episodes_analyzed", 0),
                    learning_brief.get("youtube_feed_refreshed", []),
                )
            except Exception as lr_exc:
                logger.warning("Analytics optimizer failed (non-fatal): %s", lr_exc)

            logger.info("Starting %s (episode #%d, format=%s, dry_run=%s)", slug, ep_num, ep_format, args.dry_run)
            episode = generate_episode_json(
                config,
                ledger,
                ep_num,
                slug,
                forced_topic=args.topic,
                ep_format=ep_format,
                trends_brief=trends_brief,
                learning_brief=learning_brief,
            )
            ep_json_path.write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")
            logger.info(
                "Generated %s (%s, trend=%r): topic=%r | hook=%r",
                ep_json_path.name,
                episode.get("format"),
                episode.get("trend_source"),
                episode["topic"],
                episode["hook_title"],
            )

            if args.dry_run and args.skip_media:
                if config.get("buffer_organization_id"):
                    dry_res = verify_buffer_channels(config)
                    logger.info("Dry-run Buffer channels OK: %s", dry_res)
                    dry_label = "Buffer channels verified"
                elif webhook_url:
                    dry_res = trigger_zapier_webhook(
                        webhook_url,
                        {"dry_run": True, "episode_slug": slug, "episode_number": ep_num},
                    )
                    logger.info("Dry-run webhook OK: %s", dry_res)
                    dry_label = "Zapier webhook dry-run response"
                else:
                    raise RuntimeError("Neither Buffer channels nor ZAPIER_DOD_WIKI_WEBHOOK_URL are configured.")
                write_status_report(
                    "DRY-RUN OK",
                    [
                        f"Episode draft: `{slug}` — {episode['topic']}",
                        f"Hook: {episode['hook_title']}",
                        f"{dry_label}: `{json.dumps(dry_res, ensure_ascii=False)}`",
                    ],
                )
                return 0

            produce_script = SCRIPT_DIR / "produce_episode.py"
            logger.info("Running produce_episode.py for %s...", slug)
            py_cli = Path(sys.executable).with_name("python.exe")
            py_bin = str(py_cli) if py_cli.exists() else sys.executable
            run_kwargs = {
                "cwd": str(PROJECT_ROOT),
                "capture_output": True,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
            }
            if sys.platform == "win32":
                run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.run(
                [py_bin, str(produce_script), "--episode-dir", str(ep_dir)],
                **run_kwargs,
            )
            if proc.stdout:
                logger.info("produce_episode stdout:\n%s", proc.stdout.strip())
            if proc.returncode != 0:
                raise RuntimeError(f"produce_episode.py failed ({proc.returncode}):\n{proc.stderr[-1500:]}")

        _, ffprobe_bin = find_ffmpeg_tools()
        duration_s = round(get_media_duration(ffprobe_bin, final_mp4), 2)

        if args.dry_run:
            if config.get("buffer_organization_id"):
                dry_res = verify_buffer_channels(config)
                logger.info("Dry-run rendered %s (%.2fs) & Buffer channels OK: %s", final_mp4, duration_s, dry_res)
                dry_label = "Buffer channels verified"
            elif webhook_url:
                dry_res = trigger_zapier_webhook(
                    webhook_url,
                    {"dry_run": True, "episode_slug": slug, "episode_number": ep_num},
                )
                logger.info("Dry-run rendered %s (%.2fs) & webhook OK: %s", final_mp4, duration_s, dry_res)
                dry_label = "Zapier webhook dry-run"
            else:
                raise RuntimeError("Neither Buffer channels nor ZAPIER_DOD_WIKI_WEBHOOK_URL are configured.")
            write_status_report(
                "DRY-RUN RENDERED",
                [
                    f"Episode: `{slug}` ({duration_s:.2f}s) — {episode['topic']}",
                    f"Local MP4: `{final_mp4}`",
                    f"{dry_label}: `{json.dumps(dry_res, ensure_ascii=False)}`",
                ],
            )
            return 0

        wait_for_internet(hosts=("api.cloudinary.com", "api.buffer.com"), timeout_s=120.0, logger=logger)

        cloud_json_path = ep_dir / "cloudinary.json"
        cloud_res = None
        if cloud_json_path.exists():
            try:
                cached = json.loads(cloud_json_path.read_text(encoding="utf-8"))
                if cached.get("secure_url"):
                    cloud_res = cached
                    logger.info("Reusing existing Cloudinary upload: %s", cached["secure_url"])
            except Exception:
                cloud_res = None

        if cloud_res is None:
            logger.info("Uploading %s to Cloudinary...", final_mp4.name)
            cloud_res = upload_video(
                final_mp4,
                config["cloudinary_cloud_name"],
                config["cloudinary_upload_preset"],
            )
            cloud_json_path.write_text(json.dumps(cloud_res, ensure_ascii=False, indent=2), encoding="utf-8")
        secure_url = cloud_res["secure_url"]
        logger.info("Uploaded to Cloudinary: %s", secure_url)

        yt_res = None
        tt_res = None
        ig_res = None
        org_id = config.get("buffer_organization_id")
        yt_ch = config.get("buffer_youtube_channel_id")
        tt_ch = config.get("buffer_tiktok_channel_id")
        ig_ch = config.get("buffer_instagram_channel_id")
        if org_id and (yt_ch or tt_ch or ig_ch):
            try:
                buffer_key = resolve_buffer_api_key()
                logger.info("Uploading %s once to Buffer for YouTube/TikTok/Instagram...", final_mp4.name)
                shared_asset = upload_video_to_buffer(final_mp4, org_id, buffer_key)
                shared_asset_id = str(shared_asset["id"])
            except Exception as buf_exc:
                buffer_key = None
                shared_asset_id = None
                logger.warning("Buffer TUS video upload failed: %s", buf_exc)

            if shared_asset_id and buffer_key:
                if ig_ch:
                    try:
                        logger.info("Publishing %s to Instagram Reels via Buffer...", final_mp4.name)
                        ig_res = publish_instagram_reel(
                            None,
                            ig_ch,
                            org_id,
                            episode["caption"],
                            api_key=buffer_key,
                            asset_id=shared_asset_id,
                        )
                        logger.info("Published to Instagram Reels via Buffer: %s", ig_res)
                    except Exception as ig_exc:
                        logger.warning("Buffer Instagram publish failed: %s", ig_exc)

                if yt_ch:
                    try:
                        yt_title = build_youtube_short_title(
                            episode.get("hook_title"), episode.get("topic"), episode["caption"]
                        )
                        yt_desc = build_youtube_short_description(episode["caption"])
                        logger.info("Publishing %s to YouTube Shorts via Buffer...", final_mp4.name)
                        yt_res = publish_youtube_short(
                            None,
                            yt_ch,
                            org_id,
                            yt_title,
                            yt_desc,
                            api_key=buffer_key,
                            asset_id=shared_asset_id,
                        )
                        logger.info("Published to YouTube Shorts via Buffer: %s", yt_res)
                    except Exception as yt_exc:
                        logger.warning("Buffer YouTube upload failed: %s", yt_exc)

                if tt_ch:
                    try:
                        tt_caption = build_tiktok_caption(episode["caption"])
                        logger.info("Publishing %s to TikTok via Buffer...", final_mp4.name)
                        tt_res = publish_tiktok_video(
                            None,
                            tt_ch,
                            org_id,
                            tt_caption,
                            api_key=buffer_key,
                            asset_id=shared_asset_id,
                        )
                        logger.info("Published to TikTok via Buffer: %s", tt_res)
                    except Exception as tt_exc:
                        logger.warning("Buffer TikTok publish failed (non-fatal): %s", tt_exc)

        has_yt_handled = bool(yt_res and yt_res.get("ok"))
        has_yt_live = bool(yt_res and yt_res.get("youtube_video_id"))
        has_tt = bool(tt_res and tt_res.get("ok"))
        has_ig = bool(ig_res and (ig_res.get("ok") or ig_res.get("status") in ("sent", "scheduled", "sending")))

        wh_res = None
        if not has_ig:
            if not webhook_url:
                raise RuntimeError("Instagram publish via Buffer did not succeed and no ZAPIER_DOD_WIKI_WEBHOOK_URL fallback is configured.")
            wh_payload = {
                "video_url": secure_url,
                "caption": episode["caption"],
                "episode_slug": slug,
                "episode_number": ep_num,
                "topic": episode["topic"],
                "hook_title": episode["hook_title"],
                "skip_youtube": has_yt_handled,
            }
            if has_yt_live:
                wh_payload["youtube_video_id"] = yt_res["youtube_video_id"]
                if yt_res.get("youtube_url"):
                    wh_payload["youtube_url"] = yt_res["youtube_url"]

            wh_res = trigger_zapier_webhook(webhook_url, wh_payload)
            logger.info("Triggered Zapier fallback publisher webhook: %s", wh_res)
        else:
            logger.info("Published via Buffer (YouTube/TikTok/Instagram) — skipping Zapier (0 Zapier tasks used).")

        entry = {
            "episode_number": ep_num,
            "slug": slug,
            "mode": episode["mode"],
            "format": episode.get("format", "monologue"),
            "trend_source": episode.get("trend_source", ""),
            "topic": episode["topic"],
            "hook_title": episode["hook_title"],
            "duration_seconds": duration_s,
            "output_mp4": f"episodes/{slug}/final_reel.mp4",
            "cloudinary_url": secure_url,
            "published_date": today_il,
            "published_at": datetime.now(timezone.utc).isoformat(),
            "status": "published" if has_ig else "published_via_zapier",
            "published": True,
        }
        if wh_res:
            entry["zapier_request_id"] = wh_res.get("request_id") or wh_res.get("id")
        if has_ig:
            entry["instagram_buffer_post_id"] = ig_res.get("buffer_post_id")
            if ig_res.get("permalink"):
                entry["permalink"] = ig_res["permalink"]
        if has_yt_handled:
            if yt_res.get("youtube_video_id"):
                entry["youtube_video_id"] = yt_res["youtube_video_id"]
            if yt_res.get("youtube_url"):
                entry["youtube_url"] = yt_res["youtube_url"]
            if yt_res.get("buffer_post_id"):
                entry["buffer_post_id"] = yt_res["buffer_post_id"]
            if yt_res.get("due_at") and yt_res.get("status") == "scheduled":
                entry["youtube_scheduled_at"] = yt_res["due_at"]
        if has_tt:
            entry["tiktok_buffer_post_id"] = tt_res.get("buffer_post_id")
            if tt_res.get("tiktok_url"):
                entry["tiktok_url"] = tt_res["tiktok_url"]
        episodes = ledger.setdefault("episodes", [])
        existing_idx = next((i for i, x in enumerate(episodes) if x.get("slug") == slug), None)
        if existing_idx is not None:
            episodes[existing_idx] = entry
        else:
            episodes.append(entry)
        save_ledger(ledger)

        removed = cleanup_heavy_media(ep_dir)
        logger.info("Cleaned heavy local files: %s", removed)

        sync_note = "not attempted"
        try:
            sync_res = sync_all(create_snapshot=True)
            sync_note = json.dumps(sync_res, ensure_ascii=False)
            logger.info("Synced episode to Firestore dashboard: %s", sync_note)
        except Exception as sync_exc:
            sync_note = f"non-fatal error: {sync_exc}"
            logger.warning("Firestore dashboard sync failed (non-fatal): %s", sync_exc)

        write_status_report(
            "PUBLISHED VIA BUFFER" if not wh_res else "PUBLISHED VIA ZAPIER FALLBACK",
            [
                f"Episode: `{slug}` (#{ep_num}, {duration_s:.2f}s)",
                f"Topic: {episode['topic']}",
                f"Hook: {episode['hook_title']}",
                f"Cloudinary URL: {secure_url}",
                *(
                    [f"Instagram Reels (via Buffer): {ig_res.get('permalink') or ig_res.get('buffer_post_id')}"]
                    if has_ig
                    else ["Instagram Reels: queued via Zapier fallback"]
                ),
                *(
                    [f"YouTube Shorts URL (via Buffer): {yt_res.get('youtube_url')}"]
                    if has_yt_live and yt_res.get("youtube_url")
                    else [f"YouTube Shorts scheduled in Buffer for {yt_res.get('due_at')}"]
                    if has_yt_handled
                    else ["YouTube Shorts: queued via Zapier fallback" if wh_res else "YouTube Shorts: skipped/failed"]
                ),
                *(
                    [f"TikTok (via Buffer): {tt_res.get('tiktok_url') or tt_res.get('buffer_post_id')}"]
                    if has_tt
                    else []
                ),
                *(
                    [f"Zapier fallback webhook response: `{json.dumps(wh_res, ensure_ascii=False)}`"]
                    if wh_res
                    else ["Zapier: skipped (0 Zapier tasks used)"]
                ),
                f"Dashboard sync: `{sync_note}`",
            ],
        )
        return 0
    except Exception as exc:
        logger.exception("Autopilot run failed: %s", exc)
        write_status_report("FAILED", [f"Error: `{exc}`", "Check `episodes/autopilot.log` for details."])
        return 1
    finally:
        if lock_path.exists():
            lock_path.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
