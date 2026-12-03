"""Local self-test (no cloud, no cost): python -m singmotion.selftest

Uses synthetic test signals only (a vibrato tone over a bass/click track, and FFmpeg's colour-bar
test pattern) to verify timing, separation alignment, vocal-activity detection and the exact-frame
H.264/AAC mux. These are test fixtures; they are never presented as generated results.
"""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import numpy as np

from .config import FFMPEG, MODELS
from .media import SR, finalize_video, run, video_info, write_wav


def synth_song(seconds=20.0):
    t = np.arange(int(seconds * SR)) / SR
    rng = np.random.default_rng(0)
    # "vocal": harmonic tone with 5.5 Hz vibrato, sung in phrases (ground truth below)
    phrases = [(1.0, 3.5), (4.2, 7.8), (9.0, 9.6), (10.5, 15.0)]
    gate = np.zeros_like(t)
    for s, e in phrases:
        gate[(t >= s) & (t < e)] = 1.0
    gate = np.convolve(gate, np.hanning(441) / np.hanning(441).sum(), mode="same")
    f0 = 330 * 2 ** ((40 * np.sin(2 * np.pi * 5.5 * t)) / 1200)
    ph = 2 * np.pi * np.cumsum(f0) / SR
    voice = sum(np.sin(k * ph) / k for k in range(1, 8)) * gate * 0.25
    voice += rng.normal(0, 0.01, len(t)) * gate  # breathiness
    # accompaniment: bass + clicks at 120 BPM
    acc = 0.15 * np.sin(2 * np.pi * 55 * t)
    for b in np.arange(0, seconds, 0.5):
        i = int(b * SR)
        acc[i:i + 400] += 0.4 * np.exp(-np.arange(min(400, len(acc) - i)) / 60)
    mix = np.stack([voice + acc, voice * 0.95 + acc], 1).astype(np.float32)
    return mix, phrases, np.stack([voice, voice], 1).astype(np.float32)


def main():
    res = {}
    t0 = time.time()
    for f in ["face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx", "face_landmarker.task",
              "syncnet_v2.model"]:
        p = MODELS / f
        res[f"model:{f}"] = p.exists() and p.stat().st_size > 100000
    res["ffmpeg"] = Path(FFMPEG).exists()

    from .audio_analysis import detect_vocal_activity, gate_vocals, process_segment, singing_features

    song, truth, voice = synth_song()
    # 1) VAD + feature logic on the clean synthetic voice (known ground truth).
    #    Demucs is NOT expected to call a synthetic tone a human voice, so separation quality
    #    itself can only be judged on a real song.
    rms_db, active, segs, _ = detect_vocal_activity(voice)
    res["vad_segments_s"] = [[round(s, 2), round(e, 2)] for s, e in segs]
    res["vad_truth_s"] = [list(p) for p in truth]
    vad_err = max(max(abs(a - b) for a, b in zip(sg, tr)) for sg, tr in zip(segs, truth)) if len(segs) == len(truth) else 99
    res["vad_max_boundary_error_s"] = round(vad_err, 3)
    feats = singing_features(voice, song, active, rms_db, segs)
    res["vibrato_found (truth 5.5 Hz, 80 cents p-p)"] = [(v["rate_hz"], v["extent_cents"]) for v in feats["vibrato_regions"]]
    res["tempo_bpm (truth 120)"] = feats["tempo_bpm"]
    g = gate_vocals(voice, segs)
    res["gated_energy_kept"] = round(float((g ** 2).sum() / (voice ** 2).sum()), 4)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # 2) separation timing on the full pipeline path
        seg = process_segment(song, start_s=3.0, duration_s=6.0, gen_duration_s=6.92, workdir=td / "job")
        res["separation_alignment_lag_ms"] = seg.analysis["separation_alignment_lag_ms"]

        # exact-frame mux test with FFmpeg's test pattern (stand-in for a model output at 25 fps, 7 s)
        raw = td / "raw.mp4"
        run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25", "-t", "7",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw)])
        out = td / "final.mp4"
        finalize_video(raw, td / "job" / "final_soundtrack.wav", out, 6.0, fps=25)
        info = video_info(out)
        res["mux_frames (expect 150)"] = info["decoded_frames"]
        res["mux_codecs"] = [info["video_codec"], info["audio_codec"]]
        from .assess import soundtrack_fidelity

        res["mux_soundtrack"] = soundtrack_fidelity(out, td / "job" / "final_soundtrack.wav")
    res["seconds"] = round(time.time() - t0, 1)
    ok = (all(v for k, v in res.items() if k.startswith("model:") or k == "ffmpeg")
          and abs(res["separation_alignment_lag_ms"]) <= 0.5 and res["mux_frames (expect 150)"] == 150
          and res["vad_max_boundary_error_s"] <= 0.06 and res["vibrato_found (truth 5.5 Hz, 80 cents p-p)"]
          and abs(res["mux_soundtrack"]["audio_lag_ms"]) <= 1.0)
    res["PASS"] = bool(ok)
    print(json.dumps(res, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
