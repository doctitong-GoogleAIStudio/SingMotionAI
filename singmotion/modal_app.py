"""Cloud GPU side of SingMotion AI (Modal, https://modal.com).

Nothing here runs or costs money until the developer:
  1. creates a Modal account and runs `modal token new` (stores the token in %USERPROFILE%\\.modal.toml,
     never in this repo),
  2. deploys:            .venv\\Scripts\\modal deploy singmotion/modal_app.py
  3. downloads weights:  .venv\\Scripts\\python -m singmotion.cloud download --model longcat   (CPU only)
  4. sets SINGMOTION_CLOUD_ENABLED=1 in .env.

Containers scale to zero: you pay per second only while a generation runs.
Generators: uploaded selfies/songs exist only in the container's /tmp for the duration of one call and are
not written to the weights volume. Modal is the only third party that receives media.
Phone API (end of this file): the photo and song wait on the private volume "singmotion-api-data" only until their
job ends; the finished video stays there until the phone downloads it and deletes it.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

import modal

APP_NAME = os.environ.get("SINGMOTION_MODAL_APP", "singmotion-ai")
app = modal.App(APP_NAME)
weights = modal.Volume.from_name("singmotion-weights", create_if_missing=True)
W = "/weights"

# Pinned upstream commits (recorded in every result for reproducibility). "HEAD" = resolved at build.
LONGCAT_REF = os.environ.get("LONGCAT_REF", "main")
INFINITETALK_REF = os.environ.get("INFINITETALK_REF", "main")
WAN22_REF = os.environ.get("WAN22_REF", "main")
LATENTSYNC_REF = os.environ.get("LATENTSYNC_REF", "a229c3948406bc2cf6eaf4873e662e70c6a04746")   # main, 2026-12-03

FA_TORCH26 = ("https://github.com/Dao-AILab/flash-attention/releases/download/v2.7.4.post1/"
              "flash_attn-2.7.4.post1+cu12torch2.6cxx11abiFALSE-cp311-cp311-linux_x86_64.whl")
FA_TORCH24 = ("https://github.com/Dao-AILab/flash-attention/releases/download/v2.7.4.post1/"
              "flash_attn-2.7.4.post1+cu12torch2.4cxx11abiFALSE-cp311-cp311-linux_x86_64.whl")

_base = (modal.Image.from_registry("nvidia/cuda:12.4.1-cudnn-devel-ubuntu22.04", add_python="3.11")
         # clang: Modal's Python is built with clang, so C/C++ extensions (diffq, insightface) need it
         .apt_install("git", "ffmpeg", "libgl1", "libglib2.0-0", "libsndfile1", "clang")
         .env({"HF_HUB_ENABLE_HF_TRANSFER": "1", "HF_HOME": f"{W}/hf_cache", "PYTHONUNBUFFERED": "1"}))

torch26 = _base.pip_install("torch==2.6.0", "torchvision==0.21.0", "torchaudio==2.6.0",
                            index_url="https://download.pytorch.org/whl/cu124").pip_install(
    "ninja", "psutil", "packaging", "wheel", FA_TORCH26, "huggingface_hub[hf_transfer]==0.30.2")

longcat_image = torch26.run_commands(
    f"git clone https://github.com/meituan-longcat/LongCat-Video /opt/LongCat-Video && cd /opt/LongCat-Video && git checkout {LONGCAT_REF}",
    # requirements_avatar.txt lists two names that do not exist on PyPI: libsndfile1 (an apt package, installed
    # in _base) and tritonserverclient (unused by the single-person script). Filter them out.
    "cd /opt/LongCat-Video && pip install -r requirements.txt && "
    "grep -v -E '^(libsndfile1|tritonserverclient)' requirements_avatar.txt > /tmp/req_avatar.txt && "
    "pip install -r /tmp/req_avatar.txt",
)

wan22_image = torch26.run_commands(
    f"git clone https://github.com/Wan-Video/Wan2.2 /opt/Wan2.2 && cd /opt/Wan2.2 && git checkout {WAN22_REF}",
    "cd /opt/Wan2.2 && pip install -r requirements.txt && (test -f requirements_s2v.txt && pip install -r requirements_s2v.txt || true)",
)

infinitetalk_image = (_base
    .pip_install("torch==2.4.1", "torchvision==0.19.1", "torchaudio==2.4.1",
                 index_url="https://download.pytorch.org/whl/cu121")
    .pip_install("xformers==0.0.28", index_url="https://download.pytorch.org/whl/cu121")
    .pip_install("misaki[en]", "ninja", "psutil", "packaging", "wheel", FA_TORCH24, "librosa",
                 "huggingface_hub[hf_transfer]==0.30.2")
    .run_commands(
        f"git clone https://github.com/MeiGen-AI/InfiniteTalk /opt/InfiniteTalk && cd /opt/InfiniteTalk && git checkout {INFINITETALK_REF}",
        "cd /opt/InfiniteTalk && pip install -r requirements.txt",
    ))

latentsync_image = (_base
    .run_commands(
        f"git clone https://github.com/bytedance/LatentSync /opt/LatentSync && cd /opt/LatentSync && git checkout {LATENTSYNC_REF}",
        "cd /opt/LatentSync && pip install -r requirements.txt",
    )
    .pip_install("huggingface_hub[hf_transfer]"))

# Scene staging (optional step before animation): Qwen-Image-Edit-2511 (Apache-2.0) re-photographs the person from
# the selfie in a developer-described scene/framing. The video models animate whatever still they are given, so a
# new location or camera angle has to be created in the still first.
qwen_edit_image = torch26.pip_install("diffusers>=0.36.0", "transformers>=4.51.3", "accelerate>=1.2",
                                      "sentencepiece", "protobuf", "pillow")

# ----------------------------------------------------------------------------- weights
WEIGHT_SETS = {
    "longcat": [
        ("meituan-longcat/LongCat-Video", "LongCat-Video",
         dict(allow_patterns=["tokenizer/*", "text_encoder/*", "vae/*", "*.json", "*.md", "LICENSE*"])),
        ("meituan-longcat/LongCat-Video-Avatar-1.6", "LongCat-Video-Avatar-1.6",
         dict(ignore_patterns=["base_model_int8/*", "assets/*"])),
    ],
    "infinitetalk": [
        ("Wan-AI/Wan2.1-I2V-14B-480P", "Wan2.1-I2V-14B-480P", dict(ignore_patterns=["examples/*", "assets/*"])),
        ("TencentGameMate/chinese-wav2vec2-base", "chinese-wav2vec2-base", dict()),
        ("TencentGameMate/chinese-wav2vec2-base", "chinese-wav2vec2-base",
         dict(allow_patterns=["model.safetensors"], revision="refs/pr/1")),
        ("MeiGen-AI/InfiniteTalk", "InfiniteTalk", dict(allow_patterns=["single/*", "LICENSE*", "README.md"])),
    ],
    "wan22_s2v": [("Wan-AI/Wan2.2-S2V-14B", "Wan2.2-S2V-14B", dict(ignore_patterns=["examples/*", "assets/*"]))],
    "latentsync": [("ByteDance/LatentSync-1.6", "LatentSync-1.6",
                    dict(allow_patterns=["latentsync_unet.pt", "whisper/tiny.pt", "*.md", "LICENSE*"]))],
    "qwen_edit": [("Qwen/Qwen-Image-Edit-2511", "Qwen-Image-Edit-2511", dict())],
}


@app.function(image=_base.pip_install("huggingface_hub[hf_transfer]==0.30.2"), volumes={W: weights},
              timeout=4 * 3600, cpu=4, memory=8192)
def download_weights(model: str) -> dict:
    """CPU-only container: download one model's weights into the persistent volume."""
    from huggingface_hub import snapshot_download

    t0, out = time.time(), []
    for repo, sub, kw in WEIGHT_SETS[model]:
        p = snapshot_download(repo_id=repo, local_dir=f"{W}/{sub}", **kw)
        out.append({"repo": repo, "path": p})
    weights.commit()
    size = subprocess.run(["du", "-sh"] + [f"{W}/{s}" for _, s, _ in WEIGHT_SETS[model]],
                          capture_output=True, text=True).stdout
    return {"model": model, "seconds": round(time.time() - t0), "items": out, "du": size}


# ----------------------------------------------------------------------------- helpers
class _VramMonitor(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.stop, self.name = 0, False, ""

    def run(self):
        while not self.stop:
            try:
                o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,name", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True).stdout.strip().split(",")
                self.peak = max(self.peak, int(o[0]))
                self.name = o[1].strip()
            except Exception:
                pass
            time.sleep(1)


def _run(cmd: list[str], cwd: str, log: list[str], env: dict | None = None, stamps: list | None = None):
    print("$", " ".join(cmd), flush=True)
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env={**os.environ, **(env or {})})
    for line in p.stdout:
        print(line, end="", flush=True)
        log.append(line)
        if stamps is not None:
            stamps.append((time.time(), line))
    if p.wait() != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {' '.join(cmd)}\n" + "".join(log[-60:]))


def _git_rev(path: str) -> str:
    return subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def _newest_mp4(d: Path) -> Path:
    vids = sorted(d.rglob("*.mp4"), key=lambda p: p.stat().st_mtime)
    if not vids:
        raise RuntimeError(f"no mp4 produced in {d}")
    return vids[-1]


def _job(image_png: bytes, audio_wav: bytes) -> tuple[Path, Path, Path]:
    d = Path(f"/tmp/job_{int(time.time() * 1000)}")
    (d / "out").mkdir(parents=True)
    (d / "ref.png").write_bytes(image_png)
    (d / "vocals.wav").write_bytes(audio_wav)
    return d, d / "ref.png", d / "vocals.wav"


def _result(video: Path, t0: float, t_gen: float, mon: _VramMonitor, log: list[str], meta: dict) -> dict:
    mon.stop = True
    return {"video": video.read_bytes(), "gpu": mon.name, "peak_vram_mb": mon.peak,
            "seconds_total": round(time.time() - t0, 1), "seconds_generation": round(time.time() - t_gen, 1),
            "log_tail": "".join(log[-80:]), **meta}


GPU_FUNC = dict(volumes={W: weights}, timeout=2 * 3600, gpu=os.environ.get("SINGMOTION_GPU", "A100-80GB"), memory=65536, cpu=8)


# ----------------------------------------------------------------------------- scene staging
@app.function(image=qwen_edit_image, **{**GPU_FUNC, "timeout": 3600})
def gen_scene_images(image_png: bytes | list[bytes], prompt: str | list[str], seeds: list[int], width: int = 928,
                     height: int = 1664, steps: int = 40, true_cfg: float = 4.0, negative_prompt: str = " ") -> dict:
    """Identity-preserving re-staging of the selfie (Qwen-Image-Edit-2511). Returns one PNG per seed.
    `prompt` may be a list aligned with `seeds` (several scenes in one call, model loaded once)."""
    prompts = prompt if isinstance(prompt, list) else [prompt] * len(seeds)
    import io

    import torch
    from diffusers import QwenImageEditPlusPipeline
    from PIL import Image

    t0 = time.time()
    mon = _VramMonitor(); mon.start()
    pipe = QwenImageEditPlusPipeline.from_pretrained(f"{W}/Qwen-Image-Edit-2511", torch_dtype=torch.bfloat16).to("cuda")
    t_load = time.time() - t0
    # several input images: "image 1", "image 2", ... in the prompt (Qwen-Image-Edit-Plus multi-image editing)
    src = [Image.open(io.BytesIO(b)).convert("RGB") for b in (image_png if isinstance(image_png, list) else [image_png])]
    images, t_gen = [], time.time()
    for s, pr in zip(seeds, prompts):
        out = pipe(image=src, prompt=pr, negative_prompt=negative_prompt, width=width, height=height,
                   num_inference_steps=steps, true_cfg_scale=true_cfg, guidance_scale=1.0,
                   generator=torch.Generator("cuda").manual_seed(s), num_images_per_prompt=1).images[0]
        b = io.BytesIO(); out.save(b, format="PNG"); images.append(b.getvalue())
    mon.stop = True
    import diffusers
    return {"images": images, "seeds": seeds, "gpu": mon.name, "peak_vram_mb": mon.peak,
            "seconds_load": round(t_load, 1), "seconds_generation": round(time.time() - t_gen, 1),
            "seconds_total": round(time.time() - t0, 1), "model": "Qwen-Image-Edit-2511",
            "diffusers": diffusers.__version__, "size": f"{width}x{height}", "steps": steps, "true_cfg": true_cfg}


# ----------------------------------------------------------------------------- generators
# FlashAttention 3 for Hopper ("calm fast" preset). The image has FlashAttention 2 only and FA3 has no PyPI wheel, so
# we take the prebuilt FA3 kernel for exactly our stack (torch 2.6, cxx11abi=0, CUDA 12.4, x86_64) from the Hugging
# Face kernels hub (kernels-community/flash-attn3, BSD-3-Clause), pinned to a revision. LongCat imports
# `flash_attn_interface.flash_attn_func`; a one-line shim maps that name to the kernel package.
FA3_REPO, FA3_REV = "kernels-community/flash-attn3", "e29f138fc363b396e5d2706c8a5f6fa7d36f41e0"
FA3_BUILD = "build/torch26-cxx98-cu124-x86_64-linux/flash_attn3"
longcat_fast_image = longcat_image.run_commands(
    # HF_HOME points into /weights (the volume mount point); download with a temporary cache instead, because Modal
    # cannot mount a volume on a non-empty path
    "HF_HOME=/tmp/hf_build python -c \"from huggingface_hub import hf_hub_download as d; "
    f"[d('{FA3_REPO}', '{FA3_BUILD}/' + f, revision='{FA3_REV}', local_dir='/opt/fa3_src') for f in "
    "('__init__.py', '_ops.py', 'flash_attn_interface.py', '_flash_attn3_557701f.abi3.so')]\"",
    f"mkdir -p /opt/fa3 && mv /opt/fa3_src/{FA3_BUILD} /opt/fa3/flash_attn3 && rm -rf /opt/fa3_src /tmp/hf_build && "
    f"rm -rf {W} && "
    "printf 'from flash_attn3 import flash_attn_func, flash_attn_varlen_func  # SingMotion FA3 shim\\n' "
    "> /opt/fa3/flash_attn_interface.py",
)

_FA3_PATCH = '''        dit = dit.to(local_rank)
        if os.environ.get("SM_FA3") == "1":  # SingMotion: FlashAttention 3 on Hopper
            _n = 0
            for _m in dit.modules():
                if hasattr(_m, "enable_flashattn3"):
                    _m.enable_flashattn3, _m.enable_flashattn2 = True, False
                    _n += 1
            print(f"SINGMOTION_FA3 enabled on {_n} attention modules", flush=True)
'''


def _longcat(image_png: bytes, audio_wav: bytes, prompt: str, num_segments: int, resolution: str, distill: bool,
             text_cfg: float | None, audio_cfg: float | None, negative_prompt: str | None,
             nproc: int = 1, fa3: bool = False) -> dict:
    import json
    import re

    t0, log, stamps = time.time(), [], []
    mon = _VramMonitor(); mon.start()
    d, img, wav = _job(image_png, audio_wav)
    repo = "/opt/LongCat-Video"
    (d / "input.json").write_text(json.dumps({"prompt": prompt, "cond_image": str(img),
                                              "cond_audio": {"person1": str(wav)}}))
    script, env = "run_demo_avatar_single_audio_to_video.py", {}
    guided = text_cfg is not None or audio_cfg is not None or negative_prompt is not None
    fa3_info = None
    if fa3:
        chk = subprocess.run(["python", "-c", "import flash_attn_interface as f; print(f.flash_attn_func.__module__)"],
                             capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "/opt/fa3"})
        fa3_info = {"import_ok": chk.returncode == 0, "detail": (chk.stdout or chk.stderr)[-300:]}
        fa3 = chk.returncode == 0   # fall back to FlashAttention 2 (reported) if the kernel does not load
    if guided or fa3:
        src = Path(repo, "run_demo_avatar_single_audio_to_video.py").read_text()
        if guided:
            old = "        text_guidance_scale = 1.0\n        audio_guidance_scale = 1.0\n"
            if src.count(old) != 1:
                raise RuntimeError("LongCat script changed upstream: distilled-CFG override not found")
            src = src.replace(old, "        pass  # SingMotion: keep the CLI guidance scales\n")
            src, n = re.subn(r'negative_prompt = ".*?"\n', 'negative_prompt = os.environ["SM_NEGATIVE_PROMPT"]\n',
                             src, count=1)
            if n != 1:
                raise RuntimeError("LongCat script changed upstream: negative prompt line not found")
            env.update({"SM_NEGATIVE_PROMPT": negative_prompt or ""})
        if fa3:
            anchor = "        dit = dit.to(local_rank)\n"
            if src.count(anchor) != 1:
                raise RuntimeError("LongCat script changed upstream: DiT placement line not found")
            src = src.replace(anchor, _FA3_PATCH)
            env.update({"SM_FA3": "1", "PYTHONPATH": "/opt/fa3"})
        script = "run_avatar_singmotion_guided.py"
        Path(repo, script).write_text(src)
        # guidance doubles the DiT batch; at 720p that exceeds 80 GB on one H100 -> H200 or 2-GPU context parallel
        env["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
    if nproc > 2:
        env["LONGCAT_A2A_WORKSPACE"] = "1"   # LongCat README: needed for more than 2 GPUs
    cmd = ["torchrun", f"--nproc_per_node={nproc}", script,
           f"--context_parallel_size={nproc}", f"--checkpoint_dir={W}/LongCat-Video-Avatar-1.6", "--stage_1=ai2v",
           f"--input_json={d / 'input.json'}", f"--output_dir={d / 'out'}", f"--resolution={resolution}",
           f"--num_segments={num_segments}", "--model_type", "avatar-v1.6"]
    if distill:
        cmd += ["--use_distill", "--mix_steps=4", "--mix_alpha=1.0"]
    else:
        cmd += ["--mix_steps=0", "--num_inference_steps=50", "--text_guidance_scale=4.0", "--audio_guidance_scale=4.0"]
    if num_segments > 1:
        cmd += ["--ref_img_index=10", "--mask_frame_range=0"]
    if guided:
        cmd += [f"--text_guidance_scale={1.0 if text_cfg is None else text_cfg}",
                f"--audio_guidance_scale={1.0 if audio_cfg is None else audio_cfg}"]
    t_gen = time.time()
    _run(cmd, cwd=repo, log=log, env=env, stamps=stamps)
    # split: process start + model load (until the first denoising progress line) vs denoising + decode
    first_step = next((ts for ts, ln in stamps if ln.lstrip().startswith("Denoising")), None)
    fa3_on = any("SINGMOTION_FA3 enabled" in ln for _, ln in stamps)
    return _result(_newest_mp4(d / "out"), t0, t_gen, mon, log,
                   {"model": "LongCat-Video-Avatar-1.6", "commit": _git_rev(repo), "resolution": resolution,
                    "distill": distill, "num_segments": num_segments, "text_cfg": text_cfg, "audio_cfg": audio_cfg,
                    "negative_prompt": negative_prompt, "nproc": nproc, "fa3_requested": fa3_info is not None,
                    "fa3_active": fa3_on, "fa3_check": fa3_info,
                    "seconds_model_load": round(first_step - t_gen, 1) if first_step else None,
                    "seconds_denoise_decode": round(time.time() - first_step, 1) if first_step else None,
                    "command": " ".join(cmd)})


@app.function(image=longcat_image, **GPU_FUNC)
def gen_longcat(image_png: bytes, audio_wav: bytes, prompt: str, num_segments: int,
                resolution: str = "720p", distill: bool = True, text_cfg: float | None = None,
                audio_cfg: float | None = None, negative_prompt: str | None = None) -> dict:
    """text_cfg / audio_cfg / negative_prompt (optional): in distilled mode the upstream script forces both guidance
    scales to 1.0 (CFG off, negative prompt unused). When any is given we run a patched copy of the script that keeps
    the CLI scales and uses our negative prompt. audio_cfg < 1 interpolates toward the audio-free prediction
    (weaker, smaller mouth motion); text_cfg > 1 pushes away from the negative prompt. Costs 3 DiT passes per step."""
    return _longcat(image_png, audio_wav, prompt, num_segments, resolution, distill, text_cfg, audio_cfg,
                    negative_prompt)


@app.function(image=longcat_fast_image, **{**GPU_FUNC, "gpu": "H100:2", "memory": 131072, "cpu": 16})
def gen_longcat_fast(image_png: bytes, audio_wav: bytes, prompt: str, num_segments: int,
                     text_cfg: float | None = 2.5, audio_cfg: float | None = 0.55, negative_prompt: str | None = None,
                     resolution: str = "480p", fa3: bool = True) -> dict:
    """"Calm fast" preset (benchmark and fallback): 480p, two H100s with context parallel 2, FlashAttention 3, and the
    calm guidance (default text 2.5, audio 0.55, negative prompt; text 2.5 passed both bake-off gates). No --use_int8 (the README supports it for
    avatar-v1.5 only). Cold start (container + model load) is reported separately from denoising."""
    return _longcat(image_png, audio_wav, prompt, num_segments, resolution, True, text_cfg, audio_cfg,
                    negative_prompt, nproc=2, fa3=fa3)


@app.function(image=longcat_fast_image, **{**GPU_FUNC, "gpu": "H100"})
def gen_longcat_calm1(image_png: bytes, audio_wav: bytes, prompt: str, num_segments: int,
                      text_cfg: float | None = 2.5, audio_cfg: float | None = 0.55, negative_prompt: str | None = None,
                      resolution: str = "480p", fa3: bool = True) -> dict:
    """"Calm budget", the DEFAULT generator (developer, 2026-12-03): the calm-fast settings on ONE H100 (no context
    parallel). The model load is paid on one GPU instead of two; denoising takes ~2x as long on half the GPUs, so the
    cost per clip drops. Measured on the 10 s test: $0.82 vs $1.15, 9.7 vs 7.7 min app time, peak 69.7 GB VRAM,
    and the same gate results within noise as calm fast."""
    return _longcat(image_png, audio_wav, prompt, num_segments, resolution, True, text_cfg, audio_cfg,
                    negative_prompt, nproc=1, fa3=fa3)


@app.function(image=infinitetalk_image, **GPU_FUNC)
def gen_infinitetalk(image_png: bytes, audio_wav: bytes, prompt: str, size: str = "infinitetalk-720",
                     sample_steps: int = 40, text_cfg: float = 5.0, audio_cfg: float = 4.0) -> dict:
    import json

    t0, log = time.time(), []
    mon = _VramMonitor(); mon.start()
    d, img, wav = _job(image_png, audio_wav)
    repo = "/opt/InfiniteTalk"
    ex = json.loads(Path(repo, "examples/single_example_image.json").read_text())
    ex["prompt"] = prompt
    keys = [k for k in ("cond_video", "cond_image") if k in ex] or ["cond_video"]
    for k in keys:
        ex[k] = str(img)
    ex["cond_audio"] = {"person1": str(wav)}
    (d / "input.json").write_text(json.dumps(ex))
    cmd = ["python", "generate_infinitetalk.py", "--ckpt_dir", f"{W}/Wan2.1-I2V-14B-480P",
           "--wav2vec_dir", f"{W}/chinese-wav2vec2-base",
           "--infinitetalk_dir", f"{W}/InfiniteTalk/single/infinitetalk.safetensors",
           "--input_json", str(d / "input.json"), "--size", size, "--sample_steps", str(sample_steps),
           "--sample_text_guide_scale", str(text_cfg), "--sample_audio_guide_scale", str(audio_cfg),
           "--mode", "streaming", "--motion_frame", "9", "--save_file", str(d / "out" / "infinitetalk")]
    t_gen = time.time()
    _run(cmd, cwd=repo, log=log)
    return _result(_newest_mp4(d / "out"), t0, t_gen, mon, log,
                   {"model": "InfiniteTalk (Wan2.1-I2V-14B)", "commit": _git_rev(repo), "size": size,
                    "sample_steps": sample_steps, "command": " ".join(cmd)})


@app.function(image=wan22_image, **GPU_FUNC)
def gen_wan22_s2v(image_png: bytes, audio_wav: bytes, prompt: str, size: str = "1024*704") -> dict:
    t0, log = time.time(), []
    mon = _VramMonitor(); mon.start()
    d, img, wav = _job(image_png, audio_wav)
    repo = "/opt/Wan2.2"
    out = d / "out" / "s2v.mp4"
    cmd = ["python", "generate.py", "--task", "s2v-14B", "--size", size, "--ckpt_dir", f"{W}/Wan2.2-S2V-14B",
           "--offload_model", "False", "--convert_model_dtype", "--prompt", prompt,
           "--image", str(img), "--audio", str(wav), "--save_file", str(out)]
    t_gen = time.time()
    _run(cmd, cwd=repo, log=log)
    return _result(_newest_mp4(d / "out"), t0, t_gen, mon, log,
                   {"model": "Wan2.2-S2V-14B", "commit": _git_rev(repo), "size": size, "command": " ".join(cmd)})


@app.function(image=latentsync_image, **{**GPU_FUNC, "gpu": "L40S"})
def refine_latentsync(video_mp4: bytes, audio_wav: bytes, steps: int = 20, guidance: float = 1.5) -> dict:
    t0, log = time.time(), []
    mon = _VramMonitor(); mon.start()
    d = Path(f"/tmp/ls_{int(time.time() * 1000)}"); (d / "out").mkdir(parents=True)
    (d / "in.mp4").write_bytes(video_mp4); (d / "vocals.wav").write_bytes(audio_wav)
    repo = "/opt/LatentSync"
    ck = Path(repo, "checkpoints")
    if not ck.exists():
        ck.symlink_to(f"{W}/LatentSync-1.6")
    cmd = ["python", "-m", "scripts.inference", "--unet_config_path", "configs/unet/stage2_512.yaml",
           "--inference_ckpt_path", "checkpoints/latentsync_unet.pt", "--inference_steps", str(steps),
           "--guidance_scale", str(guidance), "--enable_deepcache", "--video_path", str(d / "in.mp4"),
           "--audio_path", str(d / "vocals.wav"), "--video_out_path", str(d / "out" / "refined.mp4")]
    t_gen = time.time()
    _run(cmd, cwd=repo, log=log)
    return _result(d / "out" / "refined.mp4", t0, t_gen, mon, log,
                   {"model": "LatentSync-1.6", "commit": _git_rev(repo), "command": " ".join(cmd)})


# ============================================================================ phone API (SingMotion AI Android app)
# The phone app talks only to this web API. The whole PC pipeline runs here on CPU containers (photo checks, Demucs
# vocal separation, analysis, sync correction, assessment); the video itself is the default generator above
# (gen_longcat_calm1, one H100). Access needs the bearer key in the Modal secret "singmotion-api"
# (SINGMOTION_API_TOKEN; also SINGMOTION_TOTAL_BUDGET_USD, SINGMOTION_PROVIDER_SPENT_USD, SINGMOTION_MAX_JOB_COST_USD).
# Privacy: the uploaded photo and song and the job's working files are deleted when a job ends; the finished video
# stays on the private volume until the phone has downloaded it and calls DELETE.
_ROOT = Path(__file__).resolve().parent.parent
API_DATA = "/data"
api_data = modal.Volume.from_name("singmotion-api-data", create_if_missing=True)
api_jobs = modal.Dict.from_name("singmotion-api-jobs", create_if_missing=True)
api_secret = modal.Secret.from_name("singmotion-api")
# Budget settings that must apply at once: `python -m singmotion.cloud sync-api` writes them here as well as to the
# secret, because a secret is read only when a container starts (a warm container kept the old budget).
api_config = modal.Dict.from_name("singmotion-api-config", create_if_missing=True)


def _api_cfg(key: str, default: str) -> str:
    try:
        v = api_config.get(key)
    except Exception:
        v = None
    return str(v) if v is not None else os.environ.get(key, default)
API_TOOLS = "/opt/sm_tools"

api_image = (modal.Image.debian_slim(python_version="3.11")
             # libegl1/libgles2: MediaPipe's face landmarker loads libEGL even on CPU (2026-12-08: the first phone
             # job failed in the assessment with "libEGL.so.1: cannot open shared object file")
             .apt_install("ffmpeg", "libgl1", "libglib2.0-0", "libsndfile1", "libegl1", "libgles2")
             .pip_install("torch==2.6.0", "torchaudio==2.6.0", index_url="https://download.pytorch.org/whl/cpu")
             .pip_install("numpy>=1.26,<2.3", "scipy>=1.13", "soundfile>=0.12", "librosa>=0.10.2", "demucs==4.0.1",
                          "mediapipe>=0.10.20", "av>=13.0", "matplotlib>=3.9", "python_speech_features>=0.6",
                          "fastapi>=0.115", "python-multipart>=0.0.9", "python-dotenv>=1.0", "httpx>=0.27",
                          "psutil>=6.0")
             .env({"SINGMOTION_TOOLS_DIR": API_TOOLS, "SINGMOTION_DATA_DIR": API_DATA,
                   "TORCH_HOME": f"{API_TOOLS}/torch_hub", "SINGMOTION_CLOUD_ENABLED": "1",
                   "SINGMOTION_MODAL_APP": APP_NAME, "MPLBACKEND": "Agg", "PYTHONUNBUFFERED": "1"})
             # Demucs htdemucs_ft weights baked into the image (same model as the PC pipeline)
             .run_commands("python -c \"from demucs.pretrained import get_model; get_model('htdemucs_ft')\""))
if modal.is_local():
    api_image = (api_image
                 .add_local_dir(_ROOT / "tools" / "models", f"{API_TOOLS}/models")
                 .add_local_dir(_ROOT / "tools" / "syncnet_python", f"{API_TOOLS}/syncnet_python",
                                ignore=[".git", "**/__pycache__", "img"])
                 .add_local_python_source("singmotion"))

API_MAX_PHOTO_MB, API_MAX_SONG_MB = 25, 200
API_DURATIONS = (6, 10)


def _api_spent_usd() -> float:
    """Spend this month (Modal's billing cycle; the budget renews on the 1st like the Modal usage limit it mirrors):
    Modal's own bill including the hour still running (Modal fills it in as usage happens; checked 2026-12-08),
    plus the paid-provider spend logged on the PC this month, plus the full estimate of phone jobs not finished yet
    (only partly billed)."""
    from singmotion import cloud
    month = cloud.month_start_utc().strftime("%Y-%m")
    provider = (float(_api_cfg("SINGMOTION_PROVIDER_SPENT_USD", "0") or 0)
                if _api_cfg("SINGMOTION_PROVIDER_SPENT_MONTH", month) == month else 0.0)
    unfinished = sum(float(j.get("estimate_usd") or 0) for _, j in api_jobs.items()
                     if j.get("status") in ("queued", "running") and time.time() - j.get("created", 0) < 50 * 60)
    return cloud.modal_billed_usd() + provider + unfinished


def _api_estimate(duration: float) -> dict:
    from singmotion import cloud
    return cloud.estimate(cloud.DEFAULT_MODEL, duration, "Draft (480p)")


def _api_status() -> dict:
    from singmotion import cloud
    cap = float(_api_cfg("SINGMOTION_TOTAL_BUDGET_USD", "0") or 0)
    e = _api_estimate(10)
    try:
        spent = round(_api_spent_usd(), 2)
    except Exception as ex:   # billing unavailable -> no new jobs (never guess the spend)
        return {"ok": False, "error": f"spend check unavailable: {type(ex).__name__}", "budget_usd": cap}
    left = round(cap - spent, 2)
    return {"ok": True, "model": cloud.MODELS[cloud.DEFAULT_MODEL].label.split(" (")[0].replace(" — DEFAULT", ""),
            "video_usd": e["usd"], "video_seconds": e["seconds"], "budget_usd": cap, "spent_usd": spent,
            "left_usd": left, "videos_left": max(0, int(left // (e["usd"] * 1.3))) if e["usd"] else 0,
            "durations": list(API_DURATIONS),
            # one video at a time; a job older than the runner's timeout is stale (its container died)
            "busy": any(j.get("status") in ("queued", "running") and time.time() - j.get("created", 0) < 50 * 60
                        for _, j in api_jobs.items())}


@app.function(image=api_image, volumes={API_DATA: api_data}, secrets=[api_secret], cpu=4, memory=8192,
              timeout=45 * 60)
def api_run_job(job_id: str) -> dict:
    """One phone job: the same pipeline as the PC app (run_one, default generator, calm style, auto sync fix)."""
    import shutil as sh

    from singmotion import assess as A
    from singmotion import cloud
    from singmotion.pipeline import run_one

    job = api_jobs[job_id]
    t0, lines = time.time(), []

    def upd(**kw):
        cur = api_jobs.get(job_id) or job   # merge with the latest state (the API adds call ids, may cancel)
        if cur.get("status") == "cancelled":
            return
        cur.update(kw, updated=time.time())
        api_jobs[job_id] = cur

    def log(msg: str):
        lines.append(f"[{time.time() - t0:5.0f}s] {msg}")
        upd(stage=msg[:200], log=lines[-30:])

    upd(status="running", started=time.time())
    cloud.ON_SPAWN = lambda call_id: upd(gpu_call_id=call_id)   # lets "Cancel video" stop the GPU job too
    # the per-request budget values (a container's secret env can be older)
    cloud.TOTAL_BUDGET_USD = float(_api_cfg("SINGMOTION_TOTAL_BUDGET_USD", str(cloud.TOTAL_BUDGET_USD)))
    cloud.MAX_JOB_COST_USD = float(_api_cfg("SINGMOTION_MAX_JOB_COST_USD", str(cloud.MAX_JOB_COST_USD)))
    d = Path(API_DATA, "api", job_id)
    result = {}
    try:
        api_data.reload()
        photo, song = d / job["photo_name"], d / job["song_name"]
        r = run_one(photo, song, float(job["start_s"]), float(job["duration_s"]), "Minimal movement",
                    cloud.DEFAULT_MODEL, "Draft (480p)", None, log=log, output_name=f"SingMotion_{job_id}",
                    identity_ref=photo)
        try:
            g = A.gates(r["report"], A.selfie_framing(photo))
        except Exception:   # checks could not run (see the pipeline log): deliver the video as "not checked"
            g = {"accuracy_pass": None, "calm_pass": None, "failed": ["checks did not run"]}
        rec = r["record"]
        result = dict(status="done", output=Path(r["output"]).name, usd=rec.get("usd_estimated_from_wallclock"),
                      seconds_app=(rec.get("timing") or {}).get("seconds_app_end_to_end"),
                      accuracy_pass=g["accuracy_pass"], calm_pass=g["calm_pass"], failed_checks=g["failed"],
                      sync_shift=(r.get("correction") or {}).get("applied_shift_frames", 0))
        sh.rmtree(Path(r["job_dir"]), ignore_errors=True)   # vocals, face crops, trials: not kept
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        low = err.lower()
        if "limit" in low and any(k in low for k in ("spend", "usage", "billing", "budget")):
            err = ("Modal's usage limit was reached, so the cloud stopped. Raise the limit on modal.com (Settings, "
                   "Usage and Billing) and set the same amount as SINGMOTION_TOTAL_BUDGET_USD in the PC's .env. "
                   f"({err[:200]})")
        result = dict(status="failed", error=err[:600])
    finally:
        sh.rmtree(d, ignore_errors=True)   # uploaded photo and full song: not kept
        api_data.commit()                  # the video is on the volume before the phone is told it is ready
        upd(**(result or {"status": "failed", "error": "stopped"}), seconds_total=round(time.time() - t0, 1))
    return api_jobs[job_id]


@app.function(image=api_image, cpu=2, memory=4096, timeout=600)
def api_selfcheck() -> dict:
    """CPU-only check of the phone pipeline's tools in the cloud image (cents, no GPU). Run after changing the image:
    .venv\\Scripts\\modal run singmotion/modal_app.py::api_selfcheck"""
    import numpy as np
    out = {}
    try:
        from singmotion import face as F
        img = np.zeros((256, 256, 3), np.uint8)
        lmk, mp = F.make_landmarker()
        lmk.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=img))
        vlmk, _ = F.make_landmarker(video_mode=True)   # the mode the assessment uses
        vlmk.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=img), 0)
        out["mediapipe"] = "ok"
    except Exception as e:
        out["mediapipe"] = f"FAIL {type(e).__name__}: {e}"[:300]
    try:
        from singmotion import assess as A
        A._syncnet()
        out["syncnet"] = "ok"
    except Exception as e:
        out["syncnet"] = f"FAIL {type(e).__name__}: {e}"[:300]
    try:
        from singmotion.config import FFMPEG
        out["ffmpeg"] = "ok" if subprocess.run([FFMPEG, "-version"], capture_output=True).returncode == 0 else "FAIL"
    except Exception as e:
        out["ffmpeg"] = f"FAIL {type(e).__name__}: {e}"[:300]
    try:
        from demucs.pretrained import get_model
        get_model("htdemucs_ft")
        out["demucs"] = "ok"
    except Exception as e:
        out["demucs"] = f"FAIL {type(e).__name__}: {e}"[:300]
    return out


@app.function(image=api_image, volumes={API_DATA: api_data}, secrets=[api_secret], cpu=1, memory=2048,
              timeout=600, scaledown_window=120)
@modal.concurrent(max_inputs=16)
@modal.asgi_app(label="singmotion-api")
def api():
    import hmac
    import secrets as sec

    from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
    from fastapi.responses import FileResponse
    # this module uses postponed annotations (strings); FastAPI resolves them in the module globals
    globals().update(UploadFile=UploadFile)

    web = FastAPI(title="SingMotion AI API", version="1")
    token = os.environ.get("SINGMOTION_API_TOKEN", "")

    def auth(authorization: str = Header(default="")):
        if not token or not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Missing or wrong app key")

    def own_job(job_id: str) -> dict:
        if not job_id.isalnum() or job_id not in api_jobs:
            raise HTTPException(404, "No such job")
        return api_jobs[job_id]

    @web.get("/v1/status", dependencies=[Depends(auth)])
    def status():
        return _api_status()

    @web.post("/v1/jobs", dependencies=[Depends(auth)])
    async def create(photo: UploadFile = File(...), song: UploadFile = File(...), start_s: float = Form(0.0),
                     duration_s: int = Form(10)):
        if duration_s not in API_DURATIONS:
            raise HTTPException(400, f"Length must be one of {API_DURATIONS} seconds")
        if start_s < 0:
            raise HTTPException(400, "Start time must be 0 or later")
        st = _api_status()
        if not st.get("ok"):
            raise HTTPException(503, st.get("error", "Spend check unavailable"))
        if st["busy"]:
            raise HTTPException(409, "Another video is being made. Try again when it is finished.")
        e = _api_estimate(duration_s)
        if e["usd"] > float(_api_cfg("SINGMOTION_MAX_JOB_COST_USD", "5")):
            raise HTTPException(402, f"Estimated cost ${e['usd']} is above the per-video limit")
        if st["spent_usd"] + e["usd"] * 1.3 > st["budget_usd"]:
            raise HTTPException(402, f"This month's budget is used up: ${st['spent_usd']} of ${st['budget_usd']} spent. "
                                     "It renews on the 1st. To make more videos now, raise the Modal usage limit "
                                     "and SINGMOTION_TOTAL_BUDGET_USD in the PC's .env, then start the PC app once.")
        job_id = sec.token_hex(8)
        d = Path(API_DATA, "api", job_id)
        d.mkdir(parents=True)
        names = {}
        for kind, f, limit in (("photo", photo, API_MAX_PHOTO_MB), ("song", song, API_MAX_SONG_MB)):
            ext = Path(f.filename or "").suffix.lower()[:6] or (".jpg" if kind == "photo" else ".mp4")
            if not ext[1:].isalnum():
                ext = ".jpg" if kind == "photo" else ".mp4"
            data = await f.read(limit * 1024 * 1024 + 1)
            if len(data) > limit * 1024 * 1024 or not data:
                import shutil as sh
                sh.rmtree(d, ignore_errors=True)
                raise HTTPException(413 if data else 400, f"The {kind} is {'larger than ' + str(limit) + ' MB' if data else 'empty'}")
            (d / f"{kind}{ext}").write_bytes(data)
            names[f"{kind}_name"] = f"{kind}{ext}"
        api_data.commit()
        api_jobs[job_id] = {"id": job_id, "status": "queued", "created": time.time(), "start_s": start_s,
                            "duration_s": duration_s, "estimate_usd": e["usd"], "estimate_seconds": e["seconds"],
                            "stage": "Waiting for a cloud machine...", **names}
        call = api_run_job.spawn(job_id)
        cur = api_jobs.get(job_id) or {}
        cur["call_id"] = call.object_id
        api_jobs[job_id] = cur
        return {"id": job_id, "estimate_usd": e["usd"], "estimate_seconds": e["seconds"]}

    @web.get("/v1/jobs/{job_id}", dependencies=[Depends(auth)])
    def get(job_id: str):
        j = dict(own_job(job_id))
        j.pop("photo_name", None), j.pop("song_name", None)
        j["elapsed_s"] = round(time.time() - j["created"], 1)
        return j

    @web.get("/v1/jobs/{job_id}/video", dependencies=[Depends(auth)])
    def video(job_id: str):
        j = own_job(job_id)
        if j.get("status") != "done":
            raise HTTPException(409, "The video is not ready")
        api_data.reload()
        p = Path(API_DATA, "outputs", j["output"])
        if not p.exists():
            raise HTTPException(410, "The video was already deleted")
        return FileResponse(p, media_type="video/mp4", filename=f"SingMotionAI_{job_id}.mp4")

    @web.delete("/v1/jobs/{job_id}", dependencies=[Depends(auth)])
    def delete(job_id: str):
        """Delete a finished video, or cancel a video still being made: stops the pipeline container and the GPU
        job (cloud time already used is still billed). Uploads and outputs are removed either way."""
        import shutil as sh
        j = own_job(job_id)
        cancelled = j.get("status") in ("queued", "running")
        if cancelled:
            j.update(status="cancelled", stage="Cancelled", updated=time.time())
            api_jobs[job_id] = j          # the runner stops writing once it sees "cancelled"
            for key in ("gpu_call_id", "call_id"):
                if j.get(key):
                    try:
                        modal.FunctionCall.from_id(j[key]).cancel(terminate_containers=True)
                    except Exception:
                        pass
        sh.rmtree(Path(API_DATA, "api", job_id), ignore_errors=True)
        for p in Path(API_DATA, "outputs").glob(f"SingMotion_{job_id}*"):
            p.unlink(missing_ok=True)
        api_data.commit()
        if not cancelled:
            j.update(status="deleted")
            api_jobs[job_id] = j
        return {"ok": True, "cancelled": cancelled}

    return web
