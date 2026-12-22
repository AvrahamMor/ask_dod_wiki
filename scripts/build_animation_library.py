#!/usr/bin/env python3
"""
One-time reusable animation asset builder for 'תשאלו את דוד ויקי' (@ask.dod.wiki).

Generates:
  1) brand/sfx/{whoosh,pop,ding,boom}.wav — procedural cartoon SFX ($0)
  2) brand/poses/pose_host.jpg — unobstructed talking host pose
  3) brand/poses_anim/<pose>/{closed,mid,wide,blink,mid_blink,wide_blink}.jpg — pixel-locked lip-sync/blink sprites
  4) brand/loops/loop_{angry,shocked,smug,facepalm}.mp4 — 4s seamless 720p 9:16 Omni motion loops
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import wave

import cv2
import numpy as np
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from produce_episode import find_ffmpeg_tools, get_client, load_config  # noqa: E402


# Safe normalized (y0, y1, x0, x1) boxes measured from 768x1376 brand poses so fingers/cups stay untouched
POSE_ROIS = {
    "pose_angry": {
        "mouth": (0.43, 0.61, 0.34, 0.66),
        "eyes": (0.25, 0.40, 0.24, 0.75),
        "align": (0.18, 0.42, 0.22, 0.78),
        "base_mouth": "wide",
    },
    "pose_shocked": {
        "mouth": (0.45, 0.61, 0.35, 0.66),
        "eyes": (0.29, 0.42, 0.30, 0.71),
        "align": (0.20, 0.44, 0.25, 0.75),
        "base_mouth": "mid",
    },
    "pose_facepalm": {
        "mouth": (0.45, 0.62, 0.34, 0.67),
        "eyes": (0.33, 0.44, 0.30, 0.72),
        "align": (0.25, 0.45, 0.30, 0.76),
        "base_mouth": "closed",
    },
    "pose_host": {
        "mouth": (0.42, 0.60, 0.34, 0.66),
        "eyes": (0.26, 0.41, 0.26, 0.74),
        "align": (0.18, 0.43, 0.24, 0.76),
        "base_mouth": "closed",
    },
    "asker_curious": {
        "folder": "brand/poses_asker",
        "persona": "the young 21-year-old cartoon guy (clean-shaven youthful face, messy brown hair, sky-blue hoodie)",
        "mouth": (0.41, 0.56, 0.35, 0.67),
        "eyes": (0.25, 0.41, 0.26, 0.74),
        "align": (0.16, 0.42, 0.24, 0.76),
        "base_mouth": "closed",
    },
    "asker_confused": {
        "folder": "brand/poses_asker",
        "persona": "the young 21-year-old cartoon guy (clean-shaven youthful face, messy brown hair, sky-blue hoodie)",
        "mouth": (0.42, 0.57, 0.37, 0.68),
        "eyes": (0.26, 0.42, 0.25, 0.74),
        "align": (0.17, 0.43, 0.24, 0.76),
        "base_mouth": "closed",
    },
    "asker_mindblown": {
        "folder": "brand/poses_asker",
        "persona": "the young 21-year-old cartoon guy (clean-shaven youthful face, messy brown hair, sky-blue hoodie)",
        "mouth": (0.39, 0.57, 0.32, 0.63),
        "eyes": (0.24, 0.40, 0.25, 0.72),
        "align": (0.15, 0.41, 0.23, 0.75),
        "base_mouth": "wide",
    },
}

LOOP_SPECS = [
    (
        "loop_angry",
        "brand/poses/pose_angry.jpg",
        "Use this image as both the starting frame and the final frame. Single continuous unbroken "
        "animated 3D comedy cartoon shot, no scene cuts. Dod Wiki gestures energetically with his pointing "
        "index finger, bounces his shoulders while lecturing impatiently, furrows and raises his bushy eyebrows, "
        "and moves his jaw animatedly while hot steam rises cleanly from his small black coffee glass, returning "
        "smoothly to the exact starting pose at the end for a seamless loop. Silent visual only: NO dialogue, NO text, NO subtitles.",
    ),
    (
        "loop_shocked",
        "brand/poses/pose_shocked.jpg",
        "Use this image as both the starting frame and the final frame. Single continuous unbroken "
        "animated 3D comedy cartoon shot, no scene cuts. On the sunny Tel Aviv balcony, Dod Wiki recoils "
        "in comedic disbelief staring at his smartphone, widens his eyes behind crooked glasses, tilts his "
        "head and shifts his phone hand subtly while soft steam rises from the coffee cup, returning smoothly "
        "to the exact starting pose at the end for a seamless loop. Silent visual only: NO dialogue, NO text, NO subtitles.",
    ),
    (
        "loop_smug",
        "brand/poses/pose_smug.jpg",
        "Use this image as both the starting frame and the final frame. Single continuous unbroken "
        "animated 3D comedy cartoon shot, no scene cuts. Dod Wiki lifts his small glass of black coffee "
        "slightly toward his lips for a smug skeptical sip, raises one thick eyebrow with a knowing smirk "
        "while the glowing yellow lightbulb with question mark softly pulses and bobs beside his head and "
        "coffee steam rises, returning cleanly to the exact starting pose at the end. Silent visual only: NO dialogue, NO text, NO subtitles.",
    ),
    (
        "loop_facepalm",
        "brand/poses/pose_facepalm.jpg",
        "Use this image as both the starting frame and the final frame. Single continuous unbroken "
        "animated 3D comedy cartoon shot, no scene cuts. In the cozy living room, Dod Wiki shakes his head "
        "slowly in sarcastic exasperation while rubbing his forehead lightly and rolling his eyes behind crooked "
        "glasses as gentle steam drifts up from the coffee cup on the table, returning cleanly to the exact "
        "starting pose at the end. Silent visual only: NO dialogue, NO text, NO subtitles.",
    ),
]


def _imread_unicode(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"Failed decoding image: {path}")
    return img


def _imwrite_unicode(path: Path, img: np.ndarray, quality: int = 94) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError(f"Failed encoding image: {path}")
    buf.tofile(str(path))


def _write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(samples))) or 1.0
    norm = np.clip(samples / peak * 0.90, -1.0, 1.0)
    pcm = (norm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def build_cartoon_sfx(out_dir: Path | None = None) -> list[Path]:
    """Generate clean procedural cartoon SFX WAV files ($0)."""
    sfx_dir = out_dir or (PROJECT_ROOT / "brand" / "sfx")
    sr = 44100

    # 1. Whoosh (band-limited noise sweep + airy tail, ~0.28s)
    rng = np.random.default_rng(42)
    dur = 0.28
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    noise = rng.normal(0.0, 1.0, len(t))
    # Integrate + difference trick to create smooth swept tone/whoosh
    sweep = np.sin(2.0 * math.pi * (180.0 + 750.0 * np.sin(math.pi * t / dur)) * t) * 0.35
    # Low-pass filtered noise via cumulative rolling mean
    k = 14
    smooth_noise = np.convolve(noise, np.ones(k) / k, mode="same")
    env = np.sin(math.pi * t / dur) ** 1.6
    whoosh = (smooth_noise * 0.75 + sweep) * env
    p_whoosh = sfx_dir / "whoosh.wav"
    _write_wav(p_whoosh, whoosh, sr)

    # 2. Pop (snappy pitch-up bubble pop, ~0.12s)
    dur = 0.12
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    freq = 320.0 + 680.0 * np.exp(-t * 28.0) * (1.0 - np.exp(-t * 120.0))
    phase = 2.0 * math.pi * np.cumsum(freq) / sr
    pop = np.sin(phase) * np.exp(-t * 32.0) * (1.0 - np.exp(-t * 400.0))
    p_pop = sfx_dir / "pop.wav"
    _write_wav(p_pop, pop, sr)

    # 3. Ding (bright cartoon lightbulb chime, ~0.48s)
    dur = 0.48
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    ding = (
        0.65 * np.sin(2.0 * math.pi * 1318.5 * t) * np.exp(-t * 7.5)
        + 0.30 * np.sin(2.0 * math.pi * 2637.0 * t) * np.exp(-t * 11.0)
        + 0.15 * np.sin(2.0 * math.pi * 1975.5 * t) * np.exp(-t * 9.0)
    ) * (1.0 - np.exp(-t * 300.0))
    p_ding = sfx_dir / "ding.wav"
    _write_wav(p_ding, ding, sr)

    # 4. Boom (punchy comedy impact thud, ~0.34s)
    dur = 0.34
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    f_boom = 52.0 + 135.0 * np.exp(-t * 26.0)
    phase_b = 2.0 * math.pi * np.cumsum(f_boom) / sr
    boom = (np.sin(phase_b) + 0.25 * np.sin(2.0 * phase_b)) * np.exp(-t * 10.5) * (1.0 - np.exp(-t * 350.0))
    p_boom = sfx_dir / "boom.wav"
    _write_wav(p_boom, boom, sr)

    print(f"[SFX] Built 4 cartoon WAV effects in {sfx_dir}")
    return [p_whoosh, p_pop, p_ding, p_boom]


def _generate_image_edit(prompt: str, ref_path: Path, out_path: Path, model_name: str) -> Path:
    client = get_client(timeout_ms=300_000)
    ref_b64 = base64.b64encode(ref_path.read_bytes()).decode("utf-8")
    resp = client.interactions.create(
        model=model_name,
        input=[
            {"type": "text", "text": prompt},
            {"type": "image", "data": ref_b64, "mime_type": "image/jpeg"},
        ],
        response_format={"type": "image", "aspect_ratio": "9:16", "image_size": "1K"},
    )
    if not resp.output_image or not resp.output_image.data:
        raise RuntimeError(f"No image returned for {out_path}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(base64.b64decode(resp.output_image.data))
    print(f"[Sprite] Generated {out_path.relative_to(PROJECT_ROOT)}")
    return out_path


def generate_host_pose(config: dict, force: bool = False) -> Path:
    """Create clean unobstructed chest-up talking host pose matched to dod_wiki_logo & poses."""
    out_path = PROJECT_ROOT / "brand" / "poses" / "pose_host.jpg"
    if out_path.exists() and not force:
        print(f"[Pose] Already exists: {out_path.name}")
        return out_path
    char_prompt = config["character_prompt"]
    ref_path = PROJECT_ROOT / config["logo_path"]
    prompt = (
        f"Vertical 9:16 stylized 3D comedy cartoon portrait matching the exact character in the reference image: "
        f"{char_prompt} Medium chest-up shot centered on a clean rich teal-blue studio gradient background. "
        "Dod Wiki is lecturing the viewer sarcastically with one hand slightly raised open at chest height "
        "(palm up, gesturing low near shirt collar — hands completely BELOW his chin) and his mouth slightly closed "
        "in a dry, grumpy expression. Keep his face, glasses, nose, mouth, and chin 100% clear and unobstructed "
        "(NO coffee cup near face, NO lightbulb). Vertical 9:16 composition, vibrant stylized 3D cartoon, NO text, NO letters, NO watermarks."
    )
    raw = _generate_image_edit(prompt, ref_path, out_path, config["image_model"])
    # Normalize to exact 768x1376 JPEG matching existing poses
    img = Image.open(raw).convert("RGB").resize((768, 1376), Image.Resampling.LANCZOS)
    img.save(out_path, format="JPEG", quality=94)
    return out_path


def _align_to_base(base_bgr: np.ndarray, var_bgr: np.ndarray, align_roi: tuple[float, float, float, float]) -> np.ndarray:
    h, w = base_bgr.shape[:2]
    if var_bgr.shape[:2] != (h, w):
        var_bgr = cv2.resize(var_bgr, (w, h), interpolation=cv2.INTER_LANCZOS4)

    base_gray = cv2.cvtColor(base_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    var_gray = cv2.cvtColor(var_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

    y0, y1, x0, x1 = align_roi
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[int(y0 * h) : int(y1 * h), int(x0 * w) : int(x1 * w)] = 255

    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-5)
    try:
        _, warp = cv2.findTransformECC(base_gray, var_gray, warp, cv2.MOTION_EUCLIDEAN, criteria, mask)
    except cv2.error:
        warp = np.eye(2, 3, dtype=np.float32)

    aligned = cv2.warpAffine(
        var_bgr,
        warp,
        (w, h),
        flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return aligned


def _extract_soft_roi_mask(
    base_bgr: np.ndarray,
    aligned_bgr: np.ndarray,
    roi: tuple[float, float, float, float],
    max_ellipse_scale: float = 0.92,
) -> np.ndarray:
    """Create a feathered [0..1] alpha mask focused cleanly inside the changed face patch within ROI."""
    h, w = base_bgr.shape[:2]
    y0, y1 = int(roi[0] * h), int(roi[1] * h)
    x0, x1 = int(roi[2] * w), int(roi[3] * w)

    diff = np.abs(aligned_bgr.astype(np.float32) - base_bgr.astype(np.float32)).mean(axis=2)
    roi_diff = np.zeros((h, w), dtype=np.float32)
    roi_diff[y0:y1, x0:x1] = diff[y0:y1, x0:x1]

    # Soft elliptical clamp inside ROI so borders never touch fingers, frames, or collars
    ell_mask = np.zeros((h, w), dtype=np.float32)
    cy, cx = (y0 + y1) // 2, (x0 + x1) // 2
    ry = max(8, int((y1 - y0) * 0.5 * max_ellipse_scale))
    rx = max(8, int((x1 - x0) * 0.5 * max_ellipse_scale))
    cv2.ellipse(ell_mask, (cx, cy), (rx, ry), 0, 0, 360, 1.0, -1)
    ell_mask = cv2.GaussianBlur(ell_mask, (31, 31), 0)

    # Active pixel change area inside ROI
    active = (roi_diff > 11.0).astype(np.float32)
    active = cv2.dilate(active, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (23, 23)), iterations=1)
    active = cv2.GaussianBlur(active, (29, 29), 0)

    # Ensure core center of actual diff stays opaque when change is strong
    alpha = np.clip(active * 1.35, 0.0, 1.0) * ell_mask
    return alpha[:, :, None]


def _color_match_to_ring(base_bgr: np.ndarray, aligned_bgr: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Match overall brightness/color gain using the feather perimeter ring right outside the edit."""
    ring = (alpha[:, :, 0] > 0.03) & (alpha[:, :, 0] < 0.35)
    if int(ring.sum()) < 80:
        return aligned_bgr
    out = aligned_bgr.astype(np.float32)
    b = base_bgr.astype(np.float32)
    for ch in range(3):
        b_mean = float(b[:, :, ch][ring].mean())
        a_mean = float(out[:, :, ch][ring].mean())
        out[:, :, ch] = np.clip(out[:, :, ch] + (b_mean - a_mean), 0, 255)
    return out.astype(np.uint8)


def _blend_patch(base_bgr: np.ndarray, patch_bgr: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    matched = _color_match_to_ring(base_bgr, patch_bgr, alpha)
    blended = base_bgr.astype(np.float32) * (1.0 - alpha) + matched.astype(np.float32) * alpha
    return np.clip(blended, 0, 255).astype(np.uint8)


def build_pose_sprites(config: dict, pose_key: str, force: bool = False) -> Path:
    """Generate and composite pixel-locked talking & blink sprites for one pose."""
    if pose_key not in POSE_ROIS:
        raise ValueError(f"Unknown pose key: {pose_key}")
    roi_cfg = POSE_ROIS[pose_key]
    pose_folder = roi_cfg.get("folder", "brand/poses")
    persona_desc = roi_cfg.get(
        "persona",
        "Dod Wiki (glasses, scruffy stubble, mustard shirt)",
    )
    base_path = PROJECT_ROOT / pose_folder / f"{pose_key}.jpg"
    if not base_path.exists():
        raise FileNotFoundError(f"Missing pose base image: {base_path}")

    anim_dir = PROJECT_ROOT / "brand" / "poses_anim" / pose_key
    raw_dir = anim_dir / "raw"
    anim_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    img_model = config["image_model"]
    base_mouth = roi_cfg["base_mouth"]

    prompts = {
        "closed": (
            f"PIXEL-LOCKED EDIT preserving {persona_desc}: Keep the camera framing, background, lighting, eyes, eyebrows, nose, "
            "hair, hands, props, and clothing 100% IDENTICAL in the exact same position. "
            "ONLY close his mouth cleanly with lips pressed softly together in a natural closed-lip pause expression."
        ),
        "mid": (
            f"PIXEL-LOCKED EDIT preserving {persona_desc}: Keep the camera framing, background, lighting, eyes, eyebrows, nose, "
            "hair, hands, props, and clothing 100% IDENTICAL in the exact same position. "
            "ONLY shape his mouth moderately half-open as if speaking a syllable mid-sentence, showing upper teeth edge "
            "and natural dark mouth interior."
        ),
        "wide": (
            f"PIXEL-LOCKED EDIT preserving {persona_desc}: Keep the camera framing, background, lighting, eyes, eyebrows, nose, "
            "hair, hands, props, and clothing 100% IDENTICAL in the exact same position. "
            "ONLY open his mouth wide in an expressive animated talking shape showing upper/lower teeth and tongue."
        ),
        "blink": (
            f"PIXEL-LOCKED EDIT preserving {persona_desc}: Keep the camera framing, background, lighting, eyebrows, nose, "
            "mouth shape, hair, hands, props, and clothing 100% IDENTICAL in the exact same position. "
            "ONLY close both of his upper eyelids smoothly in a natural mid-blink."
        ),
    }

    jobs: list[tuple[str, Path, str]] = []
    for key in ("closed", "mid", "wide", "blink"):
        out_raw = raw_dir / f"{key}.jpg"
        if key == base_mouth:
            out_raw.write_bytes(base_path.read_bytes())
        elif force or not out_raw.exists():
            jobs.append((key, out_raw, prompts[key]))

    if jobs:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(_generate_image_edit, p, base_path, path, img_model) for _, path, p in jobs]
            for fut in as_completed(futs):
                fut.result()

    base_bgr = _imread_unicode(base_path)

    mouth_variants: dict[str, np.ndarray] = {}
    for mkey in ("closed", "mid", "wide"):
        if mkey == base_mouth:
            mouth_variants[mkey] = base_bgr.copy()
        else:
            raw_bgr = _imread_unicode(raw_dir / f"{mkey}.jpg")
            aligned = _align_to_base(base_bgr, raw_bgr, roi_cfg["align"])
            alpha = _extract_soft_roi_mask(base_bgr, aligned, roi_cfg["mouth"])
            mouth_variants[mkey] = _blend_patch(base_bgr, aligned, alpha)

    blink_raw = _imread_unicode(raw_dir / "blink.jpg")
    blink_aligned = _align_to_base(base_bgr, blink_raw, roi_cfg["align"])
    eye_alpha = _extract_soft_roi_mask(base_bgr, blink_aligned, roi_cfg["eyes"])

    saved_tiles: list[tuple[str, np.ndarray]] = []
    for mkey in ("closed", "mid", "wide"):
        open_frame = mouth_variants[mkey]
        _imwrite_unicode(anim_dir / f"{mkey}.jpg", open_frame, 94)
        saved_tiles.append((mkey, open_frame))

        blink_frame = _blend_patch(open_frame, blink_aligned, eye_alpha)
        _imwrite_unicode(anim_dir / f"{mkey}_blink.jpg", blink_frame, 94)
        if mkey == "mid":
            saved_tiles.append(("mid_blink", blink_frame))

    # Build a 2x2 verification sheet focused on the face so we can inspect seamlessly
    h, w = base_bgr.shape[:2]
    fy0, fy1 = int(0.18 * h), int(0.70 * h)
    fx0, fx1 = int(0.12 * w), int(0.88 * w)
    crops = []
    for label, tile in saved_tiles[:4]:
        crop = cv2.resize(tile[fy0:fy1, fx0:fx1], (384, 520), interpolation=cv2.INTER_AREA)
        cv2.rectangle(crop, (0, 0), (160, 34), (15, 23, 42), -1)
        cv2.putText(crop, label, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 220, 90), 2)
        crops.append(crop)
    sheet = np.vstack([np.hstack(crops[:2]), np.hstack(crops[2:4])])
    sheet_path = anim_dir / "contact_sheet.jpg"
    _imwrite_unicode(sheet_path, sheet, 92)
    print(f"[Sprite] Baked locked sprites + {sheet_path.relative_to(PROJECT_ROOT)}")
    return sheet_path


def _generate_one_omni_loop(name: str, frame_rel: str, prompt: str, force: bool = False) -> Path:
    loops_dir = PROJECT_ROOT / "brand" / "loops"
    loops_dir.mkdir(parents=True, exist_ok=True)
    raw_mp4 = loops_dir / f"{name}_raw.mp4"
    clean_mp4 = loops_dir / f"{name}.mp4"
    if clean_mp4.exists() and not force:
        print(f"[Loop] Already exists: {clean_mp4.name}")
        return clean_mp4

    frame_path = PROJECT_ROOT / frame_rel
    if not frame_path.exists():
        raise FileNotFoundError(f"Missing frame for loop {name}: {frame_path}")

    client = get_client(timeout_ms=600_000)
    up = client.files.upload(file=str(frame_path))
    while getattr(getattr(up, "state", None), "name", str(getattr(up, "state", ""))) == "PROCESSING":
        time.sleep(1.5)
        up = client.files.get(name=up.name)
    state_name = getattr(getattr(up, "state", None), "name", str(getattr(up, "state", "")))
    if state_name == "FAILED":
        raise RuntimeError(f"Upload failed for {frame_path}")

    file_id = up.uri.split("files/")[-1].split("?")[0]
    norm_uri = f"https://generativelanguage.googleapis.com/files/{file_id}"
    mime_type = getattr(up, "mime_type", None) or "image/jpeg"

    print(f"[Loop] Generating 4s 720p Omni loop '{name}'...")
    interaction = client.interactions.create(
        model="gemini-omni-1.2-flash",
        input=[
            {"type": "image", "uri": norm_uri, "mime_type": mime_type},
            {"type": "image", "uri": norm_uri, "mime_type": mime_type},
            {"type": "text", "text": prompt},
        ],
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "9:16",
            "duration": "4s",
            "resolution": "720p",
        },
    )
    out_vid = getattr(interaction, "output_video", None)
    if not out_vid or not getattr(out_vid, "uri", None):
        raise RuntimeError(f"Omni loop '{name}' returned no video output.")

    vid_bytes = client.files.download(file=getattr(out_vid, "uri", out_vid))
    raw_mp4.write_bytes(vid_bytes)

    ffmpeg_bin, _ = find_ffmpeg_tools()
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-i",
            str(raw_mp4),
            "-an",
            "-vf",
            "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,fps=30",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            str(clean_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    raw_mp4.unlink(missing_ok=True)
    print(f"[Loop] Saved stripped 30fps loop: {clean_mp4.relative_to(PROJECT_ROOT)}")
    return clean_mp4


def build_omni_loops(config: dict, only_name: str | None = None, force: bool = False) -> list[Path]:
    specs = [s for s in LOOP_SPECS if not only_name or s[0] == only_name]
    results: list[Path] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(_generate_one_omni_loop, n, fr, pr, force): n for n, fr, pr in specs}
        for fut in as_completed(futs):
            results.append(fut.result())

    # Save visual verification contact strip for generated loops
    loops_dir = PROJECT_ROOT / "brand" / "loops"
    rows = []
    for mp4 in sorted(results):
        rel_mp4 = os.path.relpath(mp4, Path.cwd())
        cap = cv2.VideoCapture(rel_mp4)
        total_f = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        tiles = []
        for frac in (0.0, 0.3, 0.6, 0.9):
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(total_f - 1, int(frac * total_f)))
            ok, frame = cap.read()
            if ok:
                tile = cv2.resize(frame, (225, 400), interpolation=cv2.INTER_AREA)
                cv2.putText(tile, f"{mp4.stem} {frac:.1f}", (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 220, 90), 2)
                tiles.append(tile)
        cap.release()
        if len(tiles) == 4:
            rows.append(np.hstack(tiles))
    if rows:
        grid_path = loops_dir / "loops_preview.jpg"
        _imwrite_unicode(grid_path, np.vstack(rows), 90)
        print(f"[Loop] Preview grid saved to {grid_path.relative_to(PROJECT_ROOT)}")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Build reusable animated assets for Dod Wiki.")
    parser.add_argument(
        "--step",
        choices=["all", "sfx", "host", "sprites", "loops"],
        default="all",
        help="Which asset step to execute",
    )
    parser.add_argument("--pose", default=None, help="Specific pose key for --step sprites")
    parser.add_argument("--loop", default=None, help="Specific loop name for --step loops")
    parser.add_argument("--force", action="store_true", help="Regenerate existing assets")
    args = parser.parse_args()

    config = load_config()
    if args.step in ("all", "sfx"):
        build_cartoon_sfx()
    if args.step in ("all", "host"):
        generate_host_pose(config, force=args.force)
    if args.step in ("all", "sprites"):
        keys = [args.pose] if args.pose else list(POSE_ROIS.keys())
        for key in keys:
            build_pose_sprites(config, key, force=args.force)
    if args.step in ("all", "loops"):
        build_omni_loops(config, only_name=args.loop, force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
