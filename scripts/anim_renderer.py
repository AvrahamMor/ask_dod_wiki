#!/usr/bin/env python3
"""
30 FPS pixel-locked cartoon sprite lip-sync, eye-blink & SFX compositor
for 'תשאלו את דוד ויקי' (@ask.dod.wiki).
Crisp 100% stylized 3D artwork with calm voice-synced mouth states and zero screen shake.
"""

from __future__ import annotations

import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Any

import cv2
import numpy as np


OUT_W = 720
OUT_H = 1280
FPS = 30
SFX_SR = 44100


def _imread_unicode(path: Path) -> np.ndarray:
    """Read image safely on Windows paths containing non-ASCII characters."""
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"Failed to decode image: {path}")
    return img


def _load_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    """Load a PCM WAV file as normalized float32 mono array in [-1, 1]."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sw == 1:
        arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width {sw} in {path}")

    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr, sr


def _resample_audio(arr: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or len(arr) == 0:
        return arr.astype(np.float32)
    dst_len = max(1, int(round(len(arr) * (dst_sr / src_sr))))
    x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def _save_wav_mono(path: Path, samples: np.ndarray, sr: int = SFX_SR) -> None:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def analyze_narration_lip_sync(
    narration_wav: Path,
    audio_delay_s: float,
    tail_s: float,
    speed_factor: float,
    fps: int = FPS,
) -> tuple[np.ndarray, list[str], list[bool], float]:
    """
    Compute smoothed speech envelope, calm 4-state cartoon visemes
    ('closed'|'quarter'|'mid'|'wide'), natural blink track, and final duration.
    """
    samples, sr = _load_wav_mono(narration_wav)
    raw_dur = len(samples) / float(sr)
    eff_dur = raw_dur / max(0.25, speed_factor)
    total_dur = audio_delay_s + eff_dur + tail_s
    total_frames = max(1, int(round(total_dur * fps)))

    half_win = max(1, int(0.025 * sr))
    rms = np.zeros(total_frames, dtype=np.float32)
    for f in range(total_frames):
        t_out = (f + 0.5) / float(fps)
        t_wav = (t_out - audio_delay_s) * speed_factor + 0.015
        if 0.0 <= t_wav <= raw_dur:
            center = int(t_wav * sr)
            s0 = max(0, center - half_win)
            s1 = min(len(samples), center + half_win)
            if s1 > s0:
                seg = samples[s0:s1]
                rms[f] = float(np.sqrt(np.mean(seg * seg)))

    active = rms[rms > 0.008]
    peak_ref = float(np.percentile(active, 92)) if len(active) > 8 else max(0.02, float(rms.max()))
    raw_e = np.clip(rms / max(peak_ref, 1e-4), 0.0, 1.35)

    # Smooth attack/release envelope so mouth flows naturally across syllables
    smooth_e = np.zeros(total_frames, dtype=np.float32)
    cur = 0.0
    for f in range(total_frames):
        target = float(raw_e[f])
        alpha = 0.45 if target > cur else 0.30
        cur = cur + alpha * (target - cur)
        smooth_e[f] = cur

    # Gentle slow envelope for subtle organic breathing/nodding
    body_e = np.zeros(total_frames, dtype=np.float32)
    bcur = 0.0
    for f in range(total_frames):
        bcur = bcur + 0.14 * (float(smooth_e[f]) - bcur)
        body_e[f] = bcur

    # Crisp 3-state sprite mapping (zero alpha-blend blur):
    # Pure drawn sprites toggle cleanly between closed, mid, and wide on emphatic vocal peaks.
    visemes: list[str] = []
    for f in range(total_frames):
        val = float(smooth_e[f])
        if val < 0.14:
            visemes.append("closed")
        elif val < 0.64:
            visemes.append("mid")
        else:
            visemes.append("wide")

    # Anti-flutter pass: eliminate 1-frame isolated jumps
    for f in range(1, total_frames - 1):
        if visemes[f - 1] == visemes[f + 1] and visemes[f] != visemes[f - 1]:
            visemes[f] = visemes[f - 1]

    # Natural periodic blinking (~every 3s, 3 frames per blink)
    blinks = [False] * total_frames
    next_blink = int(1.6 * fps)
    toggle = 0
    while next_blink + 2 < total_frames:
        chosen = next_blink
        for probe in range(next_blink, min(total_frames - 3, next_blink + 15)):
            if visemes[probe] != "wide":
                chosen = probe
                break
        for k in range(3):
            if chosen + k < total_frames:
                blinks[chosen + k] = True
        toggle += 1
        step = int((2.8 + ((toggle * 37) % 11) * 0.1) * fps)
        next_blink = chosen + step

    return body_e, visemes, blinks, total_dur


class AssetBank:
    """Lazy cache for pixel-locked pose sprite bundles, static scenes, and optional video loops."""

    def __init__(self, project_root: Path, ffmpeg_bin: str) -> None:
        self.project_root = project_root
        self.ffmpeg_bin = ffmpeg_bin
        self.poses: dict[str, dict[str, np.ndarray]] = {}
        self.scenes: dict[str, np.ndarray] = {}
        self.loops: dict[str, list[bytes]] = {}

    def resolve_asset(self, raw_rel: str) -> tuple[str, Path, str | None]:
        rel_norm = raw_rel.replace("\\", "/")
        candidate = self.project_root / rel_norm

        if rel_norm.endswith(".mp4") and candidate.exists():
            return "loop_mp4", candidate, None

        if rel_norm.endswith(".mp4") and not candidate.exists():
            pose_name = candidate.stem.replace("loop_", "pose_")
            fallback_img = self.project_root / "brand" / "poses" / f"{pose_name}.jpg"
            if fallback_img.exists():
                rel_norm = f"brand/poses/{pose_name}.jpg"
                candidate = fallback_img

        if "brand/poses/" in rel_norm or "brand/poses_asker/" in rel_norm:
            pose_key = candidate.stem
            anim_dir = self.project_root / "brand" / "poses_anim" / pose_key
            if (anim_dir / "closed.jpg").exists() and (anim_dir / "wide.jpg").exists():
                return "pose_anim", anim_dir, pose_key

        if not candidate.exists():
            raise FileNotFoundError(f"Cut asset not found: {candidate}")
        return "image", candidate, None

    def get_pose_sprites(self, anim_dir: Path, pose_key: str) -> dict[str, np.ndarray]:
        if pose_key not in self.poses:
            bundle: dict[str, np.ndarray] = {}
            for name in ("closed", "mid", "wide", "closed_blink", "mid_blink", "wide_blink"):
                p = anim_dir / f"{name}.jpg"
                if p.exists():
                    bundle[name] = _imread_unicode(p)
            for v in ("closed", "mid", "wide"):
                bundle.setdefault(v, bundle["closed"])
                bundle.setdefault(f"{v}_blink", bundle[v])
            self.poses[pose_key] = bundle
        return self.poses[pose_key]

    def get_static_image(self, path: Path) -> np.ndarray:
        key = str(path)
        if key not in self.scenes:
            self.scenes[key] = _imread_unicode(path)
        return self.scenes[key]

    def get_loop_frame(self, mp4_path: Path, local_idx: int) -> np.ndarray:
        key = str(mp4_path)
        if key not in self.loops:
            cmd = [
                self.ffmpeg_bin,
                "-v",
                "error",
                "-i",
                str(mp4_path),
                "-an",
                "-vf",
                f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},fps={FPS}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-",
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            frame_bytes = OUT_W * OUT_H * 3
            encoded_frames: list[bytes] = []
            assert proc.stdout is not None
            while True:
                buf = proc.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                arr = np.frombuffer(buf, dtype=np.uint8).reshape((OUT_H, OUT_W, 3))
                ok, jpg = cv2.imencode(".jpg", arr, [int(cv2.IMWRITE_JPEG_QUALITY), 93])
                if ok:
                    encoded_frames.append(jpg.tobytes())
            _, err = proc.communicate()
            if proc.returncode != 0 or not encoded_frames:
                raise RuntimeError(f"Failed decoding loop {mp4_path}: {err.decode(errors='ignore')}")
            self.loops[key] = encoded_frames

        frames = self.loops[key]
        jpg_bytes = frames[local_idx % len(frames)]
        return cv2.imdecode(np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)


def _ease_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


def _ease_in_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    if u < 0.5:
        return 4.0 * u * u * u
    return 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0


def _transform_frame(
    src_bgr: np.ndarray,
    motion: str,
    local_idx: int,
    cut_frames: int,
    energy: float,
    is_puppet: bool,
    cut_seed: int,
    global_idx: int = 0,
) -> np.ndarray:
    """
    Single-pass affine transform applying bold kinetic camera glides (zoom/pan/punch),
    audio-reactive zoom kicks, smooth orbital drift, and expressive speech-synced puppet bounce.
    """
    sh, sw = src_bgr.shape[:2]
    u = local_idx / float(max(1, cut_frames - 1))
    fit_scale = max(OUT_W / float(sw), OUT_H / float(sh))

    e_clamped = min(max(energy, 0.0), 1.0)
    cam_zoom = 1.02
    cam_dx = 0.0
    cam_dy = 0.0
    cam_deg = 0.0

    if motion == "zoom_in":
        cam_zoom = 1.015 + 0.165 * _ease_out_cubic(u)
    elif motion == "zoom_out":
        cam_zoom = 1.19 - 0.175 * _ease_in_out_cubic(u)
    elif motion == "pan_right":
        cam_zoom = 1.14 + 0.04 * math.sin(u * math.pi)
        cam_dx = (0.055 - 0.110 * _ease_in_out_cubic(u)) * OUT_W
        cam_dy = math.sin(u * math.pi) * 14.0
        cam_deg = -0.9 + 1.8 * u
    elif motion == "pan_left":
        cam_zoom = 1.14 + 0.04 * math.sin(u * math.pi)
        cam_dx = (-0.055 + 0.110 * _ease_in_out_cubic(u)) * OUT_W
        cam_dy = math.sin(u * math.pi) * 14.0
        cam_deg = 0.9 - 1.8 * u
    elif motion == "punch_tight":
        side = 1.0 if (cut_seed % 2 == 0) else -1.0
        cam_zoom = 1.24 + 0.08 * _ease_out_cubic(u)
        cam_dx = side * (0.048 - 0.070 * _ease_in_out_cubic(u)) * OUT_W
        cam_dy = -16.0 + 18.0 * u
        cam_deg = side * (2.1 - 1.4 * u)
    elif motion == "shake_angry":
        cam_zoom = 1.05 + 0.14 * _ease_out_cubic(u) + 0.04 * e_clamped
        if local_idx < 15:
            decay = (1.0 - local_idx / 15.0) ** 2
            cam_dx = math.sin(local_idx * 1.45 + cut_seed) * 9.0 * decay
            cam_dy = math.cos(local_idx * 1.75 + cut_seed) * 7.5 * decay
            cam_deg = math.sin(local_idx * 1.25) * 1.15 * decay
    else:
        cam_zoom = 1.02 + 0.14 * _ease_out_cubic(u)

    # Elastic cut-entry pop settle so every cut lands dynamically
    if local_idx < 7:
        eu = 1.0 - (local_idx / 7.0)
        cam_zoom += 0.058 * (eu ** 2)

    # Audio-reactive camera pulse: lens surges gently on loud syllables & punchlines
    cam_zoom += 0.052 * (e_clamped ** 1.25)

    # Continuous smooth handheld/orbital drift so frames are constantly breathing with motion
    t_glob = global_idx / float(FPS)
    if not is_puppet:
        cam_dx += math.sin(t_glob * 2.5 + cut_seed * 1.3) * 9.0
        cam_dy += math.cos(t_glob * 2.0 + cut_seed * 0.9) * 7.5
        cam_deg += math.sin(t_glob * 1.65 + cut_seed) * 0.85

    sx = fit_scale * cam_zoom
    sy = sx
    puppet_dy = 0.0

    if is_puppet:
        breath = math.sin(t_glob * 3.8 + cut_seed * 0.7)
        stretch = 0.026 * e_clamped + 0.006 * breath
        sy *= 1.0 + stretch
        sx *= 1.0 - stretch * 0.45
        puppet_dy = -17.5 * e_clamped + 4.2 * breath
        cam_dx += math.sin(t_glob * 2.1 + cut_seed) * 6.5
        cam_deg += 2.25 * math.sin(t_glob * 3.3 + cut_seed * 2.1) * (0.30 + 0.70 * e_clamped)

    min_safe = fit_scale * 1.02
    sx = max(sx, min_safe)
    sy = max(sy, min_safe)

    theta = math.radians(cam_deg)
    c = math.cos(theta)
    s = math.sin(theta)
    src_cx, src_cy = sw * 0.5, sh * 0.5
    dst_cx, dst_cy = OUT_W * 0.5 + cam_dx, OUT_H * 0.5 + cam_dy + puppet_dy

    m = np.array(
        [
            [sx * c, -sx * s, dst_cx - (sx * c * src_cx - sx * s * src_cy)],
            [sy * s, sy * c, dst_cy - (sy * s * src_cx + sy * c * src_cy)],
        ],
        dtype=np.float32,
    )
    return cv2.warpAffine(
        src_bgr,
        m,
        (OUT_W, OUT_H),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _transition_blend(
    prev_bgr: np.ndarray,
    next_bgr: np.ndarray,
    u: float,
    style: str,
) -> np.ndarray:
    """Apply fast dynamic transition (whip slide H/V, zoom punch, or snap flash) across cut seams."""
    u = max(0.0, min(1.0, u))
    eu = _ease_in_out_cubic(u)

    if style in ("whip_left", "whip_right"):
        sign = -1.0 if style == "whip_left" else 1.0
        shift_prev = int(round(sign * eu * OUT_W))
        shift_next = int(round(-sign * (1.0 - eu) * OUT_W))
        blur_px = max(1, int(round(math.sin(u * math.pi) * 28.0)))
        canvas = np.empty_like(next_bgr)

        m_out = np.float32([[1, 0, shift_prev], [0, 1, 0]])
        m_in = np.float32([[1, 0, shift_next], [0, 1, 0]])
        p_warped = cv2.warpAffine(prev_bgr, m_out, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)
        n_warped = cv2.warpAffine(next_bgr, m_in, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)

        split_x = max(0, min(OUT_W, int(round(OUT_W * (1.0 - eu))) if sign < 0 else int(round(OUT_W * eu))))
        if sign < 0:
            canvas[:, :split_x] = p_warped[:, :split_x]
            canvas[:, split_x:] = n_warped[:, split_x:]
        else:
            canvas[:, :split_x] = n_warped[:, :split_x]
            canvas[:, split_x:] = p_warped[:, split_x:]

        if blur_px > 2:
            canvas = cv2.blur(canvas, (blur_px, 1))
        return canvas

    if style in ("whip_up", "whip_down"):
        sign = -1.0 if style == "whip_up" else 1.0
        shift_prev = int(round(sign * eu * OUT_H))
        shift_next = int(round(-sign * (1.0 - eu) * OUT_H))
        blur_py = max(1, int(round(math.sin(u * math.pi) * 32.0)))
        canvas = np.empty_like(next_bgr)

        m_out = np.float32([[1, 0, 0], [0, 1, shift_prev]])
        m_in = np.float32([[1, 0, 0], [0, 1, shift_next]])
        p_warped = cv2.warpAffine(prev_bgr, m_out, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)
        n_warped = cv2.warpAffine(next_bgr, m_in, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)

        split_y = max(0, min(OUT_H, int(round(OUT_H * (1.0 - eu))) if sign < 0 else int(round(OUT_H * eu))))
        if sign < 0:
            canvas[:split_y, :] = p_warped[:split_y, :]
            canvas[split_y:, :] = n_warped[split_y:, :]
        else:
            canvas[:split_y, :] = n_warped[:split_y, :]
            canvas[split_y:, :] = p_warped[split_y:, :]

        if blur_py > 2:
            canvas = cv2.blur(canvas, (1, blur_py))
        return canvas

    if style == "zoom_punch":
        s_out = 1.0 + 0.28 * eu
        s_in = 1.24 - 0.24 * eu
        m_out = cv2.getRotationMatrix2D((OUT_W * 0.5, OUT_H * 0.5), 0.0, s_out)
        m_in = cv2.getRotationMatrix2D((OUT_W * 0.5, OUT_H * 0.5), 0.0, s_in)
        p_zoom = cv2.warpAffine(prev_bgr, m_out, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)
        n_zoom = cv2.warpAffine(next_bgr, m_in, (OUT_W, OUT_H), borderMode=cv2.BORDER_REPLICATE)
        mixed = cv2.addWeighted(p_zoom, 1.0 - eu, n_zoom, eu, 0.0)
        flash = math.sin(u * math.pi) * 32.0
        if flash > 1.0:
            mixed = np.clip(mixed.astype(np.float32) + flash, 0, 255).astype(np.uint8)
        return mixed

    # flash_pop: quick punchy white highlight fade + scale pop
    mixed = cv2.addWeighted(prev_bgr, 1.0 - eu, next_bgr, eu, 0.0)
    flash = math.sin(u * math.pi) * 36.0
    if flash > 1.0:
        mixed = np.clip(mixed.astype(np.float32) + flash, 0, 255).astype(np.uint8)
    return mixed


def _get_raw_frame(
    bank: AssetBank,
    seg: dict[str, Any],
    f_idx: int,
    visemes: list[str],
    blinks: list[bool],
    norm_e: np.ndarray,
) -> np.ndarray:
    s_f = seg["start_frame"]
    kind = seg["kind"]
    motion = seg["motion"]
    path = seg["path"]
    pose_key = seg["pose_key"]
    c_idx = seg["idx"]
    cut_len = seg["end_frame"] - s_f
    local_idx = f_idx - s_f
    energy = float(norm_e[f_idx])

    if kind == "pose_anim":
        sprites = bank.get_pose_sprites(path, pose_key)
        key = f"{visemes[f_idx]}_blink" if blinks[f_idx] else visemes[f_idx]
        src = sprites[key]
        is_puppet = True
    elif kind == "loop_mp4":
        src = bank.get_loop_frame(path, local_idx)
        is_puppet = False
    else:
        src = bank.get_static_image(path)
        is_puppet = False

    return _transform_frame(
        src,
        motion=motion,
        local_idx=local_idx,
        cut_frames=cut_len,
        energy=energy,
        is_puppet=is_puppet,
        cut_seed=c_idx + 1,
        global_idx=f_idx,
    )


def build_sfx_track(
    project_root: Path,
    cut_schedule: list[dict[str, Any]],
    total_dur: float,
    out_wav: Path,
    extra_cues: list[tuple[float, str]] | None = None,
) -> Path | None:
    """Place punchy cartoon SFX at transition points & card reveals with anti-clutter spacing."""
    sfx_dir = project_root / "brand" / "sfx"
    loaded: dict[str, np.ndarray] = {}
    for name in ("whoosh", "pop", "ding", "boom"):
        p = sfx_dir / f"{name}.wav"
        if p.exists():
            arr, sr = _load_wav_mono(p)
            loaded[name] = _resample_audio(arr, sr, SFX_SR)
    if not loaded:
        return None

    mix = np.zeros(max(1, int(round(total_dur * SFX_SR))), dtype=np.float32)
    last_sfx_t = -10.0
    placed_times: list[float] = []

    for idx, cut in enumerate(cut_schedule):
        t0 = float(cut["t_start"])
        cue = (cut.get("sfx") or "").strip().lower()
        if not cue:
            kind = cut["kind"]
            motion = cut["motion"]
            if idx == 0:
                cue = "pop"
                t0 = 0.04
            elif kind == "loop_mp4":
                cue = "whoosh"
            elif motion == "shake_angry":
                cue = "boom"
            elif kind == "image" and (idx % 2 == 0):
                cue = "pop" if (idx % 4 != 0) else "ding"

        if cue not in loaded:
            continue
        if idx > 0 and (t0 - last_sfx_t) < 0.75 and not cut.get("sfx"):
            continue

        fx = loaded[cue]
        gain_map = {"whoosh": 0.42, "pop": 0.40, "ding": 0.34, "boom": 0.44}
        gain = gain_map.get(cue, 0.38)
        start_sample = max(0, int(round(t0 * SFX_SR)))
        end_sample = min(len(mix), start_sample + len(fx))
        if end_sample > start_sample:
            mix[start_sample:end_sample] += fx[: end_sample - start_sample] * gain
            last_sfx_t = t0
            placed_times.append(t0)

    for raw_t, raw_cue in (extra_cues or []):
        cue = (raw_cue or "pop").strip().lower()
        if cue not in loaded:
            continue
        t0 = float(raw_t)
        if any(abs(t0 - pt) < 0.55 for pt in placed_times):
            continue
        fx = loaded[cue]
        start_sample = max(0, int(round(t0 * SFX_SR)))
        end_sample = min(len(mix), start_sample + len(fx))
        if end_sample > start_sample:
            mix[start_sample:end_sample] += fx[: end_sample - start_sample] * 0.32
            placed_times.append(t0)

    if float(np.abs(mix).max()) < 1e-5:
        return None

    mix = np.tanh(mix * 1.05).astype(np.float32)
    _save_wav_mono(out_wav, mix, SFX_SR)
    return out_wav


def _norm_he(token: str) -> str:
    return re.sub(r"[^\w\u0590-\u05FF]", "", token).strip()


def find_phrase_time(
    phrase: str,
    aligned_words: list[dict[str, Any]] | None,
    speed_factor: float,
    audio_delay_s: float,
    search_from_s: float = 0.0,
) -> float | None:
    """Locate the exact spoken start time (in final video seconds) of a verbatim Hebrew phrase."""
    if not phrase or not aligned_words:
        return None
    target_tokens = [_norm_he(t) for t in phrase.split() if _norm_he(t)]
    if not target_tokens:
        return None

    word_norms = [_norm_he(str(w.get("text", ""))) for w in aligned_words]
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
        if score > best_score and score >= 0.65:
            best_score = score
            best_t = max(0.0, t_i - 0.06)
            if score >= 0.99:
                return best_t
    return best_t


def _compute_span_boundaries(
    span_cuts: list[dict[str, Any]],
    t_start: float,
    t_end: float,
    aligned_words: list[dict[str, Any]] | None = None,
    speed_factor: float = 1.0,
    audio_delay_s: float = 0.14,
) -> list[tuple[float, float]]:
    """Compute (start_s, end_s) inside a fixed [t_start, t_end] span using anchors + weights."""
    n = len(span_cuts)
    if n == 0:
        return []
    if n == 1:
        return [(t_start, max(t_start + 0.2, t_end))]

    weights = [
        max(0.2, float(c.get("weight") or ((float(c["end_s"]) - float(c["start_s"])) if "end_s" in c else 1.0)))
        for c in span_cuts
    ]

    anchored_t: dict[int, float] = {0: t_start}
    if aligned_words:
        min_gap_per_cut = min(0.62, max(0.22, (t_end - t_start) / float(max(2, n * 2))))
        last_anchor_idx = 0
        last_anchor_t = t_start
        for idx in range(1, n):
            phrase = str(span_cuts[idx].get("anchor_phrase") or "").strip()
            if not phrase:
                continue
            gap_slots = idx - last_anchor_idx
            min_allowed_t = last_anchor_t + gap_slots * min_gap_per_cut
            rem_slots = n - idx
            max_allowed_t = t_end - rem_slots * min_gap_per_cut
            if min_allowed_t >= max_allowed_t:
                continue
            t_found = find_phrase_time(
                phrase,
                aligned_words,
                speed_factor,
                audio_delay_s,
                search_from_s=max(t_start + 0.25, last_anchor_t + 0.25),
            )
            if t_found is not None and t_found <= t_end + 0.4:
                clamped_t = max(min_allowed_t, min(max_allowed_t, t_found))
                anchored_t[idx] = clamped_t
                last_anchor_idx = idx
                last_anchor_t = clamped_t

    anchors_sorted = sorted(anchored_t.items())
    starts = [t_start] * n
    for seg_i, (left_idx, left_t) in enumerate(anchors_sorted):
        if seg_i + 1 < len(anchors_sorted):
            right_idx, right_t = anchors_sorted[seg_i + 1]
        else:
            right_idx, right_t = n, t_end

        span_t = max(0.2, right_t - left_t)
        span_weights = weights[left_idx:right_idx]
        w_sum = sum(span_weights) or 1.0
        cur_t = left_t
        for k, w in enumerate(span_weights):
            starts[left_idx + k] = cur_t
            cur_t += span_t * (w / w_sum)

    bounds: list[tuple[float, float]] = []
    for i in range(n):
        t0 = starts[i]
        t1 = starts[i + 1] if i + 1 < n else t_end
        bounds.append((t0, max(t0 + 0.2, t1)))
    return bounds


def compute_cut_boundaries(
    cuts: list[dict[str, Any]],
    total_dur: float,
    aligned_words: list[dict[str, Any]] | None = None,
    speed_factor: float = 1.0,
    audio_delay_s: float = 0.14,
    turn_spans: list[dict[str, Any]] | None = None,
) -> list[tuple[float, float]]:
    """
    Compute (start_s, end_s) for each cut.
    In dialogue mode (when turn_spans is provided and cuts tag turn_index), each speaker turn
    is locked to its sample-exact audio boundary so Ori & Dod Wiki lip-sync never bleed across turns.
    """
    n = len(cuts)
    if n == 0:
        return []

    if turn_spans and all("turn_index" in c for c in cuts):
        turn_windows: dict[int, tuple[float, float]] = {}
        num_turns = len(turn_spans)
        for idx_t, ts in enumerate(turn_spans):
            ti = int(ts.get("turn_index", idx_t))
            raw0 = float(ts["raw_start_s"])
            raw1 = float(ts["raw_end_s"])
            out0 = 0.0 if idx_t == 0 else max(0.0, (raw0 / max(0.25, speed_factor)) + audio_delay_s - 0.04)
            out1 = total_dur if idx_t == num_turns - 1 else max(
                out0 + 0.25,
                (raw1 / max(0.25, speed_factor)) + audio_delay_s + 0.03,
            )
            turn_windows[ti] = (out0, out1)

        out_bounds: list[tuple[float, float]] = [(0.0, total_dur)] * n
        cursor = 0
        while cursor < n:
            ti = int(cuts[cursor]["turn_index"])
            end_grp = cursor + 1
            while end_grp < n and int(cuts[end_grp]["turn_index"]) == ti:
                end_grp += 1
            w0, w1 = turn_windows.get(ti, (0.0, total_dur))
            turn_words = (
                [w for w in aligned_words if w.get("turn_index") == ti]
                if aligned_words
                else None
            )
            sub_bounds = _compute_span_boundaries(
                cuts[cursor:end_grp],
                w0,
                w1,
                aligned_words=turn_words or aligned_words,
                speed_factor=speed_factor,
                audio_delay_s=audio_delay_s,
            )
            for offset, b in enumerate(sub_bounds):
                out_bounds[cursor + offset] = b
            cursor = end_grp
        return out_bounds

    return _compute_span_boundaries(
        cuts,
        0.0,
        total_dur,
        aligned_words=aligned_words,
        speed_factor=speed_factor,
        audio_delay_s=audio_delay_s,
    )


def render_animated_reel(
    ffmpeg_bin: str,
    ffprobe_bin: str,
    cuts: list[dict],
    narration_wav: Path,
    theme_mp3: Path,
    ass_path: Path,
    out_mp4: Path,
    audio_delay_s: float = 0.15,
    tail_s: float = 0.6,
    speed_factor: float = 1.12,
    project_root: Path | None = None,
    overlay_webm: Path | None = None,
    extra_sfx_cues: list[tuple[float, str]] | None = None,
    aligned_words: list[dict[str, Any]] | None = None,
    turn_spans: list[dict[str, Any]] | None = None,
) -> float:
    """
    Render full 9:16 30fps cartoon-animated Reel MP4 via rawvideo pipe:
    - Crisp pixel-locked sprite lip-sync ('closed'|'mid'|'wide') + eye blinks
    - Word-anchored scene cuts matching spoken phrases + dynamic camera glides & whip transitions
    - Optional transparent HyperFrames WebM overlay (or RTL ASS captions fallback) + SFX + music
    """
    root = project_root or Path(__file__).resolve().parent.parent
    norm_e, visemes, blinks, total_dur = analyze_narration_lip_sync(
        narration_wav=narration_wav,
        audio_delay_s=audio_delay_s,
        tail_s=tail_s,
        speed_factor=speed_factor,
        fps=FPS,
    )
    total_frames = len(visemes)
    bank = AssetBank(root, ffmpeg_bin)

    cut_bounds = compute_cut_boundaries(
        cuts,
        total_dur,
        aligned_words=aligned_words,
        speed_factor=speed_factor,
        audio_delay_s=audio_delay_s,
        turn_spans=turn_spans,
    )

    cut_schedule: list[dict[str, Any]] = []
    frame_cursor = 0
    sub_idx = 0
    for idx, (c, (_, t_end)) in enumerate(zip(cuts, cut_bounds)):
        if idx == len(cuts) - 1:
            end_frame = total_frames
        else:
            target_frame = int(round(t_end * FPS))
            end_frame = min(total_frames - (len(cuts) - 1 - idx), max(frame_cursor + 1, target_frame))
        end_frame = max(frame_cursor + 1, end_frame)

        kind, resolved_path, pose_key = bank.resolve_asset(c["image"])
        span = end_frame - frame_cursor
        base_motion = c.get("motion", "zoom_in")
        base_sfx = c.get("sfx", "")

        # Auto sub-cut long holds (> 2.35s) into punch-in kinetic reframing ($0 extra API cost)
        if span >= int(round(2.35 * FPS)):
            mid_frame = frame_cursor + max(int(round(1.15 * FPS)), int(round(span * 0.54)))
            if end_frame - mid_frame >= int(round(0.9 * FPS)):
                alt_motion = "punch_tight" if base_motion != "shake_angry" else "pan_left"
                cut_schedule.append(
                    {
                        "idx": sub_idx,
                        "start_frame": frame_cursor,
                        "end_frame": mid_frame,
                        "t_start": frame_cursor / float(FPS),
                        "kind": kind,
                        "path": resolved_path,
                        "pose_key": pose_key,
                        "motion": base_motion,
                        "sfx": base_sfx,
                        "is_subcut": False,
                    }
                )
                sub_idx += 1
                cut_schedule.append(
                    {
                        "idx": sub_idx,
                        "start_frame": mid_frame,
                        "end_frame": end_frame,
                        "t_start": mid_frame / float(FPS),
                        "kind": kind,
                        "path": resolved_path,
                        "pose_key": pose_key,
                        "motion": alt_motion,
                        "sfx": "pop" if not base_sfx else "",
                        "is_subcut": True,
                    }
                )
                sub_idx += 1
                frame_cursor = end_frame
                continue

        cut_schedule.append(
            {
                "idx": sub_idx,
                "start_frame": frame_cursor,
                "end_frame": end_frame,
                "t_start": frame_cursor / float(FPS),
                "kind": kind,
                "path": resolved_path,
                "pose_key": pose_key,
                "motion": base_motion,
                "sfx": base_sfx,
                "is_subcut": False,
            }
        )
        sub_idx += 1
        frame_cursor = end_frame

    sfx_wav = out_mp4.parent / "sfx_track.wav"
    built_sfx = build_sfx_track(root, cut_schedule, total_dur, sfx_wav, extra_cues=extra_sfx_cues)

    rel_ass = ass_path.relative_to(root).as_posix()
    has_theme = theme_mp3.exists()
    use_overlay = overlay_webm is not None and overlay_webm.exists() and overlay_webm.stat().st_size > 1024

    cmd = [
        ffmpeg_bin,
        "-nostats",
        "-loglevel",
        "warning",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{OUT_W}x{OUT_H}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-i",
        str(narration_wav),
    ]
    next_idx = 2
    ov_idx = None
    if use_overlay:
        cmd += ["-c:v", "libvpx-vp9", "-i", str(overlay_webm)]
        ov_idx = next_idx
        next_idx += 1

    sfx_idx = None
    if built_sfx is not None:
        cmd += ["-i", str(built_sfx)]
        sfx_idx = next_idx
        next_idx += 1

    theme_idx = None
    if has_theme:
        cmd += ["-stream_loop", "-1", "-i", str(theme_mp3)]
        theme_idx = next_idx
        next_idx += 1

    delay_ms = int(round(audio_delay_s * 1000))
    tempo_filter = f"atempo={speed_factor:.3f}," if abs(speed_factor - 1.0) > 0.001 else ""

    if ov_idx is not None:
        v_filter = f"[0:v][{ov_idx}:v]overlay=0:0:eof_action=pass:format=auto[vout]"
    else:
        v_filter = f"[0:v]ass={rel_ass}[vout]"

    a_filters = [
        f"[1:a]{tempo_filter}adelay={delay_ms}|{delay_ms},apad=whole_dur={total_dur:.3f},volume=1.42[va]"
    ]
    mix_labels = ["[va]"]

    if sfx_idx is not None:
        a_filters.append(f"[{sfx_idx}:a]apad=whole_dur={total_dur:.3f},volume=0.88[vsfx]")
        mix_labels.append("[vsfx]")

    if theme_idx is not None:
        a_filters.append(
            f"[{theme_idx}:a]atrim=duration={total_dur:.3f},asetpts=PTS-STARTPTS,"
            f"volume=0.09,afade=t=in:st=0:d=0.4,afade=t=out:st={max(0.0, total_dur - 1.0):.3f}:d=1.0[vm]"
        )
        mix_labels.append("[vm]")

    if len(mix_labels) > 1:
        a_filters.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2,"
            f"alimiter=limit=0.95[aout]"
        )
    else:
        a_filters.append("[va]alimiter=limit=0.95[aout]")

    filter_complex = ";".join([v_filter] + a_filters)
    cmd += [
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        "-t",
        f"{total_dur:.3f}",
        str(out_mp4),
    ]

    overlay_tag = " + HyperFrames WebM" if use_overlay else " + ASS captions"
    print(
        f"Rendering crisp cartoon sprite Reel ({len(cut_schedule)} cuts{overlay_tag}, {total_frames} frames @ {FPS}fps, {total_dur:.2f}s)..."
    )
    proc = subprocess.Popen(
        cmd,
        cwd=str(root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None

    trans_len = 6
    whip_cycle = ("whip_left", "whip_up", "whip_right", "whip_down")
    try:
        for idx, seg in enumerate(cut_schedule):
            s_f = seg["start_frame"]
            e_f = seg["end_frame"]
            cut_len = e_f - s_f
            prev_seg = cut_schedule[idx - 1] if idx > 0 else None

            trans_style = whip_cycle[idx % len(whip_cycle)]
            if prev_seg is not None:
                sfx_tag = (seg.get("sfx") or "").lower()
                if seg.get("is_subcut") or sfx_tag == "boom" or seg.get("motion") == "shake_angry":
                    trans_style = "zoom_punch"
                elif sfx_tag == "whoosh" or seg["kind"] != prev_seg["kind"]:
                    trans_style = whip_cycle[idx % len(whip_cycle)]
                elif idx % 3 == 0:
                    trans_style = "flash_pop"

            do_trans = min(trans_len, max(0, cut_len - 2)) if (prev_seg is not None and cut_len >= 6) else 0

            for f in range(s_f, e_f):
                frame = _get_raw_frame(bank, seg, f, visemes, blinks, norm_e)
                local_idx = f - s_f
                if do_trans > 0 and local_idx < do_trans and prev_seg is not None:
                    prev_frame = _get_raw_frame(bank, prev_seg, f, visemes, blinks, norm_e)
                    u_t = (local_idx + 1) / float(do_trans + 1)
                    frame = _transition_blend(prev_frame, frame, u_t, trans_style)
                proc.stdin.write(frame.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass

    _, stderr_bytes = proc.communicate()
    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace")
        raise RuntimeError(f"FFmpeg render failed:\n{err_text[-1800:]}")

    return total_dur
