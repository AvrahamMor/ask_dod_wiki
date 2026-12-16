#!/usr/bin/env python3
"""
30 FPS pixel-locked cartoon sprite lip-sync, eye-blink & SFX compositor
for 'תשאלו את דוד ויקי' (@ask.dod.wiki).
Crisp 100% stylized 3D artwork with calm voice-synced mouth states and zero screen shake.
"""

from __future__ import annotations

import math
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

        if "brand/poses/" in rel_norm:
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


def _transform_frame(
    src_bgr: np.ndarray,
    motion: str,
    local_idx: int,
    cut_frames: int,
    energy: float,
    is_puppet: bool,
    cut_seed: int,
) -> np.ndarray:
    """
    Single-pass affine transform applying calm camera glides (zoom/pan) and gentle speech poise
    with zero jarring screen shake.
    """
    sh, sw = src_bgr.shape[:2]
    u = local_idx / float(max(1, cut_frames - 1))
    fit_scale = max(OUT_W / float(sw), OUT_H / float(sh))

    cam_zoom = 1.0
    cam_dx = 0.0
    cam_dy = 0.0
    cam_deg = 0.0

    if motion == "zoom_in":
        cam_zoom = 1.005 + 0.042 * _ease_out_cubic(u)
    elif motion == "zoom_out":
        cam_zoom = 1.048 - 0.042 * u
    elif motion == "pan_right":
        cam_zoom = 1.055
        cam_dx = (0.018 - 0.036 * u) * OUT_W
    elif motion == "pan_left":
        cam_zoom = 1.055
        cam_dx = (-0.018 + 0.036 * u) * OUT_W
    elif motion == "shake_angry":
        cam_zoom = 1.01 + 0.052 * _ease_out_cubic(u)
        if local_idx < 8:
            decay = (1.0 - local_idx / 8.0) ** 2
            cam_dx = math.sin(local_idx * 1.6 + cut_seed) * 2.0 * decay
            cam_dy = math.cos(local_idx * 1.9 + cut_seed) * 1.5 * decay
            cam_deg = math.sin(local_idx * 1.3) * 0.20 * decay
    else:
        cam_zoom = 1.005 + 0.038 * u

    sx = fit_scale * cam_zoom
    sy = sx
    puppet_dy = 0.0

    if is_puppet:
        e_clamped = min(energy, 1.0)
        stretch = 0.004 * e_clamped
        sy *= 1.0 + stretch
        sx *= 1.0 - stretch * 0.4
        puppet_dy = -1.6 * e_clamped
        if e_clamped > 0.08:
            cam_deg += 0.16 * math.sin((local_idx + cut_seed * 5) * 0.10)

    min_safe = fit_scale * 1.015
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


def build_sfx_track(
    project_root: Path,
    cut_schedule: list[dict[str, Any]],
    total_dur: float,
    out_wav: Path,
) -> Path | None:
    """Place punchy cartoon SFX at transition points with anti-clutter spacing."""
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
        if idx > 0 and (t0 - last_sfx_t) < 0.85 and not cut.get("sfx"):
            continue

        fx = loaded[cue]
        gain_map = {"whoosh": 0.42, "pop": 0.40, "ding": 0.34, "boom": 0.44}
        gain = gain_map.get(cue, 0.38)
        start_sample = max(0, int(round(t0 * SFX_SR)))
        end_sample = min(len(mix), start_sample + len(fx))
        if end_sample > start_sample:
            mix[start_sample:end_sample] += fx[: end_sample - start_sample] * gain
            last_sfx_t = t0

    if float(np.abs(mix).max()) < 1e-5:
        return None

    mix = np.tanh(mix * 1.05).astype(np.float32)
    _save_wav_mono(out_wav, mix, SFX_SR)
    return out_wav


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
) -> float:
    """
    Render full 9:16 30fps cartoon-animated Reel MP4 via rawvideo pipe:
    - Crisp pixel-locked sprite lip-sync ('closed'|'quarter'|'mid'|'wide') + eye blinks
    - Calm camera glides + comic scenes + procedural SFX + RTL ASS captions + background music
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

    weights = [max(0.2, float(c.get("weight", 1.0))) for c in cuts]
    weight_sum = sum(weights)

    cut_schedule: list[dict[str, Any]] = []
    frame_cursor = 0
    for idx, (c, w) in enumerate(zip(cuts, weights)):
        if idx == len(cuts) - 1:
            end_frame = total_frames
        else:
            count = max(1, int(round(total_frames * (w / weight_sum))))
            end_frame = min(total_frames - (len(cuts) - 1 - idx), frame_cursor + count)
        end_frame = max(frame_cursor + 1, end_frame)

        kind, resolved_path, pose_key = bank.resolve_asset(c["image"])
        cut_schedule.append(
            {
                "idx": idx,
                "start_frame": frame_cursor,
                "end_frame": end_frame,
                "t_start": frame_cursor / float(FPS),
                "kind": kind,
                "path": resolved_path,
                "pose_key": pose_key,
                "motion": c.get("motion", "zoom_in"),
                "sfx": c.get("sfx", ""),
            }
        )
        frame_cursor = end_frame

    sfx_wav = out_mp4.parent / "sfx_track.wav"
    built_sfx = build_sfx_track(root, cut_schedule, total_dur, sfx_wav)

    rel_ass = ass_path.relative_to(root).as_posix()
    has_theme = theme_mp3.exists()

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

    print(
        f"Rendering crisp cartoon sprite Reel ({len(cut_schedule)} cuts, {total_frames} frames @ {FPS}fps, {total_dur:.2f}s)..."
    )
    proc = subprocess.Popen(
        cmd,
        cwd=str(root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None

    try:
        for seg in cut_schedule:
            s_f = seg["start_frame"]
            e_f = seg["end_frame"]
            cut_len = e_f - s_f
            kind = seg["kind"]
            motion = seg["motion"]
            path = seg["path"]
            pose_key = seg["pose_key"]
            c_idx = seg["idx"]

            if kind == "pose_anim":
                sprites = bank.get_pose_sprites(path, pose_key)
                for f in range(s_f, e_f):
                    key = f"{visemes[f]}_blink" if blinks[f] else visemes[f]
                    frame = _transform_frame(
                        sprites[key],
                        motion=motion,
                        local_idx=f - s_f,
                        cut_frames=cut_len,
                        energy=float(norm_e[f]),
                        is_puppet=True,
                        cut_seed=c_idx + 1,
                    )
                    proc.stdin.write(frame.tobytes())
            elif kind == "loop_mp4":
                for f in range(s_f, e_f):
                    raw_frame = bank.get_loop_frame(path, f - s_f)
                    frame = _transform_frame(
                        raw_frame,
                        motion=motion,
                        local_idx=f - s_f,
                        cut_frames=cut_len,
                        energy=float(norm_e[f]),
                        is_puppet=False,
                        cut_seed=c_idx + 1,
                    )
                    proc.stdin.write(frame.tobytes())
            else:
                img = bank.get_static_image(path)
                for f in range(s_f, e_f):
                    frame = _transform_frame(
                        img,
                        motion=motion,
                        local_idx=f - s_f,
                        cut_frames=cut_len,
                        energy=float(norm_e[f]),
                        is_puppet=False,
                        cut_seed=c_idx + 1,
                    )
                    proc.stdin.write(frame.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass

    _, stderr_bytes = proc.communicate()
    if proc.returncode != 0:
        err_text = stderr_bytes.decode("utf-8", errors="replace")
        raise RuntimeError(f"FFmpeg render failed:\n{err_text[-1800:]}")

    return total_dur
