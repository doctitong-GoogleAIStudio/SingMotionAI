"""Song processing: segment extraction, vocal separation, vocal activity, singing features.

Vocal separation: Demucs v4 "htdemucs_ft" (code MIT). It is sample-aligned by design (no
latency), and we verify that with a cross-correlation check on every job.
Mel-Band / BS-RoFormer vocal checkpoints were evaluated but their public weights are labelled
CC-BY-NC-SA (non-commercial), so they are not used for the commercial pipeline.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import TOOLS
from .media import SR, cut, write_wav

os.environ.setdefault("TORCH_HOME", str(TOOLS / "torch_hub"))  # keep downloaded weights in the project

SEP_CONTEXT_S = 4.0  # extra audio on each side so separation has musical context at the edges


@dataclass
class SegmentAudio:
    start_s: float
    duration_s: float
    gen_duration_s: float          # what the model must be conditioned on (>= duration, model windows)
    mix: np.ndarray                # [n,2] full soundtrack, exactly gen_duration_s
    vocals: np.ndarray             # [n,2] separated vocals
    accompaniment: np.ndarray      # [n,2] mix - vocals
    vocals_gated: np.ndarray       # [n,2] vocals with instrumental pauses silenced
    analysis: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- separation
_MODEL = None


def _demucs():
    global _MODEL
    if _MODEL is None:
        from demucs.pretrained import get_model

        _MODEL = get_model("htdemucs_ft")
        _MODEL.eval()
    return _MODEL


def separate_vocals(stereo: np.ndarray, device: str | None = None) -> np.ndarray:
    """Return vocals [n,2] for a 44.1 kHz stereo float array, same length and alignment."""
    import torch
    from demucs.apply import apply_model

    model = _demucs()
    assert model.samplerate == SR
    wav = torch.from_numpy(np.ascontiguousarray(stereo.T)).float()
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    x = ((wav - mean) / std)[None]
    devices = [device] if device else (["cuda", "cpu"] if torch.cuda.is_available() else ["cpu"])
    last_err = None
    for dev in devices:
        try:
            with torch.no_grad():
                out = apply_model(model, x, device=dev, shifts=1, split=True, overlap=0.25, progress=False)[0]
            out = out * std + mean
            v = out[model.sources.index("vocals")].cpu().numpy().T
            if dev == "cuda":
                torch.cuda.empty_cache()
            return v.astype(np.float32)
        except RuntimeError as e:  # e.g. CUDA OOM on the 4 GB laptop GPU -> CPU fallback
            last_err = e
            if "cuda" in dev:
                torch.cuda.empty_cache()
    raise RuntimeError(f"Vocal separation failed: {last_err}")


def alignment_lag_ms(mix: np.ndarray, vocals: np.ndarray, max_ms: float = 50) -> float:
    """Lag (ms) of the separated vocals relative to the mixture. 0 == perfectly aligned."""
    a = mix.mean(1)
    b = vocals.mean(1)
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    xc = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    m = int(max_ms / 1000 * SR)
    lags = np.concatenate([np.arange(0, m + 1), np.arange(-m, 0)])
    vals = np.concatenate([xc[:m + 1], xc[-m:]])
    return float(lags[int(np.argmax(vals))] / SR * 1000)


# --------------------------------------------------------------------------- vocal activity
HOP_S = 0.01


def frame_rms_db(mono: np.ndarray, sr: int = SR, hop_s: float = HOP_S, win_s: float = 0.04) -> np.ndarray:
    hop, win = int(sr * hop_s), int(sr * win_s)
    pad = np.pad(mono, (win // 2, win // 2))
    n = 1 + (len(mono) - 1) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    idx = np.clip(idx, 0, len(pad) - 1)
    rms = np.sqrt((pad[idx] ** 2).mean(1) + 1e-12)
    return 20 * np.log10(rms + 1e-12)


def detect_vocal_activity(vocals: np.ndarray, rel_on_db: float = 30, rel_off_db: float = 36,
                          floor_db: float = -55, min_seg_s: float = 0.08, merge_gap_s: float = 0.12):
    """Energy VAD on the *separated* vocal stem with hysteresis. Returns (rms_db, active bool per 10ms, segments)."""
    db = frame_rms_db(vocals.mean(1))
    ref = np.percentile(db, 95)
    on, off = max(ref - rel_on_db, floor_db), max(ref - rel_off_db, floor_db - 6)
    active = np.zeros(len(db), bool)
    state = False
    for i, v in enumerate(db):
        state = v > on if not state else v > off
        active[i] = state
    segs = _runs(active)
    merged: list[list[float]] = []
    for s, e in segs:
        if merged and (s - merged[-1][1]) * HOP_S < merge_gap_s:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    segs = [(s * HOP_S, e * HOP_S) for s, e in merged if (e - s) * HOP_S >= min_seg_s]
    active[:] = False
    for s, e in segs:
        active[int(round(s / HOP_S)):int(round(e / HOP_S))] = True
    return db, active, segs, {"ref_db": float(ref), "on_db": float(on), "off_db": float(off)}


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    d = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def gate_vocals(vocals: np.ndarray, segments, attack_s=0.015, release_s=0.06, floor=0.0) -> np.ndarray:
    """Silence separation bleed between sung phrases so the mouth rests during instrumental pauses."""
    n = len(vocals)
    g = np.full(n, floor, np.float32)
    a, r = int(attack_s * SR), int(release_s * SR)
    for s, e in segments:
        s0, e0 = int(s * SR), int(e * SR)
        g[max(s0, 0):min(e0, n)] = 1.0
        if a:
            lo = max(s0 - a, 0)
            g[lo:s0] = np.maximum(g[lo:s0], 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, s0 - lo)))
        if r:
            hi = min(e0 + r, n)
            g[e0:hi] = np.maximum(g[e0:hi], 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, hi - e0)))
    return vocals * g[:, None]


# --------------------------------------------------------------------------- singing features
def singing_features(vocals: np.ndarray, mix: np.ndarray, active: np.ndarray, rms_db: np.ndarray, segs) -> dict:
    import librosa

    mono22 = librosa.resample(vocals.mean(1), orig_sr=SR, target_sr=22050)
    hop = 220  # ~10 ms
    f0, voiced, _ = librosa.pyin(mono22, fmin=65, fmax=1100, sr=22050, frame_length=2048, hop_length=hop)
    t_f0 = librosa.times_like(f0, sr=22050, hop_length=hop)
    # only trust pitch inside detected vocal activity (ignores separation bleed between phrases)
    act_f0 = np.interp(t_f0, np.arange(len(active)) * HOP_S, active.astype(float)) > 0.5
    f0_gated = np.where(voiced & act_f0, f0, np.nan)

    # vibrato: 4-8 Hz pitch oscillation >= 30 cents peak-to-peak on voiced runs >= 0.4 s
    vibrato, sustained = [], []
    for s, e in _runs(np.nan_to_num(f0_gated) > 0):
        if (e - s) * hop / 22050 < 0.4:
            continue
        cents = 1200 * np.log2(f0_gated[s:e] / np.nanmedian(f0_gated[s:e]))
        k = max(3, int(0.2 * 22050 / hop) | 1)
        trend = np.convolve(cents, np.ones(k) / k, mode="same")
        resid = (cents - trend)[k:-k] if len(cents) > 3 * k else cents - trend
        dur = (e - s) * hop / 22050
        if len(resid) >= 16:
            spec = np.abs(np.fft.rfft(resid * np.hanning(len(resid))))
            fr = np.fft.rfftfreq(len(resid), d=hop / 22050)
            band = (fr >= 4) & (fr <= 8)
            if band.any() and np.ptp(resid) >= 30 and spec[band].max() > 2 * np.median(spec[1:] + 1e-9):
                vibrato.append({"start_s": round(t_f0[s], 2), "end_s": round(t_f0[e - 1], 2),
                                "rate_hz": round(float(fr[band][np.argmax(spec[band])]), 2),
                                "extent_cents": round(float(np.ptp(resid)), 1)})
        if dur >= 0.6 and np.nanstd(trend) < 60:
            sustained.append({"start_s": round(t_f0[s], 2), "end_s": round(t_f0[e - 1], 2),
                              "median_hz": round(float(np.nanmedian(f0_gated[s:e])), 1)})

    onsets = librosa.onset.onset_detect(y=mono22, sr=22050, hop_length=hop, units="time", backtrack=False)
    phrases = []
    for s, e in segs:
        n_on = int(((onsets >= s) & (onsets < e)).sum())
        seg_db = rms_db[int(s / HOP_S):int(e / HOP_S)]
        phrases.append({"start_s": round(s, 2), "end_s": round(e, 2),
                        "syllable_rate_per_s": round(n_on / max(e - s, 1e-3), 2),
                        "loudness_db": round(float(np.percentile(seg_db, 90)) if len(seg_db) else -99, 1)})
    loud = rms_db[active] if active.any() else rms_db
    p30, p80 = np.percentile(loud, [30, 80])
    tempo, beats = librosa.beat.beat_track(y=librosa.resample(mix.mean(1), orig_sr=SR, target_sr=22050), sr=22050,
                                           hop_length=512, units="time")
    voiced_f0 = f0_gated[~np.isnan(f0_gated)]
    return {
        "vocal_activity_fraction": round(float(active.mean()), 3),
        "phrases": phrases,
        "pauses": _pauses(segs, len(active) * HOP_S),
        "pitch_hz": {"min": round(float(voiced_f0.min()), 1) if len(voiced_f0) else None,
                     "median": round(float(np.median(voiced_f0)), 1) if len(voiced_f0) else None,
                     "max": round(float(voiced_f0.max()), 1) if len(voiced_f0) else None},
        "high_note_threshold_hz": round(float(np.percentile(voiced_f0, 90)), 1) if len(voiced_f0) else None,
        "sustained_notes": sustained,
        "vibrato_regions": vibrato,
        "intensity_db_levels": {"soft_below": round(float(p30), 1), "powerful_above": round(float(p80), 1)},
        "fast_lyric_phrases": [p for p in phrases if p["syllable_rate_per_s"] >= 4.0],
        "tempo_bpm": round(float(np.atleast_1d(tempo)[0]), 1),
        "beats_s": [round(float(b), 3) for b in beats],
        "_series": {"t_f0": t_f0, "f0": f0_gated},
    }


def _pauses(segs, total):
    out, prev = [], 0.0
    for s, e in segs:
        if s - prev >= 0.25:
            out.append({"start_s": round(prev, 2), "end_s": round(s, 2)})
        prev = e
    if total - prev >= 0.25:
        out.append({"start_s": round(prev, 2), "end_s": round(total, 2)})
    return out


# --------------------------------------------------------------------------- orchestration
def process_segment(song: np.ndarray, start_s: float, duration_s: float, gen_duration_s: float,
                    workdir: Path, progress=None) -> SegmentAudio:
    """Cut [start-ctx, start+gen+ctx], separate, trim back, analyse, write WAV stems."""
    workdir.mkdir(parents=True, exist_ok=True)
    ctx_before = min(SEP_CONTEXT_S, start_s)
    padded = cut(song, start_s - ctx_before, ctx_before + gen_duration_s + SEP_CONTEXT_S)
    if progress:
        progress("Separating vocals (Demucs htdemucs_ft)...")
    vox_padded = separate_vocals(padded)
    i0 = int(round(ctx_before * SR))
    n = int(round(gen_duration_s * SR))
    mix, vocals = padded[i0:i0 + n], vox_padded[i0:i0 + n]
    acc = mix - vocals
    lag = alignment_lag_ms(mix, vocals)
    if progress:
        progress("Detecting vocal activity and singing features...")
    rms_db, active, segs, thr = detect_vocal_activity(vocals)
    gated = gate_vocals(vocals, segs)
    feats = singing_features(vocals, mix, active, rms_db, segs)
    series = feats.pop("_series")
    analysis = {
        "start_s": start_s, "duration_s": duration_s, "gen_duration_s": gen_duration_s,
        "separation_model": "demucs htdemucs_ft (4-model bag), shifts=1, overlap=0.25",
        "separation_context_s": [ctx_before, SEP_CONTEXT_S],
        "separation_alignment_lag_ms": lag,
        "vad_thresholds_db": thr,
        "vocal_segments_s": [[round(s, 3), round(e, 3)] for s, e in segs],
        **feats,
    }
    seg = SegmentAudio(start_s, duration_s, gen_duration_s, mix, vocals, acc, gated, analysis)
    write_wav(workdir / "mix_full_soundtrack.wav", mix)
    write_wav(workdir / "vocals.wav", vocals)
    write_wav(workdir / "accompaniment.wav", acc)
    write_wav(workdir / "vocals_gated_conditioning.wav", gated)
    write_wav(workdir / "final_soundtrack.wav", cut(song, start_s, duration_s))
    np.savez_compressed(workdir / "vocal_series.npz", rms_db=rms_db, active=active,
                        t_f0=series["t_f0"], f0=series["f0"])
    (workdir / "audio_analysis.json").write_text(json.dumps(analysis, indent=2))
    plot_analysis(seg, rms_db, active, series, workdir / "audio_analysis.png")
    return seg


def plot_analysis(seg: SegmentAudio, rms_db, active, series, out_png: Path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    t = np.arange(len(seg.mix)) / SR
    fig, ax = plt.subplots(4, 1, figsize=(12, 8), sharex=True)
    ax[0].plot(t, seg.mix.mean(1), lw=0.3, color="#555")
    ax[0].set_ylabel("full mix")
    ax[1].plot(t, seg.vocals.mean(1), lw=0.3, color="#c33")
    ax[1].set_ylabel("vocals")
    ta = np.arange(len(active)) * HOP_S
    ax[1].fill_between(ta, -1, 1, where=active, color="#3a3", alpha=0.15, step="mid", label="vocal activity")
    ax[1].set_ylim(-1, 1)
    ax[1].legend(loc="upper right")
    ax[2].plot(series["t_f0"], series["f0"], lw=0.8, color="#36c")
    for v in seg.analysis["vibrato_regions"]:
        ax[2].axvspan(v["start_s"], v["end_s"], color="orange", alpha=0.25)
    for s in seg.analysis["sustained_notes"]:
        ax[2].axvspan(s["start_s"], s["end_s"], color="purple", alpha=0.1)
    ax[2].set_ylabel("pitch Hz\n(orange=vibrato,\npurple=sustained)")
    ax[3].plot(ta, rms_db[:len(ta)], lw=0.6, color="#333")
    for b in seg.analysis["beats_s"]:
        ax[3].axvline(b, color="#aaa", lw=0.5)
    ax[3].set_ylabel("vocal dB")
    ax[3].set_xlabel("seconds from selected start")
    for a in ax:
        a.axvline(seg.duration_s, color="red", ls="--", lw=1)
    fig.suptitle(f"Selected segment {seg.start_s:.2f}s + {seg.duration_s:.0f}s (red line = video end)")
    fig.tight_layout()
    fig.savefig(out_png, dpi=90)
    plt.close(fig)


def song_overview_png(song: np.ndarray, out_png: Path, start_s: float | None = None, dur_s: float | None = None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    mono = song.mean(1)
    step = max(1, len(mono) // 4000)
    env = np.abs(mono[: len(mono) // step * step]).reshape(-1, step).max(1)
    t = np.arange(len(env)) * step / SR
    fig, ax = plt.subplots(figsize=(12, 2))
    ax.fill_between(t, -env, env, color="#678", lw=0)
    if start_s is not None and dur_s:
        ax.axvspan(start_s, start_s + dur_s, color="orange", alpha=0.35)
    ax.set_xlim(0, t[-1] if len(t) else 1)
    ax.set_yticks([])
    ax.set_xlabel("seconds")
    fig.tight_layout()
    fig.savefig(out_png, dpi=90)
    plt.close(fig)
    return out_png
