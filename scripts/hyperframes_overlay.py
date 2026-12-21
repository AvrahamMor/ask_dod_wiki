#!/usr/bin/env python3
"""
HyperFrames ($0 open-source HTML5 + GSAP + Canvas) transparent VP9 alpha overlay generator
for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

Generates crisp RTL Hebrew kinetic typography (Heebo/Rubik), continuous Canvas energy particles
& speed-lines, timed floating proof/stat/myth cards, emoji bursts, top hook banner, and final poll CTA.
Zero runtime external network calls: bundles fonts and GSAP from local repo / installed HyperFrames.
"""

from __future__ import annotations

import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_W = 720
OUT_H = 1280
FPS = 30


def find_hyperframes_cli() -> str:
    """Locate hyperframes CLI reliably across shells and Windows Task Scheduler."""
    found = shutil.which("hyperframes.cmd") or shutil.which("hyperframes")
    if found:
        return found
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("APPDATA", "")) / "npm" / "hyperframes.cmd",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "hyperframes.cmd",
        ]
        for cand in candidates:
            if cand.exists():
                return str(cand)
    raise RuntimeError("hyperframes CLI not found. Run `npm install -g hyperframes` first.")


def find_local_gsap_js() -> Path:
    """Locate bundled gsap.min.js inside installed HyperFrames package (offline-safe)."""
    roots = []
    if sys.platform == "win32":
        roots.append(Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "hyperframes")
        roots.extend(
            (Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache" / "_npx").glob("*/node_modules/hyperframes")
        )
    else:
        roots.append(Path("/usr/local/lib/node_modules/hyperframes"))
        roots.append(Path.home() / ".npm-global" / "lib" / "node_modules" / "hyperframes")

    for r in roots:
        for ver in ("gsap@3.15.0", "gsap@3.14.2"):
            p = r / "dist" / "vendor" / "npm" / ver / "dist" / "gsap.min.js"
            if p.exists():
                return p
        matches = list(r.glob("dist/vendor/npm/gsap@*/dist/gsap.min.js"))
        if matches:
            return matches[0]
    raise FileNotFoundError("Could not find bundled gsap.min.js inside HyperFrames installation.")


def _norm_he(token: str) -> str:
    return re.sub(r"[^\w\u0590-\u05FF]", "", token).strip()


def _find_phrase_time(
    phrase: str,
    aligned_words: list[dict[str, Any]],
    speed_factor: float,
    audio_delay_s: float,
    search_from_s: float = 0.0,
) -> float | None:
    """Locate exact spoken timestamp (in final video seconds) of an anchor_phrase in aligned_words."""
    if not phrase or not aligned_words:
        return None
    target_tokens = [_norm_he(t) for t in phrase.split() if _norm_he(t)]
    if not target_tokens:
        return None

    word_norms = [_norm_he(w.get("text", "")) for w in aligned_words]
    n = len(target_tokens)
    best_t: float | None = None
    best_score = 0.0

    for i in range(len(aligned_words)):
        t_i = (float(aligned_words[i]["start"]) / max(0.25, speed_factor)) + audio_delay_s
        if t_i < search_from_s:
            continue
        window = word_norms[i : i + n + 2]
        hits = 0
        for tt in target_tokens:
            if any(tt == wn or (len(tt) >= 3 and tt in wn) or (len(wn) >= 3 and wn in tt) for wn in window):
                hits += 1
        score = hits / float(n)
        if score > best_score and score >= 0.55:
            best_score = score
            best_t = t_i
            if score >= 0.99:
                return best_t
    return best_t


def _build_default_cards(
    episode: dict[str, Any],
    aligned_words: list[dict[str, Any]],
    total_dur: float,
) -> list[dict[str, Any]]:
    """Fallback auto-generated kinetic cards when episode.json has no explicit motion_cards."""
    script = episode.get("script", "")
    cards: list[dict[str, Any]] = []

    # Look for numeric percentages or interesting quantities
    num_match = re.search(r"(\d+\s*%|\b\d{2,4}\b|פי\s*\d+)", script)
    if num_match:
        idx = num_match.start()
        snippet = script[max(0, idx - 18) : idx + 22].strip()
        phrase = " ".join(snippet.split()[:4])
        cards.append(
            {
                "visual_type": "stat_bar",
                "emoji": "📊",
                "badge": num_match.group(1),
                "headline": "הנתון המפתיע!",
                "anchor_phrase": phrase,
            }
        )

    cards.append(
        {
            "visual_type": "myth_stamp",
            "emoji": "❌",
            "badge": "מיתוס!",
            "headline": "אל תאמינו לזה",
            "anchor_phrase": "",
            "fallback_ratio": 0.28,
        }
    )
    cards.append(
        {
            "visual_type": "emoji_burst",
            "emoji": "🤯🔥⚡💥",
            "badge": "",
            "headline": "",
            "anchor_phrase": "",
            "fallback_ratio": 0.48,
        }
    )
    cards.append(
        {
            "visual_type": "brain_tip",
            "emoji": "🧠",
            "badge": "האמת המדעית",
            "headline": "הטריק של המוח",
            "anchor_phrase": "",
            "fallback_ratio": 0.68,
        }
    )
    return cards


def resolve_motion_cards(
    episode: dict[str, Any],
    aligned_words: list[dict[str, Any]],
    speed_factor: float,
    audio_delay_s: float,
    total_dur: float,
) -> list[dict[str, Any]]:
    """
    Resolve timing slots [start_s, duration_s] cleanly for every motion card without collisions.
    Also fills long quiet gaps (>6.5s) with lightweight kinetic micro-badges/emoji bursts.
    """
    raw_cards = list(episode.get("motion_cards") or _build_default_cards(episode, aligned_words, total_dur))
    cta_start = max(6.0, total_dur - 5.4) if total_dur > 11.0 else total_dur

    resolved: list[dict[str, Any]] = []
    min_top_card_t = 4.5 if total_dur > 12.0 else 1.2
    last_card_end = 0.0
    last_burst_end = 0.0

    for idx, raw in enumerate(raw_cards):
        vtype = str(raw.get("visual_type") or "brain_tip").strip().lower()
        if vtype == "poll_cta":
            continue
        emoji = str(raw.get("emoji") or "🔥").strip()
        badge = str(raw.get("badge") or "").strip()
        headline = str(raw.get("headline") or "").strip()
        anchor = str(raw.get("anchor_phrase") or "").strip()

        found_t = _find_phrase_time(anchor, aligned_words, speed_factor, audio_delay_s, search_from_s=1.0)
        if found_t is None:
            ratio = float(raw.get("fallback_ratio") or (0.14 + 0.13 * idx))
            found_t = max(1.6, min(cta_start - 2.2, total_dur * ratio))

        dur = 1.65 if vtype == "emoji_burst" else 3.0
        if vtype == "emoji_burst":
            start_s = max(1.4, last_burst_end + 0.35, found_t - 0.15)
            if start_s + dur > cta_start - 0.25:
                continue
            last_burst_end = start_s + dur
        else:
            start_s = max(min_top_card_t, last_card_end + 0.45, found_t - 0.25)
            if start_s + dur > cta_start - 0.35:
                continue
            last_card_end = start_s + dur

        resolved.append(
            {
                "id": f"card_{len(resolved)}",
                "visual_type": vtype,
                "emoji": emoji,
                "badge": badge,
                "headline": headline,
                "start_s": round(start_s, 3),
                "duration_s": round(dur, 3),
            }
        )

    # Ensure extra visual bursts appear inside long quiet gaps (>= 6.5s between cards)
    burst_presets = [
        ("🤯🔥⚡💥", ""),
        ("👀🚨💡✨", ""),
        ("🔥😱💥⚡", ""),
    ]
    non_burst_starts = sorted(c["start_s"] for c in resolved)
    cursor = min_top_card_t + 1.0
    bi = 0
    while cursor + 1.8 < cta_start - 0.5 and bi < 3:
        too_close = any(abs(cursor - s) < 3.6 for s in non_burst_starts)
        too_close_burst = any(abs(cursor - c["start_s"]) < 4.5 for c in resolved if c["visual_type"] == "emoji_burst")
        if not too_close and not too_close_burst:
            em, _ = burst_presets[bi % len(burst_presets)]
            resolved.append(
                {
                    "id": f"card_{len(resolved)}",
                    "visual_type": "emoji_burst",
                    "emoji": em,
                    "badge": "",
                    "headline": "",
                    "start_s": round(cursor, 3),
                    "duration_s": 1.6,
                }
            )
            non_burst_starts.append(cursor)
            bi += 1
        cursor += 4.2

    resolved.sort(key=lambda c: c["start_s"])
    for ni, c in enumerate(resolved):
        c["id"] = f"card_{ni}"
    return resolved


def build_caption_chunks(
    aligned_words: list[dict[str, Any]],
    total_dur: float,
    audio_delay_s: float,
    speed_factor: float,
) -> list[dict[str, Any]]:
    """Build tight 1-2 word RTL Hebrew caption chunks with per-word highlight intervals."""
    scaled = [
        {
            "text": str(w["text"]),
            "start": max(0.05, (float(w["start"]) / max(0.25, speed_factor)) + audio_delay_s),
            "end": max(0.12, (float(w["end"]) / max(0.25, speed_factor)) + audio_delay_s),
        }
        for w in aligned_words
        if str(w.get("text", "")).strip()
    ]

    raw_chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in scaled:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            ends_punct = cur[-1]["text"][-1] in ".?!,"
            total_chars = sum(len(x["text"]) for x in cur) + len(w["text"])
            if len(cur) >= 2 or ends_punct or gap > 0.24 or total_chars > 14:
                raw_chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        raw_chunks.append(cur)

    chunks: list[dict[str, Any]] = []
    for idx, ch in enumerate(raw_chunks):
        start_s = max(0.08, ch[0]["start"] - 0.04)
        end_s = ch[-1]["end"] + 0.14
        if idx + 1 < len(raw_chunks):
            next_start = raw_chunks[idx + 1][0]["start"] - 0.04
            end_s = min(end_s, max(start_s + 0.14, next_start - 0.02))
        end_s = min(end_s, total_dur - 0.05)
        if end_s <= start_s + 0.08:
            continue
        chunks.append(
            {
                "id": f"cap_{idx}",
                "start_s": round(start_s, 3),
                "end_s": round(end_s, 3),
                "duration_s": round(end_s - start_s, 3),
                "words": [
                    {
                        "id": f"cap_{idx}_w{wi}",
                        "text": w["text"],
                        "start_s": round(max(start_s, w["start"]), 3),
                        "end_s": round(min(end_s, max(w["start"] + 0.08, w["end"])), 3),
                        "is_num": bool(re.search(r"[\d%]", w["text"])),
                    }
                    for wi, w in enumerate(ch)
                ],
            }
        )
    return chunks


def _extract_impact_times(cuts: list[dict[str, Any]] | None, total_dur: float, cards: list[dict[str, Any]]) -> list[float]:
    """Compute exact seconds of dramatic scene hits for Canvas speed-lines & shockwave rings."""
    times: list[float] = [0.08, 0.75]
    if cuts:
        weights = [
            max(0.2, float(c.get("weight") or ((float(c["end_s"]) - float(c["start_s"])) if "end_s" in c else 1.0)))
            for c in cuts
        ]
        w_sum = sum(weights) or 1.0
        t_cur = 0.0
        for c, w in zip(cuts, weights):
            dur = total_dur * (w / w_sum)
            motion = str(c.get("motion") or "")
            sfx = str(c.get("sfx") or "").lower()
            if sfx in ("boom", "whoosh") or motion == "shake_angry" or "scene_" in str(c.get("image", "")):
                times.append(round(t_cur, 3))
            t_cur += dur
    for card in cards:
        if card["visual_type"] in ("stat_bar", "myth_stamp", "emoji_burst"):
            times.append(round(float(card["start_s"]), 3))
    # Deduplicate nearby triggers (<0.35s)
    dedup: list[float] = []
    for t in sorted(times):
        if not dedup or (t - dedup[-1]) >= 0.35:
            dedup.append(t)
    return dedup


def render_hyperframes_overlay(
    episode: dict[str, Any],
    aligned_words: list[dict[str, Any]],
    total_dur: float,
    audio_delay_s: float,
    speed_factor: float,
    out_webm: Path,
    *,
    work_dir: Path | None = None,
    fps: int = FPS,
    workers: int = 4,
    vp9_cpu_used: int = 6,
    timeout_s: int = 420,
) -> tuple[Path, list[tuple[float, str]]]:
    """
    Build deterministic HyperFrames HTML+GSAP+Canvas composition and render a transparent VP9 WebM overlay.
    Returns (out_webm_path, list_of_sfx_cues_from_cards).
    """
    cli_bin = find_hyperframes_cli()
    gsap_src = find_local_gsap_js()

    comp_dir = (work_dir or (out_webm.parent / "hf_overlay")).resolve()
    assets_fonts = comp_dir / "assets" / "fonts"
    assets_vendor = comp_dir / "assets" / "vendor"
    assets_fonts.mkdir(parents=True, exist_ok=True)
    assets_vendor.mkdir(parents=True, exist_ok=True)

    fonts_root = PROJECT_ROOT / "brand" / "fonts"
    heebo_src = fonts_root / "Heebo-Variable.ttf"
    rubik_src = fonts_root / "Rubik-Variable.ttf"
    if not heebo_src.exists() or not rubik_src.exists():
        raise FileNotFoundError(f"Missing Hebrew fonts in {fonts_root}")

    shutil.copy2(heebo_src, assets_fonts / "Heebo-Variable.ttf")
    shutil.copy2(rubik_src, assets_fonts / "Rubik-Variable.ttf")
    shutil.copy2(gsap_src, assets_vendor / "gsap.min.js")

    cards = resolve_motion_cards(episode, aligned_words, speed_factor, audio_delay_s, total_dur)
    chunks = build_caption_chunks(aligned_words, total_dur, audio_delay_s, speed_factor)
    impacts = _extract_impact_times(episode.get("cuts"), total_dur, cards)

    hook_title = str(episode.get("hook_title") or "תשאלו את דוד ויקי!").strip()
    hook_dur = round(min(4.5, max(2.2, total_dur * 0.4)), 3)
    cta_dur = 5.4 if total_dur > 11.0 else 0.0
    cta_start = round(total_dur - cta_dur, 3) if cta_dur > 0 else 0.0

    # Highlight first spicy word in hook banner if space-separated
    hook_words = hook_title.split()
    if len(hook_words) >= 3:
        hook_html = (
            f'<span class="hk-lead">{html.escape(" ".join(hook_words[:-2]))}</span> '
            f'<span class="hk-hot">{html.escape(" ".join(hook_words[-2:]))}</span>'
        )
    else:
        hook_html = f'<span class="hk-hot">{html.escape(hook_title)}</span>'

    # Render card HTML snippets cleanly
    cards_html_parts: list[str] = []
    sfx_cues: list[tuple[float, str]] = []
    for c in cards:
        cid = c["id"]
        st = c["start_s"]
        du = c["duration_s"]
        vtype = c["visual_type"]
        em = html.escape(c["emoji"])
        bg_txt = html.escape(c["badge"])
        hd_txt = html.escape(c["headline"])

        if vtype == "stat_bar":
            sfx_cues.append((st + 0.05, "ding"))
            cards_html_parts.append(
                f"""
  <div id="{cid}" class="clip layer-full" data-start="{st}" data-duration="{du}" data-track-index="2">
    <div class="motion-card-wrap">
      <div id="{cid}_box" class="stat-card">
        <div class="stat-top">
          <span class="stat-emoji">{em}</span>
          <span class="stat-badge">{bg_txt}</span>
          <span class="stat-title">{hd_txt}</span>
        </div>
        <div class="stat-track"><div id="{cid}_fill" class="stat-fill"></div></div>
      </div>
    </div>
  </div>"""
            )
        elif vtype == "myth_stamp":
            sfx_cues.append((st + 0.05, "boom"))
            cards_html_parts.append(
                f"""
  <div id="{cid}" class="clip layer-full" data-start="{st}" data-duration="{du}" data-track-index="2">
    <div class="stamp-wrap">
      <div id="{cid}_box" class="myth-stamp">
        <span class="stamp-emoji">{em}</span>
        <div class="stamp-texts">
          <div class="stamp-badge">{bg_txt or 'מיתוס!'}</div>
          <div class="stamp-sub">{hd_txt}</div>
        </div>
      </div>
    </div>
  </div>"""
            )
        elif vtype == "emoji_burst":
            sfx_cues.append((st + 0.04, "pop"))
            glyphs = [ch for ch in c["emoji"] if not ch.isspace()][:4] or ["🤯", "🔥", "⚡", "💥"]
            while len(glyphs) < 4:
                glyphs.append(glyphs[0])
            spans = "".join(
                f'<span id="{cid}_e{ei}" class="burst-em">{html.escape(g)}</span>'
                for ei, g in enumerate(glyphs)
            )
            cards_html_parts.append(
                f"""
  <div id="{cid}" class="clip layer-full" data-start="{st}" data-duration="{du}" data-track-index="3" data-layout-allow-overlap>
    <div class="burst-wrap">{spans}</div>
  </div>"""
            )
        else:
            sfx_cues.append((st + 0.05, "pop"))
            cards_html_parts.append(
                f"""
  <div id="{cid}" class="clip layer-full" data-start="{st}" data-duration="{du}" data-track-index="2">
    <div class="motion-card-wrap">
      <div id="{cid}_box" class="tip-card">
        <span class="tip-emoji">{em}</span>
        <div class="tip-texts">
          {f'<span class="tip-kicker">{bg_txt}</span>' if bg_txt else ''}
          <span class="tip-title">{hd_txt}</span>
        </div>
      </div>
    </div>
  </div>"""
            )

    cta_html = ""
    if cta_dur > 0:
        sfx_cues.append((cta_start + 0.1, "ding"))
        cta_html = f"""
  <div id="cta_wrap" class="clip layer-full" data-start="{cta_start}" data-duration="{cta_dur}" data-track-index="4">
    <div id="cta_pos" class="cta-wrap">
      <div id="cta_box" class="cta-card">
        <div id="cta_p1" class="cta-pill pill-one"><span class="cta-num">1</span> בתגובות</div>
        <div class="cta-vs">או</div>
        <div id="cta_p2" class="cta-pill pill-two"><span class="cta-num">2</span> בתגובות</div>
      </div>
      <div id="cta_share" class="cta-share">שלחו לחבר ↗ • שימו עוקב!</div>
    </div>
  </div>"""

    caps_html_parts: list[str] = []
    for ch in chunks:
        words_spans = " ".join(
            f'<span id="{w["id"]}" class="cw{" cw-num" if w["is_num"] else ""}">{html.escape(w["text"])}</span>'
            for w in ch["words"]
        )
        caps_html_parts.append(
            f"""
  <div id="{ch['id']}" class="clip layer-full" data-start="{ch['start_s']}" data-duration="{ch['duration_s']}" data-track-index="5">
    <div class="cap-wrap">
      <div id="{ch['id']}_in" class="cap-box">{words_spans}</div>
    </div>
  </div>"""
        )

    cards_json = json.dumps(cards, ensure_ascii=False)
    chunks_json = json.dumps(chunks, ensure_ascii=False)
    impacts_json = json.dumps(impacts)
    dur_str = f"{total_dur + 0.15:.3f}"

    html_doc = f"""<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<style>
  @font-face {{
    font-family: "HeeboLocal";
    src: url("assets/fonts/Heebo-Variable.ttf") format("truetype");
    font-weight: 100 900;
  }}
  @font-face {{
    font-family: "RubikLocal";
    src: url("assets/fonts/Rubik-Variable.ttf") format("truetype");
    font-weight: 300 900;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {OUT_W}px; height: {OUT_H}px;
    background: transparent; overflow: hidden;
    font-family: "HeeboLocal", "RubikLocal", sans-serif;
  }}
  #root {{
    position: relative; width: {OUT_W}px; height: {OUT_H}px;
    background: transparent; overflow: hidden;
  }}
  .layer-full {{
    position: absolute; inset: 0; pointer-events: none;
  }}
  #fx-canvas {{
    position: absolute; inset: 0; width: {OUT_W}px; height: {OUT_H}px;
    pointer-events: none; z-index: 1;
  }}
  .prog-track {{
    position: absolute; top: 0; left: 0; width: {OUT_W}px; height: 8px;
    background: rgba(255,255,255,0.14); z-index: 20;
  }}
  .prog-bar {{
    position: absolute; top: 0; left: 0; width: {OUT_W}px; height: 8px;
    background: linear-gradient(90deg, #FFD60A, #FF5500, #FF1E56);
    box-shadow: 0 0 14px rgba(255, 214, 10, 0.85);
    transform-origin: left center;
    z-index: 21;
  }}
  .brand-pill {{
    position: absolute; top: 32px; left: 36px; z-index: 18;
    display: inline-flex; align-items: center; gap: 8px;
    padding: 7px 14px; border-radius: 999px;
    background: rgba(11, 15, 28, 0.72);
    border: 1.5px solid rgba(255, 255, 255, 0.22);
    color: #F4F7FF; font-size: 20px; font-weight: 800; direction: ltr;
    box-shadow: 0 6px 18px rgba(0,0,0,0.45);
  }}
  .brand-dot {{
    width: 10px; height: 10px; border-radius: 50%;
    background: #FF3B5C; box-shadow: 0 0 8px #FF3B5C;
  }}
  /* Hook Banner inside safe horizontal band [42..634px] */
  .hook-wrap {{
    position: absolute; top: 96px; left: 36px; right: 92px; z-index: 16;
    display: flex; justify-content: center;
  }}
  .hook-box {{
    position: relative; overflow: hidden;
    padding: 15px 22px; border-radius: 22px;
    background: linear-gradient(135deg, rgba(14, 20, 40, 0.94), rgba(29, 44, 88, 0.92));
    border: 3px solid #FFD60A;
    box-shadow: 0 14px 34px rgba(0,0,0,0.6), 0 0 22px rgba(255,214,10,0.3);
    text-align: center; font-size: 37px; line-height: 1.15; font-weight: 900;
  }}
  .hook-sheen {{
    position: absolute; top: -20%; left: -45%; width: 32%; height: 140%;
    background: linear-gradient(90deg, transparent, rgba(255,255,255,0.42), transparent);
    transform: skewX(-22deg);
    pointer-events: none;
  }}
  .hk-lead {{ color: #FFFFFF; }}
  .hk-hot {{ color: #FFE135; }}

  /* Floating Motion Cards (kept safely above center face & left of right-rail) */
  .motion-card-wrap {{
    position: absolute; top: 208px; left: 36px; right: 96px; z-index: 14;
    display: flex; justify-content: flex-end;
  }}
  .stat-card {{
    width: 100%; max-width: 530px;
    padding: 14px 18px; border-radius: 20px;
    background: linear-gradient(135deg, rgba(10, 18, 36, 0.90), rgba(18, 38, 66, 0.88));
    border: 2.5px solid #00E5FF;
    box-shadow: 0 12px 28px rgba(0,0,0,0.55), 0 0 18px rgba(0,229,255,0.28);
  }}
  .stat-top {{
    display: flex; align-items: center; gap: 10px; flex-wrap: nowrap;
    margin-bottom: 10px;
  }}
  .stat-emoji {{ font-size: 32px; line-height: 1; }}
  .stat-badge {{
    padding: 4px 12px; border-radius: 10px;
    background: #FFD60A; color: #0E1324;
    font-size: 27px; font-weight: 900; white-space: nowrap;
  }}
  .stat-title {{
    color: #FFFFFF; font-size: 26px; font-weight: 800; line-height: 1.1;
  }}
  .stat-track {{
    width: 100%; height: 11px; border-radius: 999px;
    background: rgba(255,255,255,0.16); overflow: hidden;
  }}
  .stat-fill {{
    width: 100%; height: 100%; border-radius: 999px;
    background: linear-gradient(90deg, #00E5FF, #54FF7A, #FFD60A);
    transform-origin: right center;
  }}
  .tip-card {{
    display: inline-flex; align-items: center; gap: 12px;
    padding: 13px 20px; border-radius: 20px; max-width: 530px;
    background: linear-gradient(135deg, rgba(24, 14, 48, 0.92), rgba(45, 22, 82, 0.90));
    border: 2.5px solid #C084FC;
    box-shadow: 0 12px 28px rgba(0,0,0,0.55), 0 0 20px rgba(192,132,252,0.32);
  }}
  .tip-emoji {{ font-size: 36px; line-height: 1; display: inline-block; }}
  .tip-texts {{ display: flex; flex-direction: column; gap: 2px; }}
  .tip-kicker {{ color: #FFE135; font-size: 21px; font-weight: 900; }}
  .tip-title {{ color: #FFFFFF; font-size: 27px; font-weight: 800; line-height: 1.12; }}

  .stamp-wrap {{
    position: absolute; top: 206px; left: 38px; z-index: 15;
  }}
  .myth-stamp {{
    display: inline-flex; align-items: center; gap: 10px;
    padding: 12px 20px; border-radius: 18px;
    background: rgba(165, 16, 42, 0.93);
    border: 3.5px solid #FFD60A;
    box-shadow: 0 14px 32px rgba(0,0,0,0.6), 0 0 24px rgba(255,40,75,0.45);
  }}
  .stamp-emoji {{ font-size: 36px; }}
  .stamp-badge {{ color: #FFE135; font-size: 28px; font-weight: 900; line-height: 1; }}
  .stamp-sub {{ color: #FFFFFF; font-size: 22px; font-weight: 800; margin-top: 3px; }}

  .burst-wrap {{
    position: absolute; top: 185px; left: 24px; width: 320px; height: 340px;
    z-index: 13; pointer-events: none;
  }}
  .burst-em {{
    position: absolute; font-size: 54px; display: inline-block;
    filter: drop-shadow(0 6px 10px rgba(0,0,0,0.55));
  }}

  /* Viral Hebrew Captions */
  .cap-wrap {{
    position: absolute; bottom: 288px; left: 36px; right: 92px; z-index: 17;
    display: flex; justify-content: center; pointer-events: none; overflow: visible;
  }}
  .cap-box {{
    display: inline-flex; flex-direction: row; align-items: baseline; justify-content: center; gap: 22px;
    text-align: center; font-family: "RubikLocal", "HeeboLocal", sans-serif;
    font-size: 54px; font-weight: 900; line-height: 1.15;
    padding: 10px 24px; border-radius: 18px;
    background: rgba(8, 11, 20, 0.44);
    color: #FFFFFF;
    text-shadow:
      -3px -3px 0 #000, 3px -3px 0 #000,
      -3px 3px 0 #000, 3px 3px 0 #000,
      0 6px 16px rgba(0,0,0,0.92);
    overflow: visible;
  }}
  .cw {{
    display: inline-block; padding: 0 3px; white-space: nowrap;
    transform-origin: center bottom;
  }}
  .cw-num {{ color: #6BFF9E; }}

  /* Final Poll CTA */
  .cta-wrap {{
    position: absolute; bottom: 134px; left: 38px; right: 92px; z-index: 18;
    display: flex; flex-direction: column; align-items: center; gap: 8px;
  }}
  .cta-card {{
    display: flex; align-items: center; gap: 10px;
    padding: 10px 16px; border-radius: 18px;
    background: rgba(12, 18, 36, 0.90); border: 2px solid rgba(255,255,255,0.28);
    box-shadow: 0 10px 26px rgba(0,0,0,0.6);
  }}
  .cta-pill {{
    display: inline-flex; align-items: center; gap: 7px;
    padding: 6px 14px; border-radius: 12px; font-size: 24px; font-weight: 900;
  }}
  .cta-num {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 28px; height: 28px; border-radius: 8px;
    background: rgba(11, 16, 32, 0.88); color: #FFFFFF; font-size: 20px; font-weight: 900;
  }}
  .pill-one {{ background: #FFD60A; color: #0B1020; }}
  .pill-two {{ background: #00E5FF; color: #0B1020; }}
  .cta-vs {{ color: #FFFFFF; font-size: 22px; font-weight: 800; }}
  .cta-share {{
    padding: 7px 18px; border-radius: 999px;
    background: linear-gradient(90deg, #FF2E63, #FF6B2C);
    color: #FFFFFF; font-size: 24px; font-weight: 900;
    box-shadow: 0 8px 20px rgba(255, 46, 99, 0.5);
  }}
</style>
<script src="assets/vendor/gsap.min.js"></script>
</head>
<body>
<div id="root" data-composition-id="root" data-start="0" data-duration="{dur_str}" data-width="{OUT_W}" data-height="{OUT_H}" data-fps="{fps}">
  <canvas id="fx-canvas" width="{OUT_W}" height="{OUT_H}"></canvas>
  <div class="prog-track"></div>
  <div id="prog_clip" class="clip layer-full" data-start="0" data-duration="{dur_str}" data-track-index="0">
    <div id="prog_bar" class="prog-bar"></div>
  </div>
  <div id="brand_clip" class="clip layer-full" data-start="0" data-duration="{dur_str}" data-track-index="1">
    <div class="brand-pill">
      <span id="brand_dot" class="brand-dot"></span><span>@ask.dod.wiki</span>
    </div>
  </div>
  <div id="hook_wrap" class="clip layer-full" data-start="0" data-duration="{hook_dur}" data-track-index="1">
    <div class="hook-wrap">
      <div id="hook_box" class="hook-box">
        <div id="hook_sheen" class="hook-sheen"></div>
        {hook_html}
      </div>
    </div>
  </div>
  {''.join(cards_html_parts)}
  {''.join(caps_html_parts)}
  {cta_html}
</div>
<script>
(function() {{
  const W = {OUT_W}, H = {OUT_H};
  const TOTAL_DUR = {dur_str};
  const CARDS = {cards_json};
  const CHUNKS = {chunks_json};
  const IMPACTS = {impacts_json};

  // Deterministic seeded PRNG for consistent bokeh sparks across worker processes
  function mulberry32(a) {{
    return function() {{
      let t = a += 0x6D2B79F5;
      t = Math.imul(t ^ t >>> 15, t | 1);
      t ^= t + Math.imul(t ^ t >>> 7, t | 61);
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    }};
  }}
  const rand = mulberry32(202607);
  const SPARKS = Array.from({{ length: 44 }}, (_, i) => ({{
    x0: rand() * W,
    y0: rand() * H,
    vx: (rand() - 0.5) * 68,
    vy: -65 - rand() * 120,
    r: 2.6 + rand() * 6.0,
    kind: i % 4,
    phase: rand() * Math.PI * 2,
    spin: (rand() - 0.5) * 4.5,
    color: i % 3 === 0 ? "0, 229, 255" : (i % 3 === 1 ? "255, 214, 10" : "255, 92, 64"),
  }}));

  const ANGLES = Array.from({{ length: 44 }}, (_, i) => {{
    const base = (i / 44) * Math.PI * 2;
    return {{
      ang: base + (rand() - 0.5) * 0.08,
      w: 1.8 + rand() * 3.0,
      rIn: 0.39 + rand() * 0.14,
      warm: i % 2 === 0,
    }};
  }});

  const canvas = document.getElementById("fx-canvas");
  const ctx = canvas.getContext("2d");

  function renderFx(t) {{
    ctx.clearRect(0, 0, W, H);

    // 1. Live animated EQ visualizer bars (top-right safe band, dancing smoothly every frame)
    const eqBars = 9;
    const eqX0 = 492, eqY0 = 56, barW = 6, gapX = 4;
    for (let b = 0; b < eqBars; b++) {{
      const wave = 0.35 + 0.65 * Math.abs(Math.sin(t * (7.5 + b * 1.1) + b * 0.85));
      const bh = 6 + wave * 24;
      ctx.fillStyle = b % 2 === 0 ? "rgba(255, 214, 10, 0.85)" : "rgba(0, 229, 255, 0.85)";
      ctx.fillRect(eqX0 + b * (barW + gapX), eqY0 - bh * 0.5, barW, bh);
    }}

    // 2. Continuous floating sparks & neon geometric motes across entire Reel
    for (let i = 0; i < SPARKS.length; i++) {{
      const p = SPARKS[i];
      const x = ((p.x0 + p.vx * t + Math.sin(t * 2.8 + p.phase) * 24) % W + W) % W;
      const y = ((p.y0 + p.vy * t) % H + H) % H;
      const edgeBias = (x < 105 || x > W - 120 || y < 235 || y > H - 245) ? 0.66 : 0.25;
      const alpha = edgeBias * (0.45 + 0.55 * Math.sin(t * 4.5 + p.phase));
      if (alpha <= 0.06) continue;
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(p.spin * t);
      ctx.fillStyle = `rgba(${{p.color}}, ${{alpha.toFixed(3)}})`;
      ctx.strokeStyle = `rgba(${{p.color}}, ${{alpha.toFixed(3)}})`;
      if (p.kind === 0) {{
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.moveTo(-p.r, 0); ctx.lineTo(p.r, 0);
        ctx.moveTo(0, -p.r); ctx.lineTo(0, p.r);
        ctx.stroke();
      }} else if (p.kind === 1) {{
        const d = p.r * 0.9;
        ctx.beginPath();
        ctx.moveTo(0, -d); ctx.lineTo(d, 0); ctx.lineTo(0, d); ctx.lineTo(-d, 0);
        ctx.closePath();
        ctx.fill();
      }} else {{
        ctx.beginPath();
        ctx.arc(0, 0, p.r, 0, Math.PI * 2);
        ctx.fill();
      }}
      ctx.restore();
    }}

    // 3. Impact bursts: comic edge speed-lines + double radial shockwave rings on beats
    const cx = W * 0.5, cy = H * 0.44;
    for (let i = 0; i < IMPACTS.length; i++) {{
      const dt = t - IMPACTS[i];
      if (dt < 0 || dt > 0.60) continue;
      const u = dt / 0.60;
      const env = Math.sin(Math.min(1, u * 3.2) * (Math.PI / 2)) * Math.pow(1 - u, 1.35);

      ctx.save();
      for (let j = 0; j < ANGLES.length; j++) {{
        const s = ANGLES[j];
        const r1 = W * (s.rIn + 0.07 * u);
        const r2 = H * 0.75;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(s.ang) * r1, cy + Math.sin(s.ang) * r1);
        ctx.lineTo(cx + Math.cos(s.ang) * r2, cy + Math.sin(s.ang) * r2);
        ctx.lineWidth = s.w * env;
        ctx.strokeStyle = s.warm
          ? `rgba(255, 214, 10, ${{(0.52 * env).toFixed(3)}})`
          : `rgba(0, 229, 255, ${{(0.42 * env).toFixed(3)}})`;
        ctx.stroke();
      }}

      const ringR = 50 + u * 460;
      ctx.beginPath();
      ctx.arc(cx, cy, ringR, 0, Math.PI * 2);
      ctx.lineWidth = Math.max(1.2, 6.5 * (1 - u));
      ctx.strokeStyle = `rgba(255, 225, 53, ${{(0.46 * (1 - u)).toFixed(3)}})`;
      ctx.stroke();

      if (u > 0.12) {{
        const u2 = (u - 0.12) / 0.88;
        ctx.beginPath();
        ctx.arc(cx, cy, 40 + u2 * 390, 0, Math.PI * 2);
        ctx.lineWidth = Math.max(1, 4.0 * (1 - u2));
        ctx.strokeStyle = `rgba(0, 229, 255, ${{(0.34 * (1 - u2)).toFixed(3)}})`;
        ctx.stroke();
      }}
      ctx.restore();
    }}
  }}

  window.addEventListener("hf-seek", (e) => renderFx(e.detail.time));

  const tl = gsap.timeline({{ paused: true }});
  tl.fromTo("#prog_bar", {{ scaleX: 0 }}, {{ scaleX: 1, duration: TOTAL_DUR, ease: "none" }}, 0);

  // Subtle living pulse on brand indicator dot (finite repeats, no repeat:-1)
  const dotCycles = Math.max(1, Math.floor(TOTAL_DUR / 1.2));
  tl.fromTo("#brand_dot", {{ scale: 0.85, opacity: 0.75 }}, {{
    scale: 1.32, opacity: 1, duration: 0.6, yoyo: true, repeat: dotCycles * 2 - 1, ease: "sine.inOut"
  }}, 0);

  // Explosive hook entrance + glossy light sheen sweep + clean exit
  tl.fromTo("#hook_box", {{ y: -55, scale: 0.76, opacity: 0 }}, {{ y: 0, scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.7)" }}, 0);
  tl.fromTo("#hook_sheen", {{ x: -40 }}, {{ x: 820, duration: 0.65, ease: "power2.inOut", immediateRender: false }}, 0.55);
  if ({hook_dur} > 2.8) {{
    tl.fromTo("#hook_sheen", {{ x: -40 }}, {{ x: 820, duration: 0.65, ease: "power2.inOut", immediateRender: false }}, 2.15);
  }}
  tl.to("#hook_box", {{ y: -36, opacity: 0, scale: 0.92, duration: 0.28, ease: "power2.in" }}, Math.max(0.5, {hook_dur} - 0.30));

  // Timed floating motion-graphics cards & emoji bursts
  for (const c of CARDS) {{
    const t0 = c.start_s;
    const tEnd = t0 + c.duration_s;
    const cid = c.id;
    if (c.visual_type === "stat_bar") {{
      tl.fromTo(`#${{cid}}_box`, {{ x: -160, scale: 0.82, opacity: 0 }}, {{
        x: 0, scale: 1, opacity: 1, duration: 0.38, ease: "back.out(1.55)", immediateRender: false
      }}, t0);
      tl.fromTo(`#${{cid}}_fill`, {{ scaleX: 0 }}, {{
        scaleX: 1, duration: 0.78, ease: "power3.out", immediateRender: false
      }}, t0 + 0.12);
      tl.to(`#${{cid}}_box`, {{ x: -140, opacity: 0, duration: 0.26, ease: "power2.in" }}, tEnd - 0.28);
    }} else if (c.visual_type === "myth_stamp") {{
      tl.fromTo(`#${{cid}}_box`, {{ scale: 1.85, rotation: -16, opacity: 0 }}, {{
        scale: 1, rotation: -4, opacity: 1, duration: 0.32, ease: "back.out(1.8)", immediateRender: false
      }}, t0);
      tl.to(`#${{cid}}_box`, {{ scale: 1.04, duration: 0.16, yoyo: true, repeat: 1 }}, t0 + 0.36);
      tl.to(`#${{cid}}_box`, {{ scale: 0.7, opacity: 0, duration: 0.24, ease: "power2.in" }}, tEnd - 0.26);
    }} else if (c.visual_type === "emoji_burst") {{
      const dirs = [
        {{ x0: 15, y0: 110, x: 55, y: 20, r: -18 }},
        {{ x0: 110, y0: 145, x: 165, y: 55, r: 22 }},
        {{ x0: 35, y0: 215, x: 95, y: 125, r: 14 }},
        {{ x0: 145, y0: 235, x: 210, y: 140, r: -24 }},
      ];
      for (let ei = 0; ei < 4; ei++) {{
        const d = dirs[ei];
        const delay = ei * 0.08;
        tl.fromTo(`#${{cid}}_e${{ei}}`,
          {{ x: d.x0, y: d.y0, scale: 0.25, rotation: 0, opacity: 0 }},
          {{ x: d.x, y: d.y, scale: 1.15, rotation: d.r, opacity: 1, duration: 0.55, ease: "back.out(1.6)", immediateRender: false }},
          t0 + delay
        );
        tl.to(`#${{cid}}_e${{ei}}`,
          {{ y: d.y - 55, scale: 0.8, opacity: 0, duration: 0.38, ease: "power2.in" }},
          tEnd - 0.42 + delay * 0.4
        );
      }}
    }} else {{
      tl.fromTo(`#${{cid}}_box`, {{ x: -135, scale: 0.82, opacity: 0 }}, {{
        x: 0, scale: 1, opacity: 1, duration: 0.36, ease: "back.out(1.6)", immediateRender: false
      }}, t0);
      tl.to(`#${{cid}}_box`, {{ y: -6, duration: 0.55, yoyo: true, repeat: 2, ease: "sine.inOut" }}, t0 + 0.38);
      tl.to(`#${{cid}}_box`, {{ x: -120, opacity: 0, duration: 0.25, ease: "power2.in" }}, tEnd - 0.27);
    }}
  }}

  // Kinetic RTL Hebrew word-by-word captions with punchy bounce & alternating tilt
  for (let ci = 0; ci < CHUNKS.length; ci++) {{
    const ch = CHUNKS[ci];
    const boxSel = `#${{ch.id}}_in`;
    const slideX = ci % 3 === 1 ? -24 : (ci % 3 === 2 ? 24 : 0);
    const tiltIn = ci % 2 === 0 ? -2.2 : 2.2;
    tl.fromTo(boxSel, {{ scale: 0.72, y: 18, x: slideX, rotation: tiltIn, opacity: 0 }}, {{
      scale: 1, y: 0, x: 0, rotation: 0, opacity: 1, duration: 0.16, ease: "back.out(2.1)", immediateRender: false
    }}, ch.start_s);

    for (let wi = 0; wi < ch.words.length; wi++) {{
      const w = ch.words[wi];
      const wSel = `#${{w.id}}`;
      const activeCol = w.is_num ? "#6BFF9E" : "#FFE135";
      const wTilt = wi % 2 === 0 ? -2.5 : 2.5;
      tl.to(wSel, {{ color: activeCol, scale: 1.24, y: -7, rotation: wTilt, duration: 0.08, ease: "back.out(2.4)" }}, w.start_s);
      if (w.end_s + 0.04 < ch.end_s - 0.08) {{
        tl.to(wSel, {{ color: w.is_num ? "#6BFF9E" : "#FFFFFF", scale: 1.0, y: 0, rotation: 0, duration: 0.08 }}, w.end_s);
      }}
    }}
    tl.to(boxSel, {{ opacity: 0, y: -8, scale: 0.90, duration: 0.10, ease: "power2.in" }}, Math.max(ch.start_s + 0.05, ch.end_s - 0.10));
    tl.set(boxSel, {{ opacity: 0 }}, ch.end_s);
  }}

  // Interactive poll CTA in final seconds
  if ({cta_dur} > 0) {{
    const c0 = {cta_start};
    tl.fromTo("#cta_box", {{ y: 45, scale: 0.85, opacity: 0 }}, {{
      y: 0, scale: 1, opacity: 1, duration: 0.36, ease: "back.out(1.6)", immediateRender: false
    }}, c0);
    tl.fromTo("#cta_share", {{ y: 24, scale: 0.85, opacity: 0 }}, {{
      y: 0, scale: 1, opacity: 1, duration: 0.34, ease: "back.out(1.7)", immediateRender: false
    }}, c0 + 0.18);
    tl.to("#cta_p1", {{ scale: 1.10, duration: 0.35, yoyo: true, repeat: 5, ease: "sine.inOut" }}, c0 + 0.5);
    tl.to("#cta_p2", {{ scale: 1.10, duration: 0.35, yoyo: true, repeat: 5, ease: "sine.inOut" }}, c0 + 0.85);
    tl.to("#cta_share", {{ scale: 1.06, duration: 0.42, yoyo: true, repeat: 4, ease: "sine.inOut" }}, c0 + 0.6);
  }}

  // Sync canvas fx deterministically across any GSAP scrub step
  tl.to({{}}, {{ duration: TOTAL_DUR, onUpdate: function() {{ renderFx(tl.time()); }} }}, 0);
  renderFx(0);

  window.__timelines = window.__timelines || {{}};
  window.__timelines["root"] = tl;
}})();
</script>
</body>
</html>
"""
    index_html = comp_dir / "index.html"
    index_html.write_text(html_doc, encoding="utf-8")

    out_webm.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        cli_bin,
        "render",
        "--format",
        "webm",
        "--fps",
        str(fps),
        "--workers",
        str(workers),
        "--vp9-cpu-used",
        str(vp9_cpu_used),
        "--frames-cache-dir",
        "off",
        "-o",
        str(out_webm),
    ]
    run_kwargs: dict[str, Any] = {
        "cwd": str(comp_dir),
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_s,
    }
    if sys.platform == "win32":
        run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = subprocess.run(cmd, **run_kwargs)
    if proc.returncode != 0 or not out_webm.exists() or out_webm.stat().st_size < 1024:
        raise RuntimeError(
            f"HyperFrames render failed (rc={proc.returncode}):\n"
            f"STDOUT: {proc.stdout[-800:]}\nSTDERR: {proc.stderr[-1000:]}"
        )

    return out_webm, sfx_cues
