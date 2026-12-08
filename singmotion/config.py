"""Paths and settings. Secrets come from the environment / .env, never from source code."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# The cloud API container (the phone API in singmotion/modal_app.py) runs this same package with its tools baked into the image and
# its data on a Modal Volume: SINGMOTION_TOOLS_DIR / SINGMOTION_DATA_DIR point there. On the PC both are unset.
TOOLS = Path(os.environ.get("SINGMOTION_TOOLS_DIR") or ROOT / "tools")
MODELS = TOOLS / "models"
FFMPEG_DIR = TOOLS / "ffmpeg"
_exe = ".exe" if os.name == "nt" else ""
FFMPEG = str(FFMPEG_DIR / f"ffmpeg{_exe}") if (FFMPEG_DIR / f"ffmpeg{_exe}").exists() else (shutil.which("ffmpeg")
                                                                                         or str(FFMPEG_DIR / f"ffmpeg{_exe}"))
FFPROBE = str(FFMPEG_DIR / f"ffprobe{_exe}") if (FFMPEG_DIR / f"ffprobe{_exe}").exists() else (
    shutil.which("ffprobe") or str(FFMPEG_DIR / f"ffprobe{_exe}"))
SYNCNET_REPO = TOOLS / "syncnet_python"

DATA = Path(os.environ.get("SINGMOTION_DATA_DIR") or ROOT)
INPUTS = DATA / "inputs"
OUTPUTS = DATA / "outputs"
JOBS = DATA / "jobs"
REPORTS = DATA / "reports"
for _d in (INPUTS, OUTPUTS, JOBS, REPORTS):
    _d.mkdir(parents=True, exist_ok=True)

# Make the project-local ffmpeg visible to child processes (SyncNet, librosa/audioread)
# without touching the system PATH.
if FFMPEG_DIR.exists() and str(FFMPEG_DIR) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(FFMPEG_DIR) + os.pathsep + os.environ.get("PATH", "")

# Cloud settings. The developer must explicitly enable paid cloud generation.
CLOUD_ENABLED = os.environ.get("SINGMOTION_CLOUD_ENABLED", "0") == "1"
MODAL_APP_NAME = os.environ.get("SINGMOTION_MODAL_APP", "singmotion-ai")
DEFAULT_GPU = os.environ.get("SINGMOTION_GPU", "H100")
# Hard stop: refuse to submit a job whose estimated cost exceeds this (USD).
MAX_JOB_COST_USD = float(os.environ.get("SINGMOTION_MAX_JOB_COST_USD", "5"))
# Hard stop for the whole evaluation: logged spend + this job's estimate may not exceed it (USD).
TOTAL_BUDGET_USD = float(os.environ.get("SINGMOTION_TOTAL_BUDGET_USD", "30"))

# Optional spending phase: records are tagged with it and its own cap applies on top of the total budget.
PHASE = os.environ.get("SINGMOTION_PHASE", "").strip()
PHASE_BUDGET_USD = float(os.environ.get("SINGMOTION_PHASE_BUDGET_USD", "0") or 0)
# Clip length: 10 s is the default and maximum for the app and API. 12 s is developer-only
# (SINGMOTION_DEVELOPER=1, or developer=True in scripts).
DEFAULT_DURATION_S = 10
MAX_DURATION_S = 10
DEVELOPER_MAX_DURATION_S = 12
DEVELOPER = os.environ.get("SINGMOTION_DEVELOPER", "0") == "1"

SUPPORTED_IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
SUPPORTED_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac"}
