"""Automated assessment of a generated singing video.

Every number here is MEASURED from the output file. Things that cannot be measured reliably
(perceived realism, correctness of vowel shapes, teeth/tongue quality, emotional fit) are listed
under "requires_human_evaluation" instead of being given an invented score.

Measurements:
  integrity      - codec, fps, exact decoded frame count, duration error, decode errors
  soundtrack     - output audio vs original segment: lag (ms), correlation, SNR
  syncnet        - SyncNet (Chung & Zisserman 2016) AV offset (frames) and confidence on a
                   face crop, using the isolated vocals. NOTE: SyncNet was trained on speech
                   (BBC/LRS2); on singing it is a useful indicator but not ground truth.
  lip_vs_vocals  - MediaPipe jawOpen time series vs vocal energy: best lag + correlation,
                   mouth opening during vocal pauses vs during singing
  identity       - SFace cosine similarity of video faces to the selfie (>=0.363 = same person
                   per OpenCV's published threshold)
  face_dynamics  - blink count/rate, eyebrow activity and asymmetry, cheek/smile activity
  head_motion    - yaw/pitch/roll range, angular speed, time spent moving fast
  temporal       - background frame-difference, global luminance flicker, face shape stability
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import types
from pathlib import Path

import cv2
import numpy as np

from . import face as F
from .config import FFMPEG, MODELS, SYNCNET_REPO
from .media import SR, decode_audio, read_frames, video_info

BS_KEYS = ["jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthSmileLeft", "mouthSmileRight",
           "eyeBlinkLeft", "eyeBlinkRight", "eyeSquintLeft", "eyeSquintRight", "browInnerUp",
           "browOuterUpLeft", "browOuterUpRight", "browDownLeft", "browDownRight", "cheekPuff",
           "cheekSquintLeft", "cheekSquintRight", "mouthStretchLeft", "mouthStretchRight"]

HUMAN_EVAL = [
    "Overall photorealism (does it look like a real filmed person?)",
    "Vowel shapes: open 'Ah', rounded 'Ooh', lip closure on M/B/P",
    "Teeth and tongue appearance (flicker, melting, wrong count)",
    "Emotional fit of eyes/brows/forehead to the song",
    "Naturalness (not robotic / repetitive) of head and neck motion",
    "Hair, glasses, facial hair consistency",
    "Comparison against HeyGen / Hedra reference clips",
]


# --------------------------------------------------------------------------- face tracking
def track_faces(video: Path, fps: float, max_side: int = 720) -> dict:
    lmk, mp = F.make_landmarker(video_mode=True)
    rows, boxes, poses, shape = [], [], [], []
    n = 0
    for i, img in read_frames(video, max_side=max_side):
        n += 1
        res = lmk.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(img)),
                                   int(round(i * 1000 / fps)))
        if not res.face_landmarks:
            rows.append(None); boxes.append(None); poses.append(None); shape.append(None)
            continue
        bs = {c.category_name: c.score for c in res.face_blendshapes[0]}
        rows.append([bs.get(k, 0.0) for k in BS_KEYS])
        pts = np.array([[p.x * img.shape[1], p.y * img.shape[0]] for p in res.face_landmarks[0]])
        x0, y0 = pts.min(0); x1, y1 = pts.max(0)
        boxes.append([x0 / img.shape[1], y0 / img.shape[0], x1 / img.shape[1], y1 / img.shape[0]])
        poses.append(F.pose_from_matrix(res.facial_transformation_matrixes[0]))
        # pose-robust-ish shape ratios: inter-ocular / (eye-mid to chin), nose length / inter-ocular
        io = np.linalg.norm(pts[33] - pts[263])
        eye_mid = (pts[33] + pts[263]) / 2
        shape.append([io / (np.linalg.norm(pts[152] - eye_mid) + 1e-6), np.linalg.norm(pts[1] - pts[168]) / (io + 1e-6)])
    lmk.close()
    return {"n": n, "bs": rows, "boxes": boxes, "poses": poses, "shape": shape}


def _fill(series):
    """Linear-interpolate missing (None) frames; returns array [n, k] or None."""
    idx = [i for i, r in enumerate(series) if r is not None]
    if len(idx) < 2:
        return None
    arr = np.array([r for r in series if r is not None], float)
    out = np.empty((len(series), arr.shape[1]))
    for k in range(arr.shape[1]):
        out[:, k] = np.interp(np.arange(len(series)), idx, arr[:, k])
    return out


# --------------------------------------------------------------------------- sub-metrics
def lip_vs_vocals(bs: np.ndarray, fps: float, vocal_series: dict, max_lag: int = 8) -> dict:
    rms_db, active = vocal_series["rms_db"], vocal_series["active"]
    t_v = np.arange(len(bs)) / fps
    t_a = np.arange(len(rms_db)) * 0.01
    energy = np.interp(t_v, t_a, 10 ** (rms_db / 20))
    act = np.interp(t_v, t_a, active.astype(float)) > 0.5
    jaw = bs[:, BS_KEYS.index("jawOpen")]
    e = (energy - energy.mean()) / (energy.std() + 1e-9)
    j = (jaw - jaw.mean()) / (jaw.std() + 1e-9)
    best = (0, -2.0)
    corr_by_lag = {}
    for lag in range(-max_lag, max_lag + 1):  # lag > 0: mouth moves AFTER the sound
        a, b = (e[:len(e) - lag], j[lag:]) if lag >= 0 else (e[-lag:], j[:len(j) + lag])
        r = float(np.corrcoef(a, b)[0, 1]) if len(a) > 10 else float("nan")
        corr_by_lag[lag] = round(r, 3)
        if r > best[1]:
            best = (lag, r)
    # pause behaviour: frames >= 3 frames away from any vocal frame
    pad = 3
    near = np.convolve(act.astype(int), np.ones(2 * pad + 1, int), mode="same") > 0
    pause = ~near
    core = np.convolve((~act).astype(int), np.ones(2 * pad + 1, int), mode="same") == 0
    out = {
        "best_lag_frames": best[0], "best_lag_ms": round(best[0] * 1000 / fps, 1),
        "corr_at_best_lag": round(best[1], 3), "corr_at_zero_lag": corr_by_lag[0],
        "corr_by_lag": corr_by_lag,
        "jawOpen_mean_while_singing": round(float(jaw[core].mean()), 3) if core.any() else None,
        "jawOpen_mean_in_pauses": round(float(jaw[pause].mean()), 3) if pause.any() else None,
        "pause_frames": int(pause.sum()),
        "mouth_rounding_peak (funnel+pucker p95)": round(float(np.percentile(
            bs[:, BS_KEYS.index("mouthFunnel")] + bs[:, BS_KEYS.index("mouthPucker")], 95)), 3),
        "mouthClose_p95 (lip closure events)": round(float(np.percentile(bs[:, BS_KEYS.index("mouthClose")], 95)), 3),
        "note": "lag > 0 means the mouth trails the sound. Energy-vs-jaw correlation is only a proxy: "
                "good singing is NOT just jaw-follows-volume, so moderate values (0.3-0.7) are expected.",
    }
    return out


def face_dynamics(bs: np.ndarray, fps: float) -> dict:
    g = lambda k: bs[:, BS_KEYS.index(k)]
    blink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) / 2
    closed = blink > 0.5
    blinks = int(((~closed[:-1]) & closed[1:]).sum()) if len(closed) > 1 else 0
    partial = float(((blink > 0.3) & (blink <= 0.5)).mean())
    dur_min = len(bs) / fps / 60
    brow_up = (g("browOuterUpLeft") + g("browOuterUpRight")) / 2
    brow_down = (g("browDownLeft") + g("browDownRight")) / 2
    return {
        "blinks": blinks, "blinks_per_min": round(blinks / dur_min, 1) if dur_min else None,
        "human_typical_blinks_per_min": "8-21 at rest (lower while concentrating/singing)",
        "partial_eye_closure_frac": round(partial, 3),
        "eye_squint_p95": round(float(np.percentile((g("eyeSquintLeft") + g("eyeSquintRight")) / 2, 95)), 3),
        "brow_inner_up_std": round(float(g("browInnerUp").std()), 3),
        "brow_outer_up_std": round(float(brow_up.std()), 3),
        "brow_down_std": round(float(brow_down.std()), 3),
        "brow_asymmetry_mean": round(float(np.abs(g("browOuterUpLeft") - g("browOuterUpRight")).mean()), 3),
        "cheek_squint_std": round(float(((g("cheekSquintLeft") + g("cheekSquintRight")) / 2).std()), 3),
        "smile_std": round(float(((g("mouthSmileLeft") + g("mouthSmileRight")) / 2).std()), 3),
        "note": "std = how much the feature moves over the clip; 0 means frozen. Forehead wrinkles are "
                "not captured by blendshapes -> human evaluation.",
    }


def head_motion(poses: np.ndarray, fps: float) -> dict:
    yaw, pitch, roll = poses[:, 0], poses[:, 1], poses[:, 2]
    vel = np.linalg.norm(np.diff(poses, axis=0), axis=1) * fps if len(poses) > 1 else np.zeros(1)
    rng = lambda x: round(float(np.percentile(x, 95) - np.percentile(x, 5)), 2)
    # dominant oscillation frequency of yaw+pitch (continuous shaking shows as a strong 1-4 Hz peak)
    sig = (yaw - yaw.mean()) + (pitch - pitch.mean())
    spec = np.abs(np.fft.rfft(sig * np.hanning(len(sig))))
    fr = np.fft.rfftfreq(len(sig), 1 / fps)
    dom = float(fr[1:][np.argmax(spec[1:])]) if len(spec) > 2 else 0.0
    return {
        "yaw_range_deg": rng(yaw), "pitch_range_deg": rng(pitch), "roll_range_deg": rng(roll),
        "angular_speed_mean_deg_s": round(float(vel.mean()), 2),
        "angular_speed_p99_deg_s": round(float(np.percentile(vel, 99)), 2),
        "frac_time_fast_motion_gt_40deg_s": round(float((vel > 40).mean()), 3),
        "max_single_frame_jump_deg": round(float(vel.max() / fps), 2),
        "dominant_motion_freq_hz": round(dom, 2),
    }


def temporal(video: Path, boxes: list, fps: float) -> dict:
    diffs, lum, prev = [], [], None
    for i, img in read_frames(video, max_side=480):
        g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32)
        lum.append(float(g.mean()))
        mask = np.ones_like(g, bool)
        b = boxes[i] if i < len(boxes) else None
        if b is not None:  # exclude face+hair+neck region (expanded box)
            h, w = g.shape
            cx, cy = (b[0] + b[2]) / 2 * w, (b[1] + b[3]) / 2 * h
            bw, bh = (b[2] - b[0]) * w * 1.6, (b[3] - b[1]) * h * 2.0
            mask[max(int(cy - bh / 2), 0):int(cy + bh / 2 + bh * 0.4), max(int(cx - bw / 2), 0):int(cx + bw / 2)] = False
        if prev is not None and mask.any():
            diffs.append(float(np.abs(g - prev)[mask].mean()))
        prev = g
    lum = np.array(lum)
    k = max(3, int(fps) | 1)
    trend = np.convolve(np.pad(lum, k // 2, mode="edge"), np.ones(k) / k, mode="valid")[:len(lum)]
    return {
        "background_frame_diff_mean": round(float(np.mean(diffs)), 3) if diffs else None,
        "background_frame_diff_p99": round(float(np.percentile(diffs, 99)), 3) if diffs else None,
        "luminance_flicker_std": round(float((lum - trend).std()), 3),
        "note": "frame diff in grey levels (0-255) outside the head/shoulder region; static camera ~<1.5, "
                "camera motion or background warping is higher.",
    }


def identity(video: Path, ref_emb: np.ndarray, every: int = 5) -> dict:
    sims, missing = [], 0
    for _, img in read_frames(video, every=every):
        faces = F.detect_faces(img)
        if not len(faces):
            missing += 1
            continue
        sims.append(F.cosine(F.identity_embedding(img, faces[0]), ref_emb))
    if not sims:
        return {"error": "no faces detected", "frames_without_face": missing}
    s = np.array(sims)
    third = max(1, len(s) // 3)
    return {
        "frames_checked": len(s) + missing, "frames_without_face": missing,
        "cosine_mean": round(float(s.mean()), 3), "cosine_min": round(float(s.min()), 3),
        "cosine_p5": round(float(np.percentile(s, 5)), 3),
        "frac_below_same_person_threshold": round(float((s < F.SFACE_SAME_PERSON_COS).mean()), 3),
        "drift_first_third_vs_last_third": round(float(s[:third].mean() - s[-third:].mean()), 3),
        "threshold": F.SFACE_SAME_PERSON_COS,
    }


def soundtrack_fidelity(video: Path, reference_wav: Path) -> dict:
    import soundfile as sf

    ref, sr = sf.read(str(reference_wav), dtype="float32")
    out = decode_audio(video, sr=sr)
    n = min(len(ref), len(out))
    a, b = ref[:n].mean(1), out[:n].mean(1)
    m = int(0.1 * sr)
    xc = [np.dot(a[m:-m], b[m + l:n - m + l]) for l in range(-m, m + 1, 8)]
    lag = (int(np.argmax(xc)) * 8 - m)
    lag_fine = range(lag - 8, lag + 9)
    lag = max(lag_fine, key=lambda l: np.dot(a[m:-m], b[m + l:n - m + l]))
    bb = b[m + lag:n - m + lag]
    aa = a[m:-m]
    snr = 10 * np.log10(np.sum(aa ** 2) / (np.sum((aa - bb) ** 2) + 1e-12))
    return {"audio_lag_ms": round(lag / sr * 1000, 2), "correlation": round(float(np.corrcoef(aa, bb)[0, 1]), 4),
            "snr_db_vs_original": round(float(snr), 1), "output_duration_s": round(len(out) / sr, 3),
            "reference_duration_s": round(len(ref) / sr, 3)}


# --------------------------------------------------------------------------- SyncNet
_SYNCNET = None


def _syncnet():
    global _SYNCNET
    if _SYNCNET is None:
        if str(SYNCNET_REPO) not in sys.path:
            sys.path.insert(0, str(SYNCNET_REPO))
        from SyncNetInstance import SyncNetInstance

        _SYNCNET = SyncNetInstance()
        _SYNCNET.loadParameters(str(MODELS / "syncnet_v2.model"))
    return _SYNCNET


def syncnet(video: Path, audio_wav: Path, boxes: list, fps: float, workdir: Path) -> dict:
    """Standard SyncNet crop (S3FD-style geometry from face boxes), 25 fps, 16 kHz audio."""
    if not (MODELS / "syncnet_v2.model").exists() or (MODELS / "syncnet_v2.model").stat().st_size < 1e6:
        return {"error": "syncnet_v2.model not downloaded"}
    workdir.mkdir(parents=True, exist_ok=True)
    vi = video_info(video)
    h, w = vi["height"], vi["width"]
    bx = _fill([b if b is None else [(b[0] + b[2]) / 2 * w, (b[1] + b[3]) / 2 * h, max((b[2] - b[0]) * w, (b[3] - b[1]) * h) / 2]
                for b in boxes])
    if bx is None:
        return {"error": "face not tracked"}
    from scipy.signal import medfilt

    for k in range(3):
        bx[:, k] = medfilt(bx[:, k], 13 if len(bx) > 13 else 1)
    crop_mp4 = workdir / "syncnet_crop.mp4"
    cs = 0.4
    raw = workdir / "syncnet_crop_raw.mp4"
    vw = cv2.VideoWriter(str(raw), cv2.VideoWriter_fourcc(*"mp4v"), fps, (224, 224))
    for (_, img), (cx, cy, s) in zip(read_frames(video), bx):
        bsi = int(s * (1 + 2 * cs))
        pad = cv2.copyMakeBorder(cv2.cvtColor(img, cv2.COLOR_RGB2BGR), bsi, bsi, bsi, bsi, cv2.BORDER_CONSTANT, value=(110, 110, 110))
        my, mx = cy + bsi, cx + bsi
        face = pad[int(my - s):int(my + s * (1 + 2 * cs)), int(mx - s * (1 + cs)):int(mx + s * (1 + cs))]
        vw.write(cv2.resize(face, (224, 224)))
    vw.release()
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(raw), "-i", str(audio_wav), "-map", "0:v", "-map", "1:a",
                    "-vf", "fps=25", "-c:v", "libx264", "-crf", "12", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                    "-shortest", str(crop_mp4.with_suffix(".mkv"))], check=True)
    opt = types.SimpleNamespace(tmp_dir=str(workdir / "syncnet_tmp"), reference="ref", batch_size=20, vshift=15)
    offset, conf, dists = _syncnet().evaluate(opt, str(crop_mp4.with_suffix(".mkv")))
    mdist = dists.mean(0)
    return {"av_offset_frames_25fps": int(offset), "confidence_LSE_C": round(float(conf), 3),
            "min_dist_LSE_D": round(float(mdist.min()), 3),
            "audio": Path(audio_wav).name,
            "reference_values": "Published real talking-head videos typically score LSE-C ~6-8, LSE-D ~6.5-7.5 on "
                                "speech; singing usually scores lower even for real footage.",
            "offset_convention": "syncnet_python: offset is the shift (frames) between audio and video at best match;"
                                 " |offset|<=1 means within one 25 fps frame (40 ms)."}


# --------------------------------------------------------------------------- main
def assess(video: Path, job_dir: Path, ref_embedding: np.ndarray, duration_s: float,
           run_syncnet: bool = True) -> dict:
    video, job_dir = Path(video), Path(job_dir)
    info = video_info(video)
    fps = info["fps"]
    expected = int(round(duration_s * fps))
    report = {
        "video": video.name,
        "integrity": {**info, "expected_frames": expected, "frame_count_ok": info["decoded_frames"] == expected,
                      "duration_error_ms": round((info["decoded_frames"] / fps - duration_s) * 1000, 1),
                      "h264_aac_mp4": info["video_codec"] == "h264" and info["audio_codec"] == "aac"},
    }
    report["soundtrack"] = soundtrack_fidelity(video, job_dir / "final_soundtrack.wav")
    tr = track_faces(video, fps)
    report["face_tracking_rate"] = round(sum(r is not None for r in tr["bs"]) / max(tr["n"], 1), 3)
    bs = _fill(tr["bs"])
    poses = _fill(tr["poses"])
    shape = _fill(tr["shape"])
    if bs is not None:
        vs = dict(np.load(job_dir / "vocal_series.npz"))
        report["lip_vs_vocals"] = lip_vs_vocals(bs, fps, vs)
        report["face_dynamics"] = face_dynamics(bs, fps)
        report["head_motion"] = head_motion(poses, fps)
        report["face_shape_stability"] = {
            "eye_to_chin_ratio_cv": round(float(shape[:, 0].std() / shape[:, 0].mean()), 4),
            "nose_ratio_cv": round(float(shape[:, 1].std() / shape[:, 1].mean()), 4),
            "note": "coefficient of variation of landmark ratios; head turns raise it a little, deformation "
                    "raises it a lot (>0.05 worth inspecting).",
        }
        bx = np.array([b for b in tr["boxes"] if b is not None])
        report["framing"] = {
            "aspect_w_over_h": round(info["width"] / info["height"], 4),
            "face_box_min_margin": round(float(np.min([bx[:, 0], bx[:, 1], 1 - bx[:, 2], 1 - bx[:, 3]])), 4),
            "eye_chin_ratio_mean": round(float(shape[:, 0].mean()), 4),
            "note": "face_box_min_margin < 0 means the face leaves the frame (cropped); eye_chin_ratio (inter-ocular "
                    "/ eye-to-chin) is compared with the selfie to detect a squashed or stretched face."}
    report["temporal"] = temporal(video, tr["boxes"], fps)
    report["identity"] = identity(video, ref_embedding)
    if run_syncnet:
        try:
            report["syncnet_vocals"] = syncnet(video, job_dir / "vocals_trimmed.wav", tr["boxes"], fps,
                                               job_dir / f"syncnet_{video.stem}")
        except Exception as e:
            report["syncnet_vocals"] = {"error": str(e)[:500]}
    report["requires_human_evaluation"] = HUMAN_EVAL
    (job_dir / f"assessment_{video.stem}.json").write_text(json.dumps(report, indent=2, default=_json))
    return report


# --------------------------------------------------------------------------- gates
# SingMotion_Calm_Paid_Service_Prompt.md, "Gates". Change only with the developer's approval.
GATES = {
    "duration_error_ms_max": 40, "soundtrack_corr_min": 0.99, "syncnet_offset_max": 1, "syncnet_conf_min": 5.0,
    # Singing rule (developer, 2026-12-03): SyncNet is trained on speech, and soft singing with held vowels scores
    # low even when the lips follow the voice (the "Always on My Mind" source video itself scores 2.7; a LatentSync
    # pass did not raise our 3.0). Confidence passes at >= syncnet_conf_min, OR at >= syncnet_conf_singing_min when
    # the jaw also follows the vocals (jawOpen vs vocal energy correlation >= jaw_vocal_corr_min).
    "syncnet_conf_singing_min": 2.5, "jaw_vocal_corr_min": 0.4,
    "jaw_pause_max": 0.03, "id_mean_min": 0.85, "id_min_min": 0.60, "id_drift_max": 0.05,
    "aspect_change_max": 0.03,
    # squash/stretch check: singing alone moves the eye-chin ratio ~7 % (jaw opening, pitch) on the unsquashed calm
    # v2 video; a portrait selfie squashed into 9:16 or 16:9 moves it by 30 % or more
    "eye_chin_ratio_change_max": 0.15,
    "jaw_singing_max": 0.20,
    # yaw 4.0 -> 4.5 and brows 0.12 -> 0.135: relaxed slightly by the developer on 2026-12-03, after the bake-off
    # (the approved calm v2 look itself sits on the gate edges)
    "yaw_max": 4.5, "pitch_max": 10.0, "roll_max": 6.0, "head_speed_max": 15.0,
    "brow_std_max": 0.135,
}


def selfie_framing(selfie: str | Path) -> dict:
    """Aspect ratio and eye-chin ratio of the selfie, measured the same way as the video frames."""
    rgb = F.imread_rgb(selfie)
    lmk, mp = F.make_landmarker(video_mode=False)
    res = lmk.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    lmk.close()
    out = {"aspect_w_over_h": round(rgb.shape[1] / rgb.shape[0], 4)}
    if res.face_landmarks:
        pts = np.array([[p.x * rgb.shape[1], p.y * rgb.shape[0]] for p in res.face_landmarks[0]])
        io = np.linalg.norm(pts[33] - pts[263])
        out["eye_chin_ratio"] = round(float(io / (np.linalg.norm(pts[152] - (pts[33] + pts[263]) / 2) + 1e-6)), 4)
    return out


def gates(r: dict, selfie: dict | None = None, g: dict = GATES) -> dict:
    """Pass/fail per gate metric. `selfie` = selfie_framing() of the original photo (for the crop/squash check).
    Missing measurements count as a fail, never as a pass."""
    i, s, sn = r["integrity"], r.get("soundtrack", {}), r.get("syncnet_vocals", {})
    lv, hm, fd, idn = r.get("lip_vs_vocals") or {}, r.get("head_motion") or {}, r.get("face_dynamics") or {}, \
        r.get("identity") or {}
    fr = r.get("framing") or {}

    def chk(val, ok):
        return {"value": val, "pass": bool(val is not None and ok(val))}

    brow = max(fd.get("brow_inner_up_std", 9), fd.get("brow_outer_up_std", 9)) if fd else None
    acc = {
        "frame_count_ok": chk(i.get("frame_count_ok"), lambda v: v is True),
        "duration_error_ms": chk(i.get("duration_error_ms"), lambda v: abs(v) <= g["duration_error_ms_max"]),
        "decode_errors": chk(i.get("decode_errors"), lambda v: v == 0),
        "soundtrack_correlation": chk(s.get("correlation"), lambda v: v >= g["soundtrack_corr_min"]),
        "syncnet_offset_frames": chk(sn.get("av_offset_frames_25fps"), lambda v: abs(v) <= g["syncnet_offset_max"]),
        "syncnet_confidence": chk(sn.get("confidence_LSE_C"), lambda v: v >= g["syncnet_conf_min"] or (
            v >= g["syncnet_conf_singing_min"] and (lv.get("corr_at_best_lag") or 0) >= g["jaw_vocal_corr_min"])),
        # A clip sung straight through has no pauses to check (developer, 2026-12-03): then this gate does not
        # apply and passes as "n/a". A missing lip-vs-vocals measurement still fails.
        "jawOpen_in_pauses": ({"value": "n/a (no pauses)", "pass": True} if lv and lv.get("pause_frames") == 0 else
                              chk(lv.get("jawOpen_mean_in_pauses"), lambda v: v <= g["jaw_pause_max"])),
        "identity_mean": chk(idn.get("cosine_mean"), lambda v: v >= g["id_mean_min"]),
        "identity_min": chk(idn.get("cosine_min"), lambda v: v >= g["id_min_min"]),
        "identity_drift": chk(idn.get("drift_first_third_vs_last_third"), lambda v: abs(v) <= g["id_drift_max"]),
        "face_in_frame_margin": chk(fr.get("face_box_min_margin"), lambda v: v >= 0),
    }
    if selfie and "eye_chin_ratio" in selfie and fr.get("eye_chin_ratio_mean"):
        rel = fr["eye_chin_ratio_mean"] / selfie["eye_chin_ratio"] - 1
        acc["face_not_squashed"] = chk(round(rel, 3), lambda v: abs(v) <= g["eye_chin_ratio_change_max"])
    else:
        acc["face_not_squashed"] = chk(None, lambda v: False)
    calm = {
        "jawOpen_while_singing": chk(lv.get("jawOpen_mean_while_singing"), lambda v: v <= g["jaw_singing_max"]),
        "yaw_range_deg": chk(hm.get("yaw_range_deg"), lambda v: v <= g["yaw_max"]),
        "pitch_range_deg": chk(hm.get("pitch_range_deg"), lambda v: v <= g["pitch_max"]),
        "roll_range_deg": chk(hm.get("roll_range_deg"), lambda v: v <= g["roll_max"]),
        "head_speed_mean_deg_s": chk(hm.get("angular_speed_mean_deg_s"), lambda v: v <= g["head_speed_max"]),
        "brow_std_max": chk(brow, lambda v: v <= g["brow_std_max"]),
    }
    info = {}
    if selfie:
        info["aspect_change"] = round(fr.get("aspect_w_over_h", 0) / selfie["aspect_w_over_h"] - 1, 3) if fr else None
        info["reframed"] = info["aspect_change"] is None or abs(info["aspect_change"]) > g["aspect_change_max"]
    return {"accuracy_pass": all(v["pass"] for v in acc.values()), "calm_pass": all(v["pass"] for v in calm.values()),
            "accuracy": acc, "calm": calm, "framing": info,
            "failed": [k for k, v in {**acc, **calm}.items() if not v["pass"]]}


def _json(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if math.isnan(o) else float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def summary_markdown(r: dict) -> str:
    i, s = r["integrity"], r["soundtrack"]
    lines = [f"**{r['video']}** — {i['width']}x{i['height']} @ {i['fps']:g} fps, {i['decoded_frames']} frames "
             f"(expected {i['expected_frames']}), duration error {i['duration_error_ms']} ms, "
             f"H.264/AAC: {i['h264_aac_mp4']}, decode errors: {i['decode_errors']}",
             f"- Soundtrack vs original: lag {s['audio_lag_ms']} ms, correlation {s['correlation']}, SNR {s['snr_db_vs_original']} dB"]
    sn = r.get("syncnet_vocals", {})
    if "error" in sn:
        lines.append(f"- SyncNet: not available ({sn['error'][:120]})")
    elif sn:
        lines.append(f"- SyncNet (isolated vocals): offset {sn['av_offset_frames_25fps']} frames, "
                     f"confidence {sn['confidence_LSE_C']}, min dist {sn['min_dist_LSE_D']}")
    lv = r.get("lip_vs_vocals")
    if lv:
        lines.append(f"- Jaw vs vocal energy: best lag {lv['best_lag_ms']} ms (r={lv['corr_at_best_lag']}); "
                     f"jawOpen singing {lv['jawOpen_mean_while_singing']} vs pauses {lv['jawOpen_mean_in_pauses']}")
    fd, hm = r.get("face_dynamics"), r.get("head_motion")
    if fd:
        lines.append(f"- Blinks {fd['blinks']} ({fd['blinks_per_min']}/min), brow movement std "
                     f"{fd['brow_inner_up_std']}/{fd['brow_outer_up_std']}, brow asymmetry {fd['brow_asymmetry_mean']}")
    if hm:
        lines.append(f"- Head: yaw {hm['yaw_range_deg']}°, pitch {hm['pitch_range_deg']}°, roll {hm['roll_range_deg']}° range; "
                     f"mean speed {hm['angular_speed_mean_deg_s']}°/s; max jump {hm['max_single_frame_jump_deg']}°")
    idn = r.get("identity", {})
    if "cosine_mean" in idn:
        lines.append(f"- Identity (SFace cosine to selfie): mean {idn['cosine_mean']}, min {idn['cosine_min']}, "
                     f"below threshold {idn['frac_below_same_person_threshold'] * 100:.0f}% of frames, "
                     f"drift {idn['drift_first_third_vs_last_third']}")
    t = r.get("temporal", {})
    lines.append(f"- Background frame diff {t.get('background_frame_diff_mean')} (p99 {t.get('background_frame_diff_p99')}), "
                 f"luminance flicker {t.get('luminance_flicker_std')}; face tracked in {r['face_tracking_rate'] * 100:.0f}% of frames")
    lines.append("- Needs human judgement: " + "; ".join(r["requires_human_evaluation"][:4]) + " …")
    return "\n".join(lines)
