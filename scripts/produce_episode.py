#!/usr/bin/env python3
"""
Reusable production pipeline for 'תשאלו את דוד ויקי' (@ask.dod.wiki) Instagram Reels / Shorts.
Supports low-cost 'image_animated' mode (reusable poses + cheap 1K 9:16 images + FFmpeg zoom/pan/shake)
as well as optional 'video' mode (Gemini Omni 1.2 Flash).
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from google import genai
from google.genai import types


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from anim_renderer import render_animated_reel
from hyperframes_overlay import render_hyperframes_overlay


def ensure_api_key() -> str:
    """Resolve GEMINI_API_KEY from process env or Windows User registry without storing secrets in files."""
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        return key
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                val, _ = winreg.QueryValueEx(k, "GEMINI_API_KEY")
                if val:
                    os.environ["GEMINI_API_KEY"] = val
                    return val
        except OSError:
            pass
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")


def find_ffmpeg_tools() -> tuple[str, str]:
    """Locate ffmpeg and ffprobe binaries reliably across shells."""
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if ffmpeg_bin and ffprobe_bin:
        return ffmpeg_bin, ffprobe_bin

    if sys.platform == "win32":
        winget_root = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        matches = list(winget_root.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")) + list(
            winget_root.glob("Gyan.FFmpeg*/*/*/bin/ffmpeg.exe")
        )
        for m in matches:
            probe = m.with_name("ffprobe.exe")
            if m.exists() and probe.exists():
                return str(m), str(probe)

    raise RuntimeError("ffmpeg / ffprobe not found. Please install Gyan.FFmpeg.")


def load_config() -> dict:
    """Load brand configuration."""
    return json.loads((PROJECT_ROOT / "brand" / "config.json").read_text(encoding="utf-8"))


def get_client(timeout_ms: int = 600_000) -> genai.Client:
    """Create v1beta Gemini client."""
    ensure_api_key()
    return genai.Client(http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_ms))


def get_media_duration(ffprobe_bin: str, media_path: Path) -> float:
    """Return duration in seconds using ffprobe."""
    out = subprocess.check_output(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        text=True,
    ).strip()
    return float(out)


def upload_and_wait(client: genai.Client, file_path: Path) -> object:
    """Upload a local asset to the Gemini Files API and wait until ACTIVE."""
    uploaded = client.files.upload(file=str(file_path))
    while getattr(getattr(uploaded, "state", None), "name", str(getattr(uploaded, "state", ""))) == "PROCESSING":
        time.sleep(1.5)
        uploaded = client.files.get(name=uploaded.name)
    state_name = getattr(getattr(uploaded, "state", None), "name", str(getattr(uploaded, "state", "")))
    if state_name == "FAILED":
        raise RuntimeError(f"File upload failed for {file_path}: {getattr(uploaded, 'error', '')}")
    return uploaded


def generate_narration(client: genai.Client, config: dict, script_text: str, out_wav: Path, style: str | None = None) -> None:
    """Synthesize Dod Wiki Hebrew voiceover using his persistent Voice Design ID."""
    tts_style = style or (
        "cranky, irritated, raised impatient voice, comedic anger and exasperation, "
        "snappy sarcastic Israeli uncle ranting humorously"
    )
    interaction = client.interactions.create(
        model=config["voice_model"],
        input=[
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": script_text,
                        "annotations": [{"type": "speech_metadata", "style": tts_style}],
                    }
                ],
            }
        ],
        response_format={"type": "audio"},
        generation_config={"speech_config": [{"voice": config["voice_id"]}]},
    )
    if not interaction.output_audio or not interaction.output_audio.data:
        raise RuntimeError("TTS interaction returned no audio.")
    out_wav.write_bytes(base64.b64decode(interaction.output_audio.data))


def transcribe_words(client: genai.Client, config: dict, wav_path: Path, dump_path: Path) -> list[dict]:
    """Transcribe Hebrew narration with word-level timestamps."""
    uploaded = upload_and_wait(client, wav_path)
    resp = client.interactions.create(
        model=config["transcribe_model"],
        input=[{"type": "audio", "uri": uploaded.uri, "mime_type": uploaded.mime_type or "audio/wav"}],
        generation_config={
            "transcription_config": {
                "language_codes": ["he-IL"],
                "mode": {"type": "verbatim", "timestamp_granularities": ["word"]},
            }
        },
    )
    dump = resp.model_dump() if hasattr(resp, "model_dump") else {}
    dump_path.write_text(json.dumps(dump, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return extract_word_timings(dump)


def _parse_offset(val: str | float | int) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    return float(str(val).strip().rstrip("s"))


def extract_word_timings(dump: dict) -> list[dict]:
    """Extract word start/end timings from transcribe response dump."""
    words = []
    for step in dump.get("steps") or []:
        for item in step.get("content") or []:
            for ann in item.get("annotations") or []:
                if ann.get("type") == "word_info" and ann.get("text"):
                    words.append(
                        {
                            "text": ann["text"],
                            "start": _parse_offset(ann.get("start_offset", "0s")),
                            "end": _parse_offset(ann.get("end_offset", "0s")),
                        }
                    )
    return words


def align_script_to_timings(script_text: str, asr_words: list[dict]) -> list[dict]:
    """
    Replace ASR typos/homophones with exact spelled script tokens while keeping spoken timestamps.
    """
    clean_script = re.sub(r"<[^>]+>", " ", script_text)
    clean_script = clean_script.replace("—", " ").replace("–", " ")
    script_tokens = [t for t in clean_script.split() if re.search(r"[\w\u0590-\u05FF]", t)]
    asr_tokens = [w["text"] for w in asr_words]

    if not asr_words:
        return []

    def norm(s: str) -> str:
        return re.sub(r"[^\w\u0590-\u05FF]", "", s)

    sm = difflib.SequenceMatcher(a=[norm(t) for t in asr_tokens], b=[norm(t) for t in script_tokens])
    aligned = [dict(w) for w in asr_words]
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("equal", "replace") and (i2 - i1) == (j2 - j1):
            for offset in range(i2 - i1):
                aligned[i1 + offset]["text"] = script_tokens[j1 + offset]
    return aligned


def format_ass_time(seconds: float) -> str:
    """Format seconds into ASS H:MM:SS.cc timestamp."""
    seconds = max(0.0, seconds)
    cs = int(round(seconds * 100))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def build_ass_subtitles(
    aligned_words: list[dict],
    hook_title: str,
    total_duration: float,
    out_ass: Path,
    audio_delay_s: float = 0.35,
    speed_factor: float = 1.0,
) -> None:
    """Build bold RTL-safe ASS captions + top hook banner synced to speed_factor."""
    scaled = [
        {
            "text": w["text"],
            "start": w["start"] / speed_factor,
            "end": w["end"] / speed_factor,
        }
        for w in aligned_words
    ]

    chunks = []
    cur = []
    for w in scaled:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            ends_sentence = cur[-1]["text"][-1] in ".?!,"
            if len(cur) >= 2 or ends_sentence or gap > 0.28:
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Arial,62,&H0000EAFF,&H00FFFFFF,&H00000000,&H99000000,-1,0,0,0,100,100,0,0,1,7,3,2,50,95,335,177
Style: Hook,Arial,46,&H0000EAFF,&H00FFFFFF,&H00000000,&HD8101622,-1,0,0,0,100,100,0,0,3,16,0,8,38,38,110,177
Style: Handle,Arial,26,&H42FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,3,0,7,36,36,44,177
Style: CtaFollow,Arial,34,&H00FFFFFF,&H00FFFFFF,&H00000000,&HD8152490,-1,0,0,0,100,100,0,0,3,12,0,2,40,40,125,177

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    hook_end = min(4.2, total_duration)
    hook_pop = r"{\fscx82\fscy82\t(0,85,\fscx106\fscy106)\t(85,170,\fscx100\fscy100)\fad(60,220)}"
    events.append(
        f"Dialogue: 1,{format_ass_time(0.0)},{format_ass_time(hook_end)},Hook,,0,0,0,,{hook_pop}\u200f{hook_title}\u200f"
    )
    events.append(
        f"Dialogue: 0,{format_ass_time(0.0)},{format_ass_time(total_duration)},Handle,,0,0,0,,@ask.dod.wiki"
    )
    if total_duration > 10.0:
        cta_start = max(0.0, total_duration - 5.2)
        cta_end = max(cta_start + 1.0, total_duration - 0.08)
        cta_pop = r"{\fscx85\fscy85\t(0,95,\fscx105\fscy105)\t(95,180,\fscx100\fscy100)\fad(120,180)}"
        events.append(
            f"Dialogue: 1,{format_ass_time(cta_start)},{format_ass_time(cta_end)},CtaFollow,,0,0,0,,{cta_pop}\u200fשימו עוקב + שלחו לחבר!\u200f"
        )

    for idx, ch in enumerate(chunks):
        start_s = ch[0]["start"] + audio_delay_s
        end_s = ch[-1]["end"] + audio_delay_s + 0.12
        if idx + 1 < len(chunks):
            next_start = chunks[idx + 1][0]["start"] + audio_delay_s
            end_s = min(end_s, next_start - 0.02)
        end_s = max(start_s + 0.16, min(end_s, total_duration - 0.05))
        line = " ".join(w["text"] for w in ch)
        pop_tag = r"{\fscx86\fscy86\t(0,65,\fscx107\fscy107)\t(65,130,\fscx100\fscy100)}"
        events.append(
            f"Dialogue: 2,{format_ass_time(start_s)},{format_ass_time(end_s)},Caption,,0,0,0,,{pop_tag}\u200f{line}\u200f"
        )

    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")


def generate_topic_image(prompt: str, ref_b64: str, model_name: str, out_jpg: Path) -> Path:
    """Generate a 9:16 1K image with character consistency when Dod Wiki is featured (~$0.034/image)."""
    client = get_client(timeout_ms=300_000)
    uses_character = any(k in prompt.lower() for k in ("dod wiki", "caricature", "israeli uncle"))
    payload = (
        [{"type": "text", "text": prompt}, {"type": "image", "data": ref_b64, "mime_type": "image/jpeg"}]
        if uses_character
        else prompt
    )
    resp = client.interactions.create(
        model=model_name,
        input=payload,
        response_format={"type": "image", "aspect_ratio": "9:16", "image_size": "1K"},
    )
    if not resp.output_image or not resp.output_image.data:
        raise RuntimeError(f"No image returned for {out_jpg}")
    out_jpg.write_bytes(base64.b64decode(resp.output_image.data))
    print(f"[Image] Saved {out_jpg.name}")
    return out_jpg


def _zoompan_expr(motion: str, frames: int) -> str:
    n = max(1, frames - 1)
    if motion == "zoom_out":
        return f"z='1.12-0.12*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    if motion == "pan_right":
        return f"z='1.10':x='(iw-iw/zoom)*on/{n}':y='ih/2-(ih/zoom/2)'"
    if motion == "pan_left":
        return f"z='1.10':x='(iw-iw/zoom)*(1-on/{n})':y='ih/2-(ih/zoom/2)'"
    if motion == "shake_angry":
        return f"z='1.08+0.04*sin(on*0.5)':x='iw/2-(iw/zoom/2)+18*sin(on*0.85)':y='ih/2-(ih/zoom/2)+14*cos(on*1.1)'"
    # default zoom_in
    return f"z='1+0.12*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"


def render_image_animated_reel(
    ffmpeg_bin: str,
    ffprobe_bin: str,
    cuts: list[dict],
    narration_wav: Path,
    theme_mp3: Path,
    ass_path: Path,
    out_mp4: Path,
    audio_delay_s: float = 0.35,
    tail_s: float = 0.80,
    speed_factor: float = 1.0,
) -> float:
    """Animate still pose/topic images with smooth Ken Burns / shake cuts and mix narration + music."""
    raw_narr_dur = get_media_duration(ffprobe_bin, narration_wav)
    narr_dur = raw_narr_dur / speed_factor
    total_dur = narr_dur + audio_delay_s + tail_s

    # Compute duration of each cut so total matches total_dur seamlessly
    has_explicit_ends = all("end_s" in c and c["end_s"] is not None for c in cuts)
    cut_durations = []
    if has_explicit_ends:
        for idx, c in enumerate(cuts):
            start_t = float(c.get("start_s", 0.0 if idx == 0 else sum(cut_durations)))
            dur = max(0.8, float(c["end_s"]) - start_t)
            cut_durations.append(dur)
        if cut_durations:
            cut_durations[-1] = max(1.0, total_dur - sum(cut_durations[:-1]))
    else:
        weights = [max(0.5, float(c.get("weight", c.get("duration", 1.0)))) for c in cuts]
        w_sum = sum(weights) or 1.0
        cut_durations = [total_dur * (w / w_sum) for w in weights]
    actual_video_dur = sum(cut_durations)

    rel_ass = ass_path.relative_to(PROJECT_ROOT).as_posix()

    cmd = [ffmpeg_bin, "-y"]
    for c in cuts:
        img_path = PROJECT_ROOT / c["image"]
        if not img_path.exists():
            raise FileNotFoundError(f"Missing image asset: {img_path}")
        cmd += ["-i", str(img_path)]
    cmd += ["-i", str(narration_wav)]
    has_theme = theme_mp3.exists()
    if has_theme:
        cmd += ["-stream_loop", "-1", "-i", str(theme_mp3)]

    fps = 30
    v_filters = []
    concat_inputs = []
    for i, (c, dur) in enumerate(zip(cuts, cut_durations)):
        frames = max(1, int(round(dur * fps)))
        zp = _zoompan_expr(c.get("motion", "zoom_in"), frames)
        v_filters.append(
            f"[{i}:v]scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,setsar=1,"
            f"zoompan={zp}:d={frames}:s=720x1280:fps={fps},"
            f"trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}]"
        )
        concat_inputs.append(f"[v{i}]")

    v_filters.append(f"{''.join(concat_inputs)}concat=n={len(cuts)}:v=1:a=0[vcat]")
    v_filters.append(f"[vcat]ass={rel_ass}[vout]")

    narr_idx = len(cuts)
    delay_ms = int(round(audio_delay_s * 1000))
    tempo_filter = f"atempo={speed_factor:.3f}," if abs(speed_factor - 1.0) > 0.001 else ""
    if has_theme:
        theme_idx = narr_idx + 1
        a_filters = [
            f"[{narr_idx}:a]{tempo_filter}adelay={delay_ms}|{delay_ms},apad=whole_dur={actual_video_dur:.3f},volume=1.38[va]",
            f"[{theme_idx}:a]atrim=duration={actual_video_dur:.3f},asetpts=PTS-STARTPTS,"
            f"volume=0.10,afade=t=in:st=0:d=0.4,afade=t=out:st={max(0.0, actual_video_dur - 1.0):.3f}:d=1.0[vm]",
            "[va][vm]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.95[aout]",
        ]
    else:
        a_filters = [
            f"[{narr_idx}:a]{tempo_filter}adelay={delay_ms}|{delay_ms},apad=whole_dur={actual_video_dur:.3f},volume=1.38[aout]"
        ]

    filter_complex = ";".join(v_filters + a_filters)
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
        f"{actual_video_dur:.3f}",
        str(out_mp4),
    ]

    print(f"Rendering animated Reel MP4 ({len(cuts)} cuts, {actual_video_dur:.2f}s)...")
    proc = subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg render failed:\n{proc.stderr[-1500:]}")
    return actual_video_dur


def extract_previews(ffmpeg_bin: str, mp4_path: Path, out_dir: Path, total_dur: float) -> list[Path]:
    """Extract 4 preview frames across the rendered Reel for visual inspection."""
    stamps = [1.5, total_dur * 0.35, total_dur * 0.65, max(0.5, total_dur - 2.0)]
    out_paths = []
    for idx, ts in enumerate(stamps, 1):
        out_p = out_dir / f"preview_{idx}.jpg"
        subprocess.run(
            [ffmpeg_bin, "-y", "-ss", f"{ts:.2f}", "-i", str(mp4_path), "-frames:v", "1", "-q:v", "3", str(out_p)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        out_paths.append(out_p)
    return out_paths


def main():
    parser = argparse.ArgumentParser(description="Produce a Dod Wiki Instagram Reel / Shorts episode.")
    parser.add_argument("--episode-dir", required=True, help="Path to episode folder containing episode.json")
    parser.add_argument("--reuse-audio", action="store_true", help="Reuse existing narration.wav & transcribe_dump.json")
    parser.add_argument("--reuse-images", action="store_true", help="Reuse existing topic images if present")
    parser.add_argument("--no-hyperframes", action="store_true", help="Skip HyperFrames WebM overlay and burn plain ASS captions")
    args = parser.parse_args()

    ep_dir = Path(args.episode_dir).resolve()
    ep = json.loads((ep_dir / "episode.json").read_text(encoding="utf-8"))
    config = load_config()
    ffmpeg_bin, ffprobe_bin = find_ffmpeg_tools()
    client = get_client()

    narration_wav = ep_dir / "narration.wav"
    dump_json = ep_dir / "transcribe_dump.json"

    if not args.reuse_audio or not narration_wav.exists():
        print("Generating Hebrew narration...")
        generate_narration(client, config, ep["script"], narration_wav, ep.get("tts_style"))

    if not args.reuse_audio or not dump_json.exists():
        print("Transcribing narration for word timestamps...")
        asr_words = transcribe_words(client, config, narration_wav, dump_json)
    else:
        asr_words = extract_word_timings(json.loads(dump_json.read_text(encoding="utf-8")))

    aligned_words = align_script_to_timings(ep["script"], asr_words)
    raw_narr_dur = get_media_duration(ffprobe_bin, narration_wav)
    speed_factor = float(ep.get("speed_factor", 1.0))
    audio_delay_s = float(ep.get("audio_delay_s", 0.35))
    tail_s = float(ep.get("tail_s", 0.80))
    min_duration_s = float(ep.get("min_duration_s", 0.0))
    est_total = (raw_narr_dur / speed_factor) + audio_delay_s + tail_s
    if min_duration_s > 0.0 and est_total < min_duration_s and raw_narr_dur > 10.0:
        needed_narr = max(10.0, min_duration_s - audio_delay_s - tail_s)
        speed_factor = max(0.92, min(speed_factor, round(raw_narr_dur / needed_narr, 3)))
        est_total = (raw_narr_dur / speed_factor) + audio_delay_s + tail_s

    ass_path = ep_dir / "subtitles.ass"
    build_ass_subtitles(
        aligned_words,
        ep["hook_title"],
        est_total,
        ass_path,
        audio_delay_s=audio_delay_s,
        speed_factor=speed_factor,
    )
    print(f"Generated RTL ASS subtitles ({len(aligned_words)} words, ~{est_total:.2f}s)")

    # Generate any missing custom topic images defined in episode.json
    topic_images = ep.get("topic_images") or []
    to_gen = []
    for item in topic_images:
        out_p = PROJECT_ROOT / item["path"]
        out_p.parent.mkdir(parents=True, exist_ok=True)
        if not (args.reuse_images and out_p.exists()):
            to_gen.append((out_p, item["prompt"]))

    if to_gen:
        ref_b64 = base64.b64encode((PROJECT_ROOT / config["logo_path"]).read_bytes()).decode("utf-8")
        img_model = config.get("image_model", "gemini-nano-banana-2.1")
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(generate_topic_image, prompt, ref_b64, img_model, out_p) for out_p, prompt in to_gen]
            for fut in as_completed(futs):
                fut.result()

    overlay_webm: Path | None = None
    extra_sfx_cues: list[tuple[float, str]] = []
    if not args.no_hyperframes:
        try:
            hf_out = ep_dir / "overlay.webm"
            print("Rendering free HyperFrames motion-graphics overlay...")
            overlay_webm, extra_sfx_cues = render_hyperframes_overlay(
                ep,
                aligned_words,
                est_total,
                audio_delay_s,
                speed_factor,
                hf_out,
                work_dir=ep_dir / "hf_overlay",
            )
            print(f"[HyperFrames] Overlay ready: {overlay_webm.name} ({len(extra_sfx_cues)} card SFX cues)")
        except Exception as hf_exc:
            overlay_webm = None
            extra_sfx_cues = []
            print(f"[HyperFrames] Fallback to plain ASS captions due to non-fatal error: {hf_exc}")

    final_mp4 = ep_dir / "final_reel.mp4"
    theme_mp3 = PROJECT_ROOT / config["theme_music_path"]
    actual_dur = render_animated_reel(
        ffmpeg_bin,
        ffprobe_bin,
        ep["cuts"],
        narration_wav,
        theme_mp3,
        ass_path,
        final_mp4,
        audio_delay_s=audio_delay_s,
        tail_s=tail_s,
        speed_factor=speed_factor,
        project_root=PROJECT_ROOT,
        overlay_webm=overlay_webm,
        extra_sfx_cues=extra_sfx_cues,
        aligned_words=aligned_words,
    )
    previews = extract_previews(ffmpeg_bin, final_mp4, ep_dir, actual_dur)
    print(f"SUCCESS! Final Reel rendered: {final_mp4} ({actual_dur:.2f}s)")
    print("Previews:", [str(p) for p in previews])


if __name__ == "__main__":
    main()
