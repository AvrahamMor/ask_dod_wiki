#!/usr/bin/env python3
"""
HyperFrames ($0 open-source HTML5 + GSAP + Canvas) transparent VP9 alpha overlay generator
for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

Clean banner-free kinetic look:
- Continuous seeded Canvas sparks, edge speed-lines & cut-impact shockwave rings
- Top neon progress bar & clean shadowed watermark handle (zero boxes, zero EQ bars)
- Pure floating outlined Hebrew hook title & viral word-by-word pop captions (Heebo/Rubik)
- Clean floating outlined closing CTA text (zero popup banners, zero emojis)
"""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from anim_renderer import compute_cut_boundaries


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
            "speaker": str(w.get("speaker") or "dod_wiki"),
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
            speaker_changed = w["speaker"] != cur[-1]["speaker"]
            total_chars = sum(len(x["text"]) for x in cur) + len(w["text"])
            if len(cur) >= 2 or ends_punct or speaker_changed or gap > 0.24 or total_chars > 14:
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
                "speaker": ch[0]["speaker"],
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


def _extract_impact_times(
    cuts: list[dict[str, Any]] | None,
    total_dur: float,
    aligned_words: list[dict[str, Any]] | None = None,
    speed_factor: float = 1.0,
    audio_delay_s: float = 0.14,
    turn_spans: list[dict[str, Any]] | None = None,
) -> list[float]:
    """Compute exact seconds of dramatic scene hits for Canvas speed-lines & shockwave rings."""
    times: list[float] = [0.06, 0.72]
    if cuts:
        bounds = compute_cut_boundaries(
            cuts,
            total_dur,
            aligned_words=aligned_words,
            speed_factor=speed_factor,
            audio_delay_s=audio_delay_s,
            turn_spans=turn_spans,
        )
        for c, (t_start, t_end) in zip(cuts, bounds):
            dur = t_end - t_start
            motion = str(c.get("motion") or "")
            sfx = str(c.get("sfx") or "").lower()
            if sfx in ("boom", "whoosh") or motion == "shake_angry" or "scene_" in str(c.get("image", "")):
                times.append(round(t_start, 3))
            if dur >= 2.35:
                split_t = t_start + max(1.15, dur * 0.54)
                if t_end - split_t >= 0.9:
                    times.append(round(split_t, 3))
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
    turn_spans: list[dict[str, Any]] | None = None,
) -> tuple[Path, list[tuple[float, str]]]:
    """
    Build deterministic HyperFrames HTML+GSAP+Canvas composition and render a clean transparent VP9 WebM overlay
    without banners, emojis, or EQ bars. Returns (out_webm_path, []).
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

    chunks = build_caption_chunks(aligned_words, total_dur, audio_delay_s, speed_factor)
    impacts = _extract_impact_times(
        episode.get("cuts"),
        total_dur,
        aligned_words,
        speed_factor,
        audio_delay_s,
        turn_spans=turn_spans,
    )

    hook_title = str(episode.get("hook_title") or "תשאלו את דוד ויקי!").strip()
    hook_dur = round(min(3.8, max(2.0, total_dur * 0.35)), 3)
    cta_dur = 4.6 if total_dur > 11.0 else 0.0
    cta_start = round(total_dur - cta_dur, 3) if cta_dur > 0 else 0.0

    hook_words = hook_title.split()
    if len(hook_words) >= 3:
        hook_html = (
            f'<span class="hk-lead">{html.escape(" ".join(hook_words[:-2]))}</span> '
            f'<span class="hk-hot">{html.escape(" ".join(hook_words[-2:]))}</span>'
        )
    else:
        hook_html = f'<span class="hk-hot">{html.escape(hook_title)}</span>'

    cta_html = ""
    if cta_dur > 0:
        cta_html = f"""
  <div id="cta_wrap" class="clip layer-full" data-start="{cta_start}" data-duration="{cta_dur}" data-track-index="3">
    <div class="cta-wrap">
      <div id="cta_text" class="cta-text">שימו עוקב ושלחו לחבר!</div>
    </div>
  </div>"""

    caps_html_parts: list[str] = []
    for ch in chunks:
        is_asker = ch.get("speaker") == "asker"
        words_spans = " ".join(
            f'<span id="{w["id"]}" class="cw{" cw-num" if w["is_num"] else ""}">{html.escape(w["text"])}</span>'
            for w in ch["words"]
        )
        caps_html_parts.append(
            f"""
  <div id="{ch['id']}" class="clip layer-full" data-start="{ch['start_s']}" data-duration="{ch['duration_s']}" data-track-index="4">
    <div class="cap-wrap">
      <div id="{ch['id']}_in" class="cap-box{" cap-asker" if is_asker else ""}">{words_spans}</div>
    </div>
  </div>"""
        )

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
    position: absolute; top: 0; left: 0; width: {OUT_W}px; height: 6px;
    background: rgba(255,255,255,0.12); z-index: 20;
  }}
  .prog-bar {{
    position: absolute; top: 0; left: 0; width: {OUT_W}px; height: 6px;
    background: linear-gradient(90deg, #FFD60A, #FF5500, #FF1E56);
    box-shadow: 0 0 12px rgba(255, 214, 10, 0.8);
    transform-origin: left center;
    z-index: 21;
  }}
  .brand-mark {{
    position: absolute; top: 34px; left: 38px; z-index: 18;
    color: rgba(255, 255, 255, 0.72);
    font-size: 21px; font-weight: 800; direction: ltr;
    text-shadow: 0 2px 6px rgba(0, 0, 0, 0.85);
  }}
  /* Pure floating outlined hook title (zero banner box) */
  .hook-wrap {{
    position: absolute; top: 105px; left: 42px; right: 92px; z-index: 16;
    display: flex; justify-content: center;
  }}
  .hook-title {{
    text-align: center; font-size: 44px; line-height: 1.12; font-weight: 900;
    text-shadow:
      -3px -3px 0 #000, 3px -3px 0 #000,
      -3px 3px 0 #000, 3px 3px 0 #000,
      0 6px 18px rgba(0,0,0,0.92);
  }}
  .hk-lead {{ color: #FFFFFF; }}
  .hk-hot {{ color: #FFE135; }}

  /* Clean banner-free viral Hebrew captions */
  .cap-wrap {{
    position: absolute; bottom: 288px; left: 36px; right: 92px; z-index: 17;
    display: flex; justify-content: center; pointer-events: none; overflow: visible;
  }}
  .cap-box {{
    display: inline-flex; flex-direction: row; align-items: baseline; justify-content: center; gap: 22px;
    text-align: center; font-family: "RubikLocal", "HeeboLocal", sans-serif;
    font-size: 56px; font-weight: 900; line-height: 1.15;
    padding: 6px 10px;
    background: transparent;
    color: #FFFFFF;
    text-shadow:
      -3.5px -3.5px 0 #000, 3.5px -3.5px 0 #000,
      -3.5px 3.5px 0 #000, 3.5px 3.5px 0 #000,
      0 7px 18px rgba(0,0,0,0.96);
    overflow: visible;
  }}
  .cap-asker {{
    color: #D9FCFF;
  }}
  .cw {{
    display: inline-block; padding: 0 3px; white-space: nowrap;
    transform-origin: center bottom;
  }}
  .cw-num {{ color: #6BFF9E; }}

  /* Clean outlined CTA line (zero pill boxes or emojis) */
  .cta-wrap {{
    position: absolute; bottom: 185px; left: 42px; right: 92px; z-index: 18;
    display: flex; justify-content: center;
  }}
  .cta-text {{
    text-align: center;
    font-size: 32px; font-weight: 900; color: #FFE135;
    text-shadow:
      -2.5px -2.5px 0 #000, 2.5px -2.5px 0 #000,
      -2.5px 2.5px 0 #000, 2.5px 2.5px 0 #000,
      0 5px 14px rgba(0,0,0,0.92);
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
    <div class="brand-mark">@ask.dod.wiki</div>
  </div>
  <div id="hook_wrap" class="clip layer-full" data-start="0" data-duration="{hook_dur}" data-track-index="2">
    <div class="hook-wrap">
      <div id="hook_title" class="hook-title">{hook_html}</div>
    </div>
  </div>
  {''.join(caps_html_parts)}
  {cta_html}
</div>
<script>
(function() {{
  const W = {OUT_W}, H = {OUT_H};
  const TOTAL_DUR = {dur_str};
  const CHUNKS = {chunks_json};
  const IMPACTS = {impacts_json};

  function mulberry32(a) {{
    return function() {{
      let t = a += 0x6D2B79F5;
      t = Math.imul(t ^ t >>> 15, t | 1);
      t ^= t + Math.imul(t ^ t >>> 7, t | 61);
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    }};
  }}
  const rand = mulberry32(202607);
  const SPARKS = Array.from({{ length: 34 }}, (_, i) => ({{
    x0: rand() * W,
    y0: rand() * H,
    vx: (rand() - 0.5) * 64,
    vy: -60 - rand() * 110,
    r: 2.2 + rand() * 4.5,
    phase: rand() * Math.PI * 2,
    color: i % 2 === 0 ? "0, 229, 255" : "255, 214, 10",
  }}));

  const ANGLES = Array.from({{ length: 44 }}, (_, i) => {{
    const base = (i / 44) * Math.PI * 2;
    return {{
      ang: base + (rand() - 0.5) * 0.08,
      w: 1.8 + rand() * 2.8,
      rIn: 0.40 + rand() * 0.14,
      warm: i % 2 === 0,
    }};
  }});

  const canvas = document.getElementById("fx-canvas");
  const ctx = canvas.getContext("2d");

  function renderFx(t) {{
    ctx.clearRect(0, 0, W, H);

    // Floating light sparks along frame periphery
    for (let i = 0; i < SPARKS.length; i++) {{
      const p = SPARKS[i];
      const x = ((p.x0 + p.vx * t + Math.sin(t * 2.6 + p.phase) * 20) % W + W) % W;
      const y = ((p.y0 + p.vy * t) % H + H) % H;
      const edgeBias = (x < 105 || x > W - 120 || y < 220 || y > H - 240) ? 0.55 : 0.18;
      const alpha = edgeBias * (0.45 + 0.55 * Math.sin(t * 4.2 + p.phase));
      if (alpha <= 0.05) continue;
      ctx.beginPath();
      ctx.arc(x, y, p.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${{p.color}}, ${{alpha.toFixed(3)}})`;
      ctx.fill();
    }}

    // Radial edge speed-lines + expanding shockwave rings synced to cuts/subcuts
    const cx = W * 0.5, cy = H * 0.44;
    for (let i = 0; i < IMPACTS.length; i++) {{
      const dt = t - IMPACTS[i];
      if (dt < 0 || dt > 0.58) continue;
      const u = dt / 0.58;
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
          ? `rgba(255, 214, 10, ${{(0.48 * env).toFixed(3)}})`
          : `rgba(0, 229, 255, ${{(0.38 * env).toFixed(3)}})`;
        ctx.stroke();
      }}

      ctx.beginPath();
      ctx.arc(cx, cy, 55 + u * 450, 0, Math.PI * 2);
      ctx.lineWidth = Math.max(1.2, 6.0 * (1 - u));
      ctx.strokeStyle = `rgba(255, 225, 53, ${{(0.42 * (1 - u)).toFixed(3)}})`;
      ctx.stroke();
      ctx.restore();
    }}
  }}

  window.addEventListener("hf-seek", (e) => renderFx(e.detail.time));

  const tl = gsap.timeline({{ paused: true }});
  tl.fromTo("#prog_bar", {{ scaleX: 0 }}, {{ scaleX: 1, duration: TOTAL_DUR, ease: "none" }}, 0);

  // Floating outlined hook title entrance + exit
  tl.fromTo("#hook_title", {{ y: -42, scale: 0.74, opacity: 0 }}, {{
    y: 0, scale: 1, opacity: 1, duration: 0.36, ease: "back.out(1.8)"
  }}, 0);
  tl.to("#hook_title", {{ y: -24, opacity: 0, scale: 0.90, duration: 0.24, ease: "power2.in" }}, Math.max(0.5, {hook_dur} - 0.26));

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
      const baseCol = ch.speaker === "asker" ? "#D9FCFF" : "#FFFFFF";
      const hotCol = ch.speaker === "asker" ? "#45ECFF" : "#FFE135";
      const activeCol = w.is_num ? "#6BFF9E" : hotCol;
      const wTilt = wi % 2 === 0 ? -2.5 : 2.5;
      tl.to(wSel, {{ color: activeCol, scale: 1.24, y: -7, rotation: wTilt, duration: 0.08, ease: "back.out(2.4)" }}, w.start_s);
      if (w.end_s + 0.04 < ch.end_s - 0.08) {{
        tl.to(wSel, {{ color: w.is_num ? "#6BFF9E" : baseCol, scale: 1.0, y: 0, rotation: 0, duration: 0.08 }}, w.end_s);
      }}
    }}
    tl.to(boxSel, {{ opacity: 0, y: -8, scale: 0.90, duration: 0.10, ease: "power2.in" }}, Math.max(ch.start_s + 0.05, ch.end_s - 0.10));
    tl.set(boxSel, {{ opacity: 0 }}, ch.end_s);
  }}

  if ({cta_dur} > 0) {{
    const c0 = {cta_start};
    tl.fromTo("#cta_text", {{ y: 28, scale: 0.82, opacity: 0 }}, {{
      y: 0, scale: 1, opacity: 1, duration: 0.34, ease: "back.out(1.7)", immediateRender: false
    }}, c0);
    tl.to("#cta_text", {{ scale: 1.08, duration: 0.42, yoyo: true, repeat: 5, ease: "sine.inOut" }}, c0 + 0.45);
  }}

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

    return out_webm, []
