"""Paid online avatar generators (no GPU of our own): one interface, one adapter per provider.

    generate(provider, selfie_png, vocals_wav, duration_s, style="calm", **opts)
        -> {"video": bytes, "seconds_upload", "seconds_queue", "seconds_generation", "seconds_download",
            "seconds_provider_total", "usd", "usd_basis", "raw_response", ...}

Rules (SingMotion_Calm_Paid_Service_Prompt.md):
- Keys come only from .env (FAL_KEY, WAVESPEED_API_KEY, HEDRA_API_KEY) and never appear in logs or reports.
- Each provider receives only the prepared selfie PNG and the gated isolated vocals of the clip, never the full
  song, through the provider's own file upload. Uploaded files and stored outputs are deleted afterwards where the
  API allows it.
- Submit + poll. A transient error is retried once at most, and only for uploads, polls and downloads. A submit
  is never retried, because the job may already be billing.

Endpoints and prices were checked against the live docs on 2026-12-03; the differences from the brief are listed in
reports/PAID_VS_SELF_HOSTED.md ("Step 0").
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

from . import config  # noqa: F401  (loads .env into the environment)

# ------------------------------------------------------------------ calm prompt templates
# Reusable: describes no particular person or room. The "no head movement, mouth only slightly open" parts come
# first because WaveSpeed and Hedra take a prompt only (no negative prompt, no guidance scales).
CALM_PROMPT = (
    "The head stays completely still and faces the camera: no nodding, no tilting, no turning. The mouth opens only "
    "slightly and is never wide open; the lips move gently and subtly with the words; relaxed lips and jaw. "
    "The person sings the song softly and calmly while looking straight into the camera. Shoulders and body stay "
    "still, no hand gestures and no hands in view. The face stays calm and relaxed with a soft, gentle expression "
    "and only natural blinking. Static camera, natural lighting, realistic.")
CALM_NEGATIVE = (
    "exaggerated mouth movements, mouth wide open, big open mouth, exaggerated lip movements, showing many teeth, "
    "exaggerated facial expressions, grimacing, raised eyebrows, head movement, head nodding, head shaking, head "
    "tilting, head turning, swaying, body movement, shoulder movement, hand gestures, hands, camera movement, "
    "blurred details, overexposed, worst quality, low quality, JPEG compression residue, deformed face, disfigured")
DEFAULT_SEED = 20261203   # same seed for every provider that takes one, so reruns are comparable


class ProviderUnavailable(RuntimeError):
    """The endpoint named in the brief does not exist or is no longer supported (checked against the live docs)."""


class ProviderError(RuntimeError):
    def __init__(self, msg: str, *, may_have_billed: bool, partial: dict | None = None):
        super().__init__(msg)
        self.may_have_billed = may_have_billed
        self.partial = partial or {}


@dataclass
class ProviderSpec:
    key: str
    label: str
    company: str
    endpoint: str
    usd_per_s: dict[str, float]            # resolution -> list price per output second
    default_resolution: str
    min_billed_s: float = 0.0
    round_up_seconds: bool = False
    status: str = "ok"                     # ok | deprecated | unavailable
    calm_controls: str = ""
    notes: str = ""
    key_env: str = ""
    adapter: Callable | None = field(default=None, repr=False)

    def billed_seconds(self, duration_s: float) -> float:
        s = math.ceil(duration_s - 1e-6) if self.round_up_seconds else duration_s
        return max(s, self.min_billed_s)

    def price(self, duration_s: float, resolution: str | None = None) -> float:
        r = resolution or self.default_resolution
        return round(self.usd_per_s[r] * self.billed_seconds(duration_s), 4)


# ------------------------------------------------------------------ HTTP helpers
def _key(env: str) -> str:
    v = os.environ.get(env, "").strip()
    if not v:
        raise PermissionError(f"{env} is not set. Put the key in .env (never in code); see .env.example.")
    return v


def _retry_once(fn, what: str):
    """Transient errors (network, 429, 5xx) get exactly one retry. Never used for a submit."""
    for attempt in (1, 2):
        try:
            r = fn()
            if isinstance(r, httpx.Response) and (r.status_code == 429 or r.status_code >= 500) and attempt == 1:
                time.sleep(3)
                continue
            return r
        except (httpx.TransportError, httpx.TimeoutException):
            if attempt == 2:
                raise
            time.sleep(3)
    raise RuntimeError(f"{what}: retry exhausted")


def _check(r: httpx.Response, what: str) -> dict:
    if r.status_code >= 400:
        raise RuntimeError(f"{what}: HTTP {r.status_code}: {r.text[:400]}")
    return r.json() if r.content else {}


def _download(url: str, timeout: float = 300) -> bytes:
    r = _retry_once(lambda: httpx.get(url, timeout=timeout, follow_redirects=True), "download")
    if r.status_code >= 400:
        raise RuntimeError(f"download: HTTP {r.status_code}")
    return r.content


def _poll(get_status: Callable[[], tuple[str, dict]], timeout_s: float, interval: float = 3.0,
          log: Callable = print) -> tuple[str, dict, float | None, float]:
    """Poll until done. Returns (final_state, raw, seconds_in_queue or None, seconds_total)."""
    t0, t_running, last = time.time(), None, None
    while True:
        state, raw = get_status()
        if state != last:
            log(f"  provider status: {state} after {time.time() - t0:.0f} s")
            last = state
        if state == "running" and t_running is None:
            t_running = time.time()
        if state in ("done", "failed"):
            q = (t_running - t0) if t_running else None
            return state, raw, q, time.time() - t0
        if time.time() - t0 > timeout_s:
            return "timeout", raw, (t_running - t0) if t_running else None, time.time() - t0
        time.sleep(interval)


# ------------------------------------------------------------------ fal.ai
FAL_QUEUE = "https://queue.fal.run"


def _fal_headers() -> dict:
    # X-Fal-Store-IO: 0 asks fal not to keep the request/response payloads (privacy rule)
    return {"Authorization": f"Key {_key('FAL_KEY')}", "Content-Type": "application/json", "X-Fal-Store-IO": "0"}


def _fal_upload(path: Path) -> str:
    """fal's own file upload (fal_client SDK; fal documents no raw REST upload). The SDK reads FAL_KEY from the
    environment, which config.py loads from .env."""
    import fal_client
    return _retry_once(lambda: fal_client.upload_file(str(path)), "fal upload")


def _fal_cleanup(file_urls: list[str], request_id: str | None) -> dict:
    out = {}
    h = {"Authorization": f"Key {_key('FAL_KEY')}"}
    for u in file_urls:
        try:
            r = httpx.post("https://rest.fal.ai/storage/files/delete", headers=h, json={"file_url": u}, timeout=30)
            out[u.rsplit("/", 1)[-1]] = r.status_code
        except Exception as e:  # cleanup must never hide the result
            out[u.rsplit("/", 1)[-1]] = f"error: {type(e).__name__}"
    if request_id:
        try:
            r = httpx.delete(f"https://api.fal.ai/v1/models/requests/{request_id}/payloads", headers=h, timeout=30)
            out["request_payloads"] = r.status_code
        except Exception as e:
            out["request_payloads"] = f"error: {type(e).__name__}"
    return out


def _fal_run(spec: ProviderSpec, args: dict, ctx: dict, timeout_s: float, log) -> dict:
    h = _fal_headers()
    t_submit = time.time()
    try:
        r = httpx.post(f"{FAL_QUEUE}/{spec.endpoint}", headers=h, json=args, timeout=60)
    except Exception as e:   # the request may have reached fal: do not resubmit
        raise ProviderError(f"fal submit failed: {type(e).__name__}: {e}", may_have_billed=True)
    if r.status_code >= 400:
        raise ProviderError(f"fal submit: HTTP {r.status_code}: {r.text[:400]}", may_have_billed=False)
    sub = r.json()
    rid, status_url, resp_url = sub["request_id"], sub["status_url"], sub["response_url"]
    ctx["id"] = rid
    log(f"  fal request {rid} submitted")

    def status():
        s = _check(_retry_once(lambda: httpx.get(status_url, headers=h, params={"logs": 0}, timeout=30), "fal status"),
                   "fal status")
        st = s.get("status")
        return ({"IN_QUEUE": "queued", "IN_PROGRESS": "running", "COMPLETED": "done"}.get(st, st or "?"), s)

    state, last, q, total = _poll(status, timeout_s, log=log)
    if state != "done":
        raise ProviderError(f"fal job {rid} ended as {state}", may_have_billed=True,
                            partial={"request_id": rid, "last_status": last})
    rr = _retry_once(lambda: httpx.get(resp_url, headers=h, timeout=60), "fal result")
    if rr.status_code >= 400:
        raise ProviderError(f"fal job {rid} failed: HTTP {rr.status_code}: {rr.text[:400]}", may_have_billed=True,
                            partial={"request_id": rid, "last_status": last})
    res = rr.json()
    t_dl = time.time()
    video = _download(res["video"]["url"])
    secs_dl = time.time() - t_dl
    gen = (last.get("metrics") or {}).get("inference_time")
    return {"video": video, "request_id": rid, "seconds_queue": q, "seconds_generation": gen,
            "seconds_provider_total": round(time.time() - t_submit - secs_dl, 1), "seconds_download": round(secs_dl, 1),
            "raw_response": {"submit": {k: v for k, v in sub.items() if k != "logs"}, "status": last,
                             "result": {k: v for k, v in res.items() if k != "video"},
                             "video_meta": {k: v for k, v in res["video"].items() if k != "url"}}}


def _fal_h3(spec, selfie_png, vocals_wav, duration_s, style, log, ctx, resolution=None, seed=DEFAULT_SEED, **_):
    t0 = time.time()
    urls = ctx["files"]
    urls += [_fal_upload(selfie_png), _fal_upload(vocals_wav)]
    up = time.time() - t0
    args = {"image_url": urls[0], "audio_url": urls[1], "resolution": resolution or spec.default_resolution,
            "enable_transcription": False,   # singing: no speech transcription (fal docs)
            "seed": seed}
    out = _fal_run(spec, args, ctx, 900, log)
    return {**out, "seconds_upload": round(up, 1), "request_args": _redact(args)}


def _fal_flashtalk(spec, selfie_png, vocals_wav, duration_s, style, log, ctx, seed=DEFAULT_SEED, **_):
    t0 = time.time()
    urls = ctx["files"]
    urls += [_fal_upload(selfie_png), _fal_upload(vocals_wav)]
    up = time.time() - t0
    args = {"image_url": urls[0], "audio_url": urls[1], "seed": seed}
    out = _fal_run(spec, args, ctx, 900, log)
    return {**out, "seconds_upload": round(up, 1), "request_args": _redact(args)}


def _fal_longcat(spec, *a, **k):
    raise ProviderUnavailable(
        "fal-ai/longcat-single-avatar/image-audio-to-video does not exist on fal (checked 2026-12-03: the model page "
        "returns 404 and fal's model search lists only fal-ai/longcat-video text/image-to-video, without audio). "
        "Its parameters were not invented. LongCat with calm controls runs on WaveSpeed (prompt only) or on our "
        "own GPU ('calm fast').")


# ------------------------------------------------------------------ WaveSpeed
WS = "https://api.wavespeed.ai/api/v3"


def _ws_headers(json_body=True) -> dict:
    h = {"Authorization": f"Bearer {_key('WAVESPEED_API_KEY')}"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def _ws_upload(path: Path) -> str:
    """WaveSpeed's own media upload (binary endpoint). Uploads expire after 7 days; there is no delete endpoint."""
    ctype = "image/png" if path.suffix.lower() == ".png" else "audio/wav"

    def go():
        with path.open("rb") as f:
            return httpx.post(f"{WS}/media/upload/binary", headers=_ws_headers(False),
                              files={"file": (path.name, f, ctype)}, timeout=120)
    d = _check(_retry_once(go, "wavespeed upload"), "wavespeed upload")
    data = d.get("data") or {}
    url = data.get("download_url") or data.get("url")
    if not url:
        raise RuntimeError(f"wavespeed upload: no download_url in response keys {list(data)}")
    return url


def _wavespeed(spec, selfie_png, vocals_wav, duration_s, style, log, ctx, resolution=None, seed=DEFAULT_SEED,
               prompt=None, **_):
    t0 = time.time()
    img, aud = _ws_upload(selfie_png), _ws_upload(vocals_wav)
    up = time.time() - t0
    args = {"image": img, "audio": aud, "prompt": prompt or CALM_PROMPT,
            "resolution": resolution or spec.default_resolution, "seed": seed}
    t_submit = time.time()
    try:
        r = httpx.post(f"{WS}/{spec.endpoint}", headers=_ws_headers(), json=args, timeout=60)
    except Exception as e:
        raise ProviderError(f"wavespeed submit failed: {type(e).__name__}: {e}", may_have_billed=True)
    if r.status_code >= 400:
        raise ProviderError(f"wavespeed submit: HTTP {r.status_code}: {r.text[:400]}", may_have_billed=False)
    sub = r.json().get("data") or {}
    pid = ctx["id"] = sub["id"]
    log(f"  wavespeed prediction {pid} submitted")

    def status():
        d = _check(_retry_once(lambda: httpx.get(f"{WS}/predictions/{pid}/result", headers=_ws_headers(False),
                                                 timeout=30), "wavespeed poll"), "wavespeed poll").get("data") or {}
        st = d.get("status", "?")
        return ({"created": "queued", "processing": "running", "completed": "done", "failed": "failed"}.get(st, st), d)

    state, last, q, _tot = _poll(status, 900, log=log)
    if state != "done":
        raise ProviderError(f"wavespeed prediction {pid} ended as {state}: {str(last.get('error'))[:300]}",
                            may_have_billed=state != "failed", partial={"prediction_id": pid, "last": _redact(last)})
    t_dl = time.time()
    video = _download(last["outputs"][0])
    secs_dl = time.time() - t_dl
    tm = last.get("timings") or {}
    gen = tm.get("inference") / 1000 if isinstance(tm.get("inference"), (int, float)) else None
    return {"video": video, "prediction_id": pid, "seconds_upload": round(up, 1), "seconds_queue": q,
            "seconds_generation": gen, "seconds_provider_total": round(time.time() - t_submit - secs_dl, 1),
            "seconds_download": round(secs_dl, 1), "request_args": _redact(args),
            "raw_response": {"submit": _redact(sub), "result": _redact(last)}}


def _ws_cleanup(pid: str | None) -> dict:
    if not pid:
        return {}
    try:
        r = httpx.post(f"{WS}/predictions/delete", headers=_ws_headers(), json={"ids": [pid]}, timeout=30)
        return {"prediction": r.status_code, "uploads": "no delete endpoint; WaveSpeed expires uploads after 7 days"}
    except Exception as e:
        return {"prediction": f"error: {type(e).__name__}"}


# ------------------------------------------------------------------ Hedra (API v3)
HEDRA = "https://api.hedra.com/v3"


def _hedra_headers(json_body=True) -> dict:
    # Hedra v3 keys look like "<key_id>:<secret>" and go in an "Authorization: Key ..." header
    h = {"Authorization": f"Key {_key('HEDRA_API_KEY')}"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def _hedra_upload(path: Path) -> str:
    ctype = "image/png" if path.suffix.lower() == ".png" else "audio/wav"

    def go():
        with path.open("rb") as f:
            return httpx.post(f"{HEDRA}/files", headers=_hedra_headers(False), files={"file": (path.name, f, ctype)},
                              timeout=120)
    d = _check(_retry_once(go, "hedra upload"), "hedra upload")
    url = d.get("url") or (d.get("data") or {}).get("url")
    if not url:
        raise RuntimeError(f"hedra upload: no url in response keys {list(d)}")
    return url


def _hedra_input(spec, img_url, aud_url, duration_s, resolution, prompt) -> dict:
    return {"input": {"prompt": prompt or CALM_PROMPT, "aspect_ratio": "9:16",
                      "resolution": resolution or spec.default_resolution,
                      "start_image": {"source": "url", "url": img_url}, "audio": {"source": "url", "url": aud_url},
                      "duration_ms": int(round(duration_s * 1000))}}


def hedra_estimate(duration_s: float, resolution: str | None = None) -> dict:
    """Hedra's free cost estimate (POST .../estimate). Hedra publishes no API price list."""
    spec = PROVIDERS["hedra_character3"]
    body = _hedra_input(spec, "https://example.invalid/i.png", "https://example.invalid/a.wav", duration_s,
                        resolution, None)
    r = httpx.post(f"{HEDRA}/models/{spec.endpoint}/estimate", headers=_hedra_headers(), json=body, timeout=30)
    return _check(r, "hedra estimate")


def _hedra(spec, selfie_png, vocals_wav, duration_s, style, log, ctx, resolution=None, prompt=None, max_usd=1.0, **_):
    t0 = time.time()
    img, aud = _hedra_upload(selfie_png), _hedra_upload(vocals_wav)
    up = time.time() - t0
    body = _hedra_input(spec, img, aud, duration_s, resolution, prompt)
    # Hedra publishes no API price: ask its free estimate (needs the uploaded files) and stop before submitting
    # if it is above max_usd
    est = _check(httpx.post(f"{HEDRA}/models/{spec.endpoint}/estimate", headers=_hedra_headers(), json=body,
                            timeout=30), "hedra estimate")
    log(f"  hedra estimate: {est.get('cost')} {est.get('currency')}")
    if str(est.get("currency", "")).upper() != "USD" or not isinstance(est.get("cost"), (int, float)) \
            or est["cost"] > max_usd:
        raise ProviderError(f"hedra estimate {est} is not a USD amount <= {max_usd}; not submitted", may_have_billed=False)
    t_submit = time.time()
    try:
        r = httpx.post(f"{HEDRA}/models/{spec.endpoint}", headers=_hedra_headers(), json=body, timeout=60)
    except Exception as e:
        raise ProviderError(f"hedra submit failed: {type(e).__name__}: {e}", may_have_billed=True)
    if r.status_code >= 400:
        raise ProviderError(f"hedra submit: HTTP {r.status_code}: {r.text[:400]}", may_have_billed=False)
    sub = r.json()
    jid = sub.get("job_id") or sub.get("id")
    log(f"  hedra job {jid} submitted")

    def status():
        d = _check(_retry_once(lambda: httpx.get(f"{HEDRA}/jobs/{jid}/status", headers=_hedra_headers(False),
                                                 timeout=30), "hedra poll"), "hedra poll")
        st = str(d.get("status", "?")).lower()
        if st in ("complete", "completed", "succeeded", "success"):
            st = "done"
        elif st in ("failed", "error", "cancelled", "canceled"):
            st = "failed"
        elif st in ("queued", "pending", "created"):
            st = "queued"
        elif st in ("processing", "running", "in_progress", "generating"):
            st = "running"
        return st, d

    state, last, q, _tot = _poll(status, 900, log=log)
    if state != "done":
        raise ProviderError(f"hedra job {jid} ended as {state}: {str(last)[:300]}", may_have_billed=state != "failed",
                            partial={"job_id": jid, "last": _redact(last)})
    job = _check(_retry_once(lambda: httpx.get(f"{HEDRA}/jobs/{jid}", headers=_hedra_headers(False), timeout=30),
                             "hedra job"), "hedra job")
    outs = job.get("outputs") or []
    url = outs[0].get("url") if outs and isinstance(outs[0], dict) else (outs[0] if outs else job.get("url"))
    t_dl = time.time()
    video = _download(url)
    secs_dl = time.time() - t_dl
    return {"video": video, "job_id": jid, "seconds_upload": round(up, 1), "seconds_queue": q,
            "seconds_generation": None, "seconds_provider_total": round(time.time() - t_submit - secs_dl, 1),
            "seconds_download": round(secs_dl, 1), "request_args": _redact(body),
            "billed": {"cost": job.get("cost"), "currency": job.get("currency")},
            "raw_response": {"submit": _redact(sub), "status": _redact(last), "job": _redact(job)}}


# ------------------------------------------------------------------ registry
PROVIDERS: dict[str, ProviderSpec] = {
    "wavespeed_longcat16": ProviderSpec(
        "wavespeed_longcat16", "WaveSpeed · LongCat-Avatar 1.6", "WaveSpeedAI", "wavespeed-ai/longcat-avatar-1.6",
        {"480p": 0.04, "720p": 0.08}, "480p", min_billed_s=3, round_up_seconds=True,
        calm_controls="prompt only (+ seed)", key_env="WAVESPEED_API_KEY", adapter=_wavespeed,
        notes="Billed per started second, minimum 3 s, maximum 64 s. Same price as 1.5."),
    "wavespeed_longcat15": ProviderSpec(
        "wavespeed_longcat15", "WaveSpeed · LongCat-Avatar 1.5", "WaveSpeedAI", "wavespeed-ai/longcat-avatar-1.5",
        {"480p": 0.04, "720p": 0.08}, "480p", min_billed_s=3, round_up_seconds=True,
        calm_controls="prompt only (+ seed)", key_env="WAVESPEED_API_KEY", adapter=_wavespeed,
        notes="The endpoint named in the brief. 1.6 is also live; 1.5 is kept for reference."),
    "hedra_character3": ProviderSpec(
        "hedra_character3", "Hedra · Character-3", "Hedra", "hedra-character-3",
        # Hedra publishes no API price list; these are the brief's figures, replaced by Hedra's own estimate and the
        # job's reported cost when a key is present.
        {"540p": 0.025, "720p": 0.05, "1080p": 0.10}, "720p",
        calm_controls="text prompt", key_env="HEDRA_API_KEY", adapter=_hedra,
        notes="9:16 portrait. API price not public (estimate endpoint used). Singing not confirmed in the API docs."),
    "fal_h3": ProviderSpec(
        "fal_h3", "fal · MiniMax H3 Max lip-sync", "fal.ai (model by MiniMax)", "minimax/h3-max/lip-sync/image-to-video",
        {"480P": 0.05, "768P": 0.08, "1080P": 0.16, "2K": 0.32}, "480P",
        calm_controls="none (expression follows the photo)", key_env="FAL_KEY", adapter=_fal_h3,
        notes="Audio 5 s-15 min; enable_transcription=false for singing; image aspect 0.4-2.5; 1.2x price over 15 s."),
    "fal_flashtalk": ProviderSpec(
        "fal_flashtalk", "fal · FlashTalk", "fal.ai", "fal-ai/flashtalk", {"448p": 0.02}, "448p", status="deprecated",
        calm_controls="none", key_env="FAL_KEY", adapter=_fal_flashtalk,
        notes="fal marks it 'no longer supported'. Output 768x448 landscape: a portrait selfie gets cropped."),
    "fal_longcat": ProviderSpec(
        "fal_longcat", "fal · LongCat single avatar", "fal.ai", "fal-ai/longcat-single-avatar/image-audio-to-video",
        {"480p": 0.15, "720p": 0.30}, "480p", status="unavailable", key_env="FAL_KEY", adapter=_fal_longcat,
        notes="Not on fal (404 on 2026-12-03)."),
}
PROVIDER_CHOICES = {k: f"{v.label} — ${v.price(10):.2f} per 10 s ({v.default_resolution})"
                    + ("" if v.status == "ok" else f" [{v.status}]") for k, v in PROVIDERS.items()}


def is_provider(model: str) -> bool:
    return model in PROVIDERS


def _redact(d):
    """Strip signed URLs and anything key-like before a response is logged."""
    if isinstance(d, dict):
        return {k: ("<url>" if isinstance(v, str) and v.startswith("http") else _redact(v)) for k, v in d.items()
                if "key" not in k.lower() and "token" not in k.lower()}
    if isinstance(d, list):
        return [_redact(x) for x in d]
    if isinstance(d, str) and d.startswith("http"):
        return "<url>"
    return d


def generate(provider: str, selfie_png: Path, vocals_wav: Path, duration_s: float, style: str = "calm",
             log: Callable = print, **opts) -> dict:
    """One paid generation. opts: resolution, seed, prompt (WaveSpeed / Hedra)."""
    spec = PROVIDERS[provider]
    if spec.status == "unavailable":
        spec.adapter(spec)
    if style != "calm" and "prompt" not in opts:
        from .cloud import STYLE_PROMPTS
        opts["prompt"] = STYLE_PROMPTS.get(style)
    t0 = time.time()
    ctx: dict = {"files": [], "id": None}   # what was uploaded / submitted, for cleanup even after a failure
    try:
        res = spec.adapter(spec, Path(selfie_png), Path(vocals_wav), duration_s, style, log, ctx, **opts)
    finally:
        if provider.startswith("fal_"):
            cleanup = _fal_cleanup(ctx["files"], ctx["id"])
        elif provider.startswith("wavespeed_"):
            cleanup = _ws_cleanup(ctx["id"])
        else:
            cleanup = {"note": "Hedra v3 documents no delete endpoint for files or generations"}
        log(f"  cleanup: {cleanup}")
    res["cleanup"] = cleanup
    res_name = opts.get("resolution") or spec.default_resolution
    list_usd = spec.price(duration_s, res_name)
    billed = (res.get("billed") or {}).get("cost")
    res.update({"provider": provider, "endpoint": spec.endpoint, "resolution": res_name,
                "usd": list_usd, "usd_basis": f"list price {spec.usd_per_s[res_name]}/s x {spec.billed_seconds(duration_s)} s",
                "seconds_wall_local": round(time.time() - t0, 1), "model": spec.label})
    cur = str((res.get("billed") or {}).get("currency") or "").lower()
    if isinstance(billed, (int, float)) and cur in ("usd", "$"):
        res["usd_billed_reported"] = billed   # only a USD amount replaces the list price in the budget
    return res


def estimate(provider: str, duration_s: float, resolution: str | None = None) -> dict:
    spec = PROVIDERS[provider]
    return {"usd": spec.price(duration_s, resolution), "seconds": None, "gpu": "provider",
            "basis": f"{spec.company} list price, {spec.billed_seconds(duration_s):g} s billed"
                     + (f" (minimum {spec.min_billed_s:g} s)" if spec.min_billed_s else "")}


if __name__ == "__main__":
    print(json.dumps({k: {"label": v.label, "status": v.status, "usd_10s": v.price(10), "key_env": v.key_env,
                          "key_present": bool(os.environ.get(v.key_env))} for k, v in PROVIDERS.items()}, indent=2))
