"""Selfie checks: face detection, landmarks, quality, identity embedding.

Models (all permissive licences, run locally on CPU):
  - YuNet face detector (OpenCV Zoo, MIT)            -> box + 5 landmarks
  - SFace face recognizer (OpenCV Zoo, Apache-2.0)    -> 128-d identity embedding
  - MediaPipe Face Landmarker (Google, Apache-2.0)    -> 478 landmarks, 52 blendshapes, head pose
InsightFace is deliberately NOT used: its released model weights are non-commercial.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .config import MODELS

YUNET = MODELS / "face_detection_yunet_2023mar.onnx"
SFACE = MODELS / "face_recognition_sface_2021dec.onnx"
LANDMARKER = MODELS / "face_landmarker.task"
SFACE_SAME_PERSON_COS = 0.363  # OpenCV's published cosine threshold for SFace


def imread_rgb(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)  # unicode-safe on Windows
    bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)  # applies EXIF orientation
    if bgr is None:
        raise ValueError(f"Could not read image {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


@lru_cache(maxsize=1)
def _recognizer():
    return cv2.FaceRecognizerSF.create(str(SFACE), "")


def detect_faces(rgb: np.ndarray, score: float = 0.6) -> np.ndarray:
    """Returns Nx15 array: x, y, w, h, 5 landmarks (re, le, nose, rmouth, lmouth), score."""
    h, w = rgb.shape[:2]
    det = cv2.FaceDetectorYN.create(str(YUNET), "", (w, h), score, 0.3, 5000)
    _, faces = det.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    if faces is None:
        return np.zeros((0, 15), np.float32)
    return faces[np.argsort(-faces[:, 2] * faces[:, 3])]  # largest first


def identity_embedding(rgb: np.ndarray, face: np.ndarray) -> np.ndarray:
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    aligned = _recognizer().alignCrop(bgr, face)
    f = _recognizer().feature(aligned).flatten()
    return f / (np.linalg.norm(f) + 1e-9)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def make_landmarker(video_mode: bool = False):
    import mediapipe as mp
    from mediapipe.tasks.python import vision
    from mediapipe.tasks.python.core.base_options import BaseOptions

    opts = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(LANDMARKER)),
        running_mode=vision.RunningMode.VIDEO if video_mode else vision.RunningMode.IMAGE,
        num_faces=1,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,
    )
    return vision.FaceLandmarker.create_from_options(opts), mp


def pose_from_matrix(m: np.ndarray) -> tuple[float, float, float]:
    """(yaw, pitch, roll) degrees from MediaPipe's 4x4 facial transformation matrix."""
    r = np.asarray(m)[:3, :3]
    r = r / np.linalg.norm(r, axis=0, keepdims=True)
    pitch = np.degrees(np.arctan2(r[2, 1], r[2, 2]))
    yaw = np.degrees(np.arcsin(-np.clip(r[2, 0], -1, 1)))
    roll = np.degrees(np.arctan2(r[1, 0], r[0, 0]))
    return float(yaw), float(pitch), float(roll)


@dataclass
class SelfieReport:
    ok: bool
    messages: list[str]
    metrics: dict
    embedding: np.ndarray | None
    annotated: np.ndarray


def analyse_selfie(path: str | Path) -> SelfieReport:
    rgb = imread_rgb(path)
    h, w = rgb.shape[:2]
    msgs: list[str] = []
    m: dict = {"width": w, "height": h, "aspect_ratio": round(w / h, 4)}
    faces = detect_faces(rgb)
    m["faces_detected"] = int(len(faces))
    ann = rgb.copy()
    if len(faces) == 0:
        return SelfieReport(False, ["No face detected. Use a clear, front-facing portrait."], m, None, ann)
    if len(faces) > 1:
        msgs.append(f"{len(faces)} faces found; the largest one will be animated.")
    f = faces[0]
    x, y, fw, fh = (int(v) for v in f[:4])
    lm = f[4:14].reshape(5, 2)
    m["face_box"] = [x, y, fw, fh]
    m["face_detect_score"] = round(float(f[14]), 3)
    m["face_height_px"] = fh
    m["face_area_fraction"] = round(fw * fh / (w * h), 4)

    # Quality: sharpness (variance of Laplacian on the face), exposure.
    x0, y0 = max(x, 0), max(y, 0)
    crop = cv2.cvtColor(rgb[y0:y0 + fh, x0:x0 + fw], cv2.COLOR_RGB2GRAY)
    m["face_sharpness_laplacian_var"] = round(float(cv2.Laplacian(crop, cv2.CV_64F).var()), 1)
    m["face_mean_brightness"] = round(float(crop.mean()), 1)
    m["face_clipped_highlights_pct"] = round(float((crop > 250).mean() * 100), 2)

    # Geometry from the 5 landmarks: in-plane roll and a coarse yaw proxy.
    re_, le_, nose = lm[0], lm[1], lm[2]
    eye_d = np.linalg.norm(le_ - re_)
    m["roll_deg_5pt"] = round(float(np.degrees(np.arctan2(le_[1] - re_[1], le_[0] - re_[0]))), 1)
    m["yaw_proxy"] = round(float((nose[0] - (re_[0] + le_[0]) / 2) / (eye_d + 1e-6)), 3)

    # MediaPipe: head pose + baseline expression of the reference photo.
    try:
        lmk, mp = make_landmarker(False)
        res = lmk.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
        if res.face_blendshapes:
            bs = {c.category_name: c.score for c in res.face_blendshapes[0]}
            yaw, pitch, roll = pose_from_matrix(res.facial_transformation_matrixes[0])
            m["head_pose_deg"] = {"yaw": round(yaw, 1), "pitch": round(pitch, 1), "roll": round(roll, 1)}
            m["baseline_jawOpen"] = round(bs.get("jawOpen", 0), 3)
            m["baseline_smile"] = round((bs.get("mouthSmileLeft", 0) + bs.get("mouthSmileRight", 0)) / 2, 3)
            m["baseline_eyeBlink"] = round((bs.get("eyeBlinkLeft", 0) + bs.get("eyeBlinkRight", 0)) / 2, 3)
            if abs(yaw) > 30:
                msgs.append(f"Head is turned {yaw:.0f} deg; near-frontal (<20 deg) gives the best lip sync.")
            if m["baseline_eyeBlink"] > 0.5:
                msgs.append("Eyes look closed or half closed in the photo.")
            if m["baseline_jawOpen"] > 0.35:
                msgs.append("Mouth is wide open in the photo; a closed or slightly open mouth works best.")
        lmk.close()
    except Exception as e:  # mediapipe optional
        m["mediapipe_error"] = str(e)[:200]

    if fh < 160:
        msgs.append(f"Face is small ({fh}px tall). 256px+ recommended; identity detail may be lost.")
    if min(w, h) < 512:
        msgs.append(f"Image is low resolution ({w}x{h}). 720p output needs at least ~720px on the short side.")
    if m["face_sharpness_laplacian_var"] < 40:
        msgs.append("Face looks blurry (low sharpness).")
    if m["face_mean_brightness"] < 60:
        msgs.append("Face is dark / underexposed.")
    if m["face_clipped_highlights_pct"] > 5:
        msgs.append("Face has blown-out highlights.")

    emb = identity_embedding(rgb, f)
    cv2.rectangle(ann, (x, y), (x + fw, y + fh), (0, 255, 0), max(2, w // 400))
    for p in lm:
        cv2.circle(ann, (int(p[0]), int(p[1])), max(3, w // 300), (255, 0, 0), -1)
    if not msgs:
        msgs.append("Selfie looks good: one clear face, adequate size, sharpness and exposure.")
    return SelfieReport(True, msgs, m, emb, ann)


def prepare_reference(path: str | Path, out_png: str | Path, max_side: int = 2048) -> Path:
    """Lossless PNG copy in the ORIGINAL aspect ratio (no crop, no beautification)."""
    rgb = imread_rgb(path)
    h, w = rgb.shape[:2]
    if max(h, w) > max_side:
        s = max_side / max(h, w)
        rgb = cv2.resize(rgb, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    Path(out_png).write_bytes(buf.tobytes())
    return Path(out_png)
