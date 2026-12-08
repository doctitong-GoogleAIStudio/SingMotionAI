"""FFmpeg / PyAV helpers: decode, cut, probe, mux, encode.

The song's own sample timeline is the master clock. Everything is cut by sample index,
and the final video is trimmed to an exact frame count = duration * fps.
"""
from __future__ import annotations

import json
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import soundfile as sf

from .config import FFMPEG, FFPROBE

SR = 44100  # working sample rate for the full-quality soundtrack


def run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr[-3000:]}")
    return p.stdout


def decode_audio(path: str | Path, sr: int = SR) -> np.ndarray:
    """Decode any supported song to float32 stereo [n, 2] at `sr` via ffmpeg (sample-accurate)."""
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "2", "-ar", str(sr),
         "-f", "f32le", "-acodec", "pcm_f32le", "-"],
        capture_output=True,
    )
    if raw.returncode != 0:
        raise RuntimeError(f"Could not decode audio {path}: {raw.stderr.decode(errors='replace')[-800:]}")
    a = np.frombuffer(raw.stdout, dtype=np.float32).reshape(-1, 2)
    if a.size == 0:
        raise RuntimeError(f"No audio samples decoded from {path}")
    return a.copy()


def write_wav(path: str | Path, audio: np.ndarray, sr: int = SR) -> Path:
    path = Path(path)
    sf.write(str(path), audio, sr, subtype="FLOAT")
    return path


def cut(audio: np.ndarray, start_s: float, dur_s: float, sr: int = SR) -> np.ndarray:
    """Sample-exact cut; zero-pads past the end so the length is always exact."""
    s0 = int(round(start_s * sr))
    n = int(round(dur_s * sr))
    out = np.zeros((n,) + audio.shape[1:], dtype=audio.dtype)
    a0, a1 = max(s0, 0), min(s0 + n, len(audio))
    if a1 > a0:
        out[a0 - s0:a1 - s0] = audio[a0:a1]
    return out


def probe(path: str | Path) -> dict:
    out = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    return json.loads(out)


def video_info(path: str | Path) -> dict:
    """Measured container/stream facts, including an exact decoded frame count."""
    import av

    info = probe(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    frames, decode_errors = 0, 0
    with av.open(str(path)) as c:
        try:
            for _ in c.decode(video=0):
                frames += 1
        except av.error.FFmpegError:
            decode_errors += 1
    fps = float(Fraction(v["avg_frame_rate"])) if v and v.get("avg_frame_rate", "0/0") != "0/0" else None
    return {
        "container_duration_s": float(info["format"].get("duration", 0)),
        "video_codec": v and v.get("codec_name"),
        "pix_fmt": v and v.get("pix_fmt"),
        "width": v and int(v["width"]),
        "height": v and int(v["height"]),
        "fps": fps,
        "decoded_frames": frames,
        "frame_duration_s": frames / fps if fps else None,
        "decode_errors": decode_errors,
        "audio_codec": a and a.get("codec_name"),
        "audio_sample_rate": a and int(a.get("sample_rate", 0)),
        "audio_channels": a and a.get("channels"),
        "audio_duration_s": a and float(a.get("duration", 0) or 0),
    }


def read_frames(path: str | Path, every: int = 1, max_side: int | None = None):
    """Yield (index, RGB uint8 frame) from a video."""
    import av
    import cv2

    with av.open(str(path)) as c:
        for i, fr in enumerate(c.decode(video=0)):
            if i % every:
                continue
            img = fr.to_ndarray(format="rgb24")
            if max_side and max(img.shape[:2]) > max_side:
                s = max_side / max(img.shape[:2])
                img = cv2.resize(img, (int(img.shape[1] * s), int(img.shape[0] * s)), interpolation=cv2.INTER_AREA)
            yield i, img


def finalize_video(gen_video: str | Path, soundtrack_wav: str | Path, out_path: str | Path,
                   duration_s: float, fps: float | None = None, shift_frames: int = 0,
                   crf: int = 16, pad_end: bool = False, info: dict | None = None) -> Path:
    """Trim the generated video to exactly round(duration*fps) frames, replace its audio with the
    original full-mix soundtrack (sample-exact), encode H.264 + AAC MP4.

    shift_frames > 0 delays the video by N frames (repeats frame 0) to correct a measured
    video-leads-audio offset; < 0 drops the first N frames. The audio is never moved:
    it is the master clock.

    pad_end: if the generated video is shorter than needed (paid providers return about the audio length, sometimes
    a frame or two short), repeat its last frame up to the exact length. The number of padded frames goes into
    `info["padded_end_frames"]`; nothing is padded when the video is long enough.
    """
    gen_video, out_path = Path(gen_video), Path(out_path)
    if fps is None:
        fps = video_info(gen_video)["fps"]
    n_frames = int(round(duration_s * fps))
    vf = []
    if shift_frames > 0:
        vf.append(f"tpad=start={shift_frames}:start_mode=clone")
    elif shift_frames < 0:
        vf.append(f"trim=start_frame={-shift_frames},setpts=PTS-STARTPTS")
    pad = 0
    if pad_end:
        have = video_info(gen_video)["decoded_frames"] + shift_frames
        pad = max(0, n_frames - have)
        if pad:
            vf.append(f"tpad=stop={pad}:stop_mode=clone")
        if info is not None:
            info["padded_end_frames"] = pad
    vf.append("format=yuv420p")
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(gen_video), "-i", str(soundtrack_wav),
           "-map", "0:v:0", "-map", "1:a:0", "-vf", ",".join(vf),
           "-frames:v", str(n_frames), "-r", f"{fps:g}",
           "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-profile:v", "high",
           "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
           "-t", f"{n_frames / fps:.6f}", "-movflags", "+faststart",
           "-metadata", "comment=AI-generated animation (SingMotion AI proof of concept). Not real footage.",
           str(out_path)]
    run(cmd)
    return out_path


_LABEL_FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf",
                "/System/Library/Fonts/Supplemental/Arial.ttf")


def burn_label(video: str | Path, text: str = "AI-generated") -> Path:
    """Burns a small, always-visible label into the bottom-right corner (phone app videos), so the video is marked
    as AI-made even when shared without its caption or metadata. Audio is copied unchanged; the video is
    re-encoded with the same settings as finalize_video."""
    video = Path(video)
    tmp = video.with_name(video.stem + ".label.mp4")
    font = next((p for p in _LABEL_FONTS if Path(p).exists()), None)
    font_opt = "fontfile='" + font.replace("\\", "/").replace(":", "\\:") + "':" if font else ""
    vf = (f"drawtext={font_opt}text='{text}':fontcolor=white@0.9:fontsize=max(14\\,h/30):"
          "box=1:boxcolor=black@0.4:boxborderw=6:x=w-tw-14:y=h-th-14,format=yuv420p")
    run([FFMPEG, "-y", "-v", "error", "-i", str(video), "-map", "0:v:0", "-map", "0:a?", "-vf", vf,
         "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-profile:v", "high", "-c:a", "copy",
         "-movflags", "+faststart",
         "-metadata", "comment=AI-generated video made with SingMotion AI. Not real footage.", str(tmp)])
    tmp.replace(video)
    return video


def wav_to_m4a_preview(wav: str | Path, out: str | Path) -> Path:
    run([FFMPEG, "-y", "-v", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "192k", str(out)])
    return Path(out)
