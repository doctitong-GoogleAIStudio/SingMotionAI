"""The SingMotion AI phone API (FastAPI). Deployed on Modal by singmotion/modal_app.py ("singmotion-api"); built from
injected services so the whole flow can be tested on the PC with plain dicts (scripts/test_phone_api.py).

Who can call it:
- customers: Google sign-in (POST /v1/auth/google with a Google ID token) gives a session token. Videos come from
  their plan's monthly allowance or extra videos bought in Google Play; terms (18+) must be accepted first.
- the developer: the app key in .env (SINGMOTION_API_TOKEN) is the "owner" account: no allowance, only the
  monthly Modal budget applies, and /v1/status shows that budget.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import accounts as AC

MAX_PHOTO_MB, MAX_SONG_MB = 25, 200
DURATIONS = (6, 10)
SESSION_DAYS = 60
JOB_STALE_S = 50 * 60          # the runner's timeout: an older queued/running job is dead
JOB_KEEP_DAYS = 7              # finished jobs (and videos never downloaded) are removed after this


@dataclass
class Services:
    jobs: Any                  # dict-like stores (Modal Dicts in the cloud, dicts in tests)
    users: Any
    sessions: Any
    purchases: Any
    reports: Any
    cfg: Callable[[str, str], str]               # live settings (config Dict, then environment)
    data_dir: Path
    spawn_job: Callable[[str], str]              # starts the runner, returns its call id
    cancel_call: Callable[[str], None]
    spent_usd: Callable[[], float]               # this month's spend (Modal bill + providers + unfinished jobs)
    estimate: Callable[[int], dict]              # {"usd", "seconds"} for a video of n seconds
    model_label: str
    verify_google: Callable[[str, str], dict]    # (id token, web client id) -> claims
    play: Callable[[], Any]                      # -> accounts.PlayClient or None when billing is not set up
    commit: Callable[[], None] = lambda: None    # volume commit / reload (no-ops on the PC)
    reload: Callable[[], None] = lambda: None
    owner_key: str = ""


class GoogleSignIn(BaseModel):
    id_token: str


class TermsAccept(BaseModel):
    version: str
    age_confirmed: bool


class PurchaseIn(BaseModel):
    product_id: str
    purchase_token: str


class ReportIn(BaseModel):
    reason: str
    details: str = ""
    job_id: str = ""


def _active(j: dict) -> bool:
    return j.get("status") in ("queued", "running") and time.time() - j.get("created", 0) < JOB_STALE_S


def finish_job(svc: Services, job_id: str, result: dict) -> None:
    """Called by the runner when a job ends: stores the result; a failed video gives the customer's video back."""
    j = svc.jobs.get(job_id) or {}
    if j.get("status") == "cancelled":
        return
    j.update(result, updated=time.time())
    if result.get("status") == "failed" and j.get("reserved") and j.get("uid") != AC.OWNER_UID:
        u = svc.users.get(j["uid"])
        if u:
            AC.refund_video(u, j["reserved"])
            svc.users[j["uid"]] = u
            j["refunded"] = True
    svc.jobs[job_id] = j


def build_app(svc: Services) -> FastAPI:
    web = FastAPI(title="SingMotion AI API", version="2")

    # ------------------------------------------------------------------ auth
    def ctx(authorization: str = Header(default="")) -> dict:
        tok = authorization.removeprefix("Bearer ").strip()
        if not tok:
            raise HTTPException(401, "Please sign in")
        if svc.owner_key and hmac.compare_digest(tok.encode(), svc.owner_key.encode()):
            return {"uid": AC.OWNER_UID, "owner": True}
        s = svc.sessions.get(AC.token_key(tok))
        if not s or s.get("exp", 0) < time.time():
            raise HTTPException(401, "Your sign-in has expired. Please sign in again.")
        if s["uid"] not in svc.users:
            raise HTTPException(401, "This account was deleted")
        return {"uid": s["uid"], "owner": False}

    def user_of(c: dict) -> dict:
        return svc.users.get(c["uid"]) or AC.new_user(c["uid"])

    def save(u: dict) -> None:
        if u["uid"] != AC.OWNER_UID:
            svc.users[u["uid"]] = u

    def refresh_sub(u: dict) -> None:
        """When the paid period has ended, ask Google Play whether the subscription renewed."""
        s = u.get("sub")
        if not s or float(s.get("expiry") or 0) > time.time():
            return
        play = svc.play()
        if not play:
            return
        try:
            p = AC.parse_subscription(play.subscription(s["token"]))
            s.update(product_id=p["product_id"] or s["product_id"], expiry=p["expiry"], state=p["state"],
                     checked=time.time())
            u["sub"] = s
            save(u)
        except Exception:
            pass   # keep the old state; the customer can try again

    def own_job(job_id: str, c: dict) -> dict:
        if not job_id.isalnum() or job_id not in svc.jobs:
            raise HTTPException(404, "No such video")
        j = svc.jobs[job_id]
        if j.get("uid", AC.OWNER_UID) != c["uid"]:
            raise HTTPException(404, "No such video")
        return j

    def budget_state(duration: int = 10) -> dict:
        cap = float(svc.cfg("SINGMOTION_TOTAL_BUDGET_USD", "0") or 0)
        e = svc.estimate(duration)
        spent = round(svc.spent_usd(), 2)
        left = round(cap - spent, 2)
        return {"budget_usd": cap, "spent_usd": spent, "left_usd": left, "video_usd": e["usd"],
                "video_seconds": e["seconds"], "fits": spent + e["usd"] * 1.3 <= cap,
                "videos_left": max(0, int(left // (e["usd"] * 1.3))) if e["usd"] else 0}

    def max_concurrent() -> int:
        return int(svc.cfg("SINGMOTION_MAX_CONCURRENT_JOBS", "3") or 3)

    # ------------------------------------------------------------------ public
    @web.get("/v1/config")
    def config():
        cid = svc.cfg("SINGMOTION_GOOGLE_WEB_CLIENT_ID", "")
        return {"google_web_client_id": cid, "sign_in_enabled": bool(cid), "billing_enabled": svc.play() is not None,
                "terms_version": AC.TERMS_VERSION, "min_age": 18,
                "plans": [{"id": k, **v} for k, v in AC.PLANS.items()],
                "extra_product": {"id": AC.EXTRA_PRODUCT, "videos": 1, "list_price": AC.EXTRA_LIST_PRICE},
                "privacy_url": svc.cfg("SINGMOTION_PRIVACY_URL", ""), "terms_url": svc.cfg("SINGMOTION_TERMS_URL", ""),
                "contact_email": svc.cfg("SINGMOTION_CONTACT_EMAIL", ""), "durations": list(DURATIONS)}

    @web.post("/v1/auth/google")
    def sign_in(body: GoogleSignIn):
        cid = svc.cfg("SINGMOTION_GOOGLE_WEB_CLIENT_ID", "")
        if not cid:
            raise HTTPException(503, "Google sign-in is not set up yet")
        try:
            claims = svc.verify_google(body.id_token, cid)
        except Exception:
            raise HTTPException(401, "Google sign-in could not be verified. Please try again.")
        uid = "g:" + claims["sub"]
        u = svc.users.get(uid) or AC.new_user(uid)
        u.update(email=claims.get("email", ""), name=claims.get("name", ""), last_sign_in=time.time())
        svc.users[uid] = u
        tok = secrets.token_urlsafe(32)
        svc.sessions[AC.token_key(tok)] = {"uid": uid, "exp": time.time() + SESSION_DAYS * 86400}
        return {"session": tok, "account_ref": AC.account_ref(uid), "email": u["email"], "name": u["name"],
                "terms_ok": AC.terms_ok(u)}

    # ------------------------------------------------------------------ account
    @web.post("/v1/auth/logout")
    def logout(authorization: str = Header(default="")):
        svc.sessions.pop(AC.token_key(authorization.removeprefix("Bearer ").strip()), None)
        return {"ok": True}

    @web.get("/v1/me")
    def me(c: dict = Depends(ctx)):
        if c["owner"]:
            return {"owner": True, "terms_ok": True, "account_ref": AC.account_ref(AC.OWNER_UID)}
        u = user_of(c)
        refresh_sub(u)
        v = AC.videos_left(u)
        save(u)
        return {"owner": False, "email": u.get("email"), "name": u.get("name"), "terms_ok": AC.terms_ok(u),
                "account_ref": AC.account_ref(c["uid"]), "videos": v}

    @web.post("/v1/me/terms")
    def accept_terms(body: TermsAccept, c: dict = Depends(ctx)):
        if body.version != AC.TERMS_VERSION:
            raise HTTPException(409, "The terms have changed. Please read them again.")
        if not body.age_confirmed:
            raise HTTPException(403, "SingMotion AI is only for people 18 or older.")
        u = user_of(c)
        u.update(terms_version=AC.TERMS_VERSION, terms_at=time.time(), age_confirmed=True)
        save(u)
        return {"ok": True}

    @web.delete("/v1/me")
    def delete_account(c: dict = Depends(ctx)):
        """Deletes the account, its sessions, videos and reports' contact link. Google Play keeps its own records
        of purchases; active subscriptions must be cancelled in Google Play."""
        if c["owner"]:
            raise HTTPException(400, "The developer account cannot be deleted")
        uid = c["uid"]
        if any(j.get("uid") == uid and _active(j) for _, j in list(svc.jobs.items())):
            raise HTTPException(409, "A video is being made. Cancel it first.")
        svc.reload()
        for jid, j in list(svc.jobs.items()):
            if j.get("uid") == uid:
                for p in (svc.data_dir / "outputs").glob(f"SingMotion_{jid}*"):
                    p.unlink(missing_ok=True)
                shutil.rmtree(svc.data_dir / "api" / jid, ignore_errors=True)
                svc.jobs.pop(jid, None)
        svc.commit()
        for k, s in list(svc.sessions.items()):
            if s.get("uid") == uid:
                svc.sessions.pop(k, None)
        for k, p in list(svc.purchases.items()):
            if p.get("uid") == uid:
                p["uid"] = "deleted"
                svc.purchases[k] = p
        svc.users.pop(uid, None)
        return {"ok": True}

    # ------------------------------------------------------------------ Google Play
    @web.post("/v1/billing/verify")
    def verify_purchase(body: PurchaseIn, c: dict = Depends(ctx)):
        """Checks a purchase with Google Play and adds it to the account (idempotent: the same token twice adds
        it once). Subscriptions are acknowledged and extra videos consumed here, on the server."""
        if c["owner"]:
            raise HTTPException(400, "Purchases need a signed-in customer account")
        play = svc.play()
        if not play:
            raise HTTPException(503, "Purchases are not set up yet")
        key = AC.token_key(body.purchase_token)
        seen = svc.purchases.get(key)
        if seen and seen.get("uid") not in (c["uid"], None):
            raise HTTPException(409, "This purchase belongs to another account")
        u = user_of(c)
        ref = AC.account_ref(c["uid"])
        try:
            if body.product_id in AC.PLANS:
                p = AC.parse_subscription(play.subscription(body.purchase_token))
                if p["account_ref"] and p["account_ref"] != ref:
                    raise HTTPException(409, "This purchase belongs to another account")
                if p["product_id"] not in AC.PLANS:
                    raise HTTPException(400, "Unknown plan")
                u["sub"] = {"product_id": p["product_id"], "token": body.purchase_token, "expiry": p["expiry"],
                            "state": p["state"], "checked": time.time(), "test": p["test"]}
                if not p["acknowledged"]:
                    play.ack_subscription(p["product_id"], body.purchase_token)
                svc.purchases[key] = {"uid": c["uid"], "product_id": p["product_id"], "kind": "subs",
                                      "time": time.time()}
            elif body.product_id == AC.EXTRA_PRODUCT:
                p = AC.parse_product(play.product(body.product_id, body.purchase_token))
                if p["account_ref"] and p["account_ref"] != ref:
                    raise HTTPException(409, "This purchase belongs to another account")
                if not p["purchased"]:
                    raise HTTPException(402, "The payment is not complete yet")
                if not (seen and seen.get("credited")):
                    u["extra_videos"] = int(u.get("extra_videos") or 0) + 1
                    svc.purchases[key] = {"uid": c["uid"], "product_id": body.product_id, "kind": "inapp",
                                          "credited": True, "time": time.time()}
                if not p["consumed"]:
                    play.consume_product(body.product_id, body.purchase_token)   # can be bought again
            else:
                raise HTTPException(400, "Unknown product")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(502, f"Google Play could not confirm the purchase ({type(e).__name__}). "
                                     "It is not lost: open the app again to retry.")
        save(u)
        return {"ok": True, "videos": AC.videos_left(u)}

    # ------------------------------------------------------------------ reports
    @web.post("/v1/report")
    def report(body: ReportIn, c: dict = Depends(ctx)):
        """In-app reporting (Google Play's AI-generated content policy): offensive output, misuse of someone's
        face, copyright. The developer reads them with `python -m singmotion.cloud reports`."""
        if not body.reason.strip():
            raise HTTPException(400, "Choose a reason")
        u = user_of(c)
        rid = f"{int(time.time())}_{secrets.token_hex(4)}"
        svc.reports[rid] = {"id": rid, "uid": c["uid"], "email": u.get("email", ""), "reason": body.reason[:80],
                            "details": body.details[:2000], "job_id": body.job_id[:32], "created": time.time(),
                            "status": "new"}
        return {"ok": True, "id": rid}

    # ------------------------------------------------------------------ videos
    @web.get("/v1/status")
    def status(c: dict = Depends(ctx)):
        try:
            b = budget_state()
        except Exception as ex:   # bill unavailable -> no new jobs (never guess the spend)
            return {"ok": False, "error": f"spend check unavailable: {type(ex).__name__}"}
        active = [j for _, j in list(svc.jobs.items()) if _active(j)]
        mine = [j for j in active if j.get("uid", AC.OWNER_UID) == c["uid"]]
        out = {"ok": True, "owner": c["owner"], "model": svc.model_label, "video_seconds": b["video_seconds"],
               "durations": list(DURATIONS), "busy": bool(mine), "service_available": b["fits"]
               and len(active) < max_concurrent()}
        if c["owner"]:
            out.update({k: b[k] for k in ("video_usd", "budget_usd", "spent_usd", "left_usd", "videos_left")})
        else:
            u = user_of(c)
            refresh_sub(u)
            out["videos"] = AC.videos_left(u)
            save(u)
        return out

    @web.post("/v1/jobs")
    async def create(photo: UploadFile = File(...), song: UploadFile = File(...), start_s: float = Form(0.0),
                     duration_s: int = Form(10), consent_photo: bool = Form(False), consent_song: bool = Form(False),
                     c: dict = Depends(ctx)):
        if duration_s not in DURATIONS:
            raise HTTPException(400, f"Length must be one of {DURATIONS} seconds")
        if start_s < 0:
            raise HTTPException(400, "Start time must be 0 or later")
        if not (consent_photo and consent_song):
            raise HTTPException(400, "Please confirm that you may use this photo and this song")
        u = user_of(c)
        if not AC.terms_ok(u):
            raise HTTPException(403, "Please accept the terms first")
        jobs_now = list(svc.jobs.items())
        if any(j.get("uid", AC.OWNER_UID) == c["uid"] and _active(j) for _, j in jobs_now):
            raise HTTPException(409, "Your previous video is still being made")
        if sum(1 for _, j in jobs_now if _active(j)) >= max_concurrent():
            raise HTTPException(429, "All cloud machines are busy right now. Try again in a few minutes.")
        try:
            b = budget_state(duration_s)
        except Exception as ex:
            raise HTTPException(503, f"Spend check unavailable ({type(ex).__name__}). Try again later.")
        if b["video_usd"] > float(svc.cfg("SINGMOTION_MAX_JOB_COST_USD", "5")):
            raise HTTPException(503 if not c["owner"] else 402, "This video would cost more than the per-video limit")
        if not b["fits"]:
            if c["owner"]:
                raise HTTPException(402, f"This month's budget is used up: ${b['spent_usd']} of ${b['budget_usd']} "
                                         "spent. It renews on the 1st. To make more videos now, raise the Modal usage "
                                         "limit and SINGMOTION_TOTAL_BUDGET_USD in the PC's .env, then start the PC "
                                         "app once.")
            raise HTTPException(503, "SingMotion AI is not taking new videos right now. Please try again later.")
        reserved = None
        if not c["owner"]:
            refresh_sub(u)
            try:
                reserved = AC.reserve_video(u)
            except AC.NoVideosLeft:
                raise HTTPException(402, "You have no videos left. Choose a plan or buy an extra video.")
            save(u)
        _purge_old_jobs(svc)
        job_id = secrets.token_hex(8)
        d = svc.data_dir / "api" / job_id
        d.mkdir(parents=True)
        names = {}
        try:
            for kind, f, limit in (("photo", photo, MAX_PHOTO_MB), ("song", song, MAX_SONG_MB)):
                ext = Path(f.filename or "").suffix.lower()[:6] or (".jpg" if kind == "photo" else ".mp4")
                if not ext[1:].isalnum():
                    ext = ".jpg" if kind == "photo" else ".mp4"
                data = await f.read(limit * 1024 * 1024 + 1)
                if len(data) > limit * 1024 * 1024 or not data:
                    raise HTTPException(413 if data else 400,
                                        f"The {kind} is {'larger than ' + str(limit) + ' MB' if data else 'empty'}")
                (d / f"{kind}{ext}").write_bytes(data)
                names[f"{kind}_name"] = f"{kind}{ext}"
        except HTTPException:
            shutil.rmtree(d, ignore_errors=True)
            if reserved:
                AC.refund_video(u, reserved)
                save(u)
            raise
        svc.commit()
        svc.jobs[job_id] = {"id": job_id, "uid": c["uid"], "status": "queued", "created": time.time(),
                            "start_s": start_s, "duration_s": duration_s, "estimate_usd": b["video_usd"],
                            "estimate_seconds": b["video_seconds"], "stage": "Waiting for a cloud machine...",
                            "reserved": reserved, "consent": {"photo": True, "song": True, "at": time.time(),
                                                              "terms_version": u.get("terms_version")}, **names}
        try:
            call_id = svc.spawn_job(job_id)
        except Exception:
            finish_job(svc, job_id, {"status": "failed", "error": "Could not start the cloud job"})
            raise HTTPException(503, "Could not start the video. Your video was not used; try again.")
        j = svc.jobs.get(job_id) or {}
        j["call_id"] = call_id
        svc.jobs[job_id] = j
        return {"id": job_id, "estimate_seconds": b["video_seconds"],
                **({"estimate_usd": b["video_usd"]} if c["owner"] else {})}

    @web.get("/v1/jobs/{job_id}")
    def get(job_id: str, c: dict = Depends(ctx)):
        j = dict(own_job(job_id, c))
        for k in ("photo_name", "song_name", "call_id", "gpu_call_id", "reserved", "uid", "consent"):
            j.pop(k, None)
        if not c["owner"]:
            j.pop("usd", None), j.pop("estimate_usd", None)
        j["elapsed_s"] = round(time.time() - j["created"], 1)
        return j

    @web.get("/v1/jobs/{job_id}/video")
    def video(job_id: str, c: dict = Depends(ctx)):
        j = own_job(job_id, c)
        if j.get("status") != "done":
            raise HTTPException(409, "The video is not ready")
        svc.reload()
        p = svc.data_dir / "outputs" / j["output"]
        if not p.exists():
            raise HTTPException(410, "The video was already deleted")
        return FileResponse(p, media_type="video/mp4", filename=f"SingMotionAI_{job_id}.mp4")

    @web.delete("/v1/jobs/{job_id}")
    def delete(job_id: str, c: dict = Depends(ctx)):
        """Delete a finished video, or cancel one still being made: stops the pipeline container and the GPU job.
        A customer gets the video back if the GPU had not started yet."""
        j = own_job(job_id, c)
        cancelled = _active(j)
        if cancelled:
            j.update(status="cancelled", stage="Cancelled", updated=time.time())
            if j.get("reserved") and not j.get("gpu_call_id") and c["uid"] != AC.OWNER_UID:
                u = user_of(c)
                AC.refund_video(u, j["reserved"])
                save(u)
                j["refunded"] = True
            svc.jobs[job_id] = j          # the runner stops writing once it sees "cancelled"
            for key in ("gpu_call_id", "call_id"):
                if j.get(key):
                    try:
                        svc.cancel_call(j[key])
                    except Exception:
                        pass
        shutil.rmtree(svc.data_dir / "api" / job_id, ignore_errors=True)
        for p in (svc.data_dir / "outputs").glob(f"SingMotion_{job_id}*"):
            p.unlink(missing_ok=True)
        svc.commit()
        if not cancelled:
            j.update(status="deleted")
            svc.jobs[job_id] = j
        return {"ok": True, "cancelled": cancelled, "refunded": bool(j.get("refunded"))}

    return web


def _purge_old_jobs(svc: Services) -> None:
    """Removes jobs (and videos never downloaded) older than JOB_KEEP_DAYS."""
    cutoff = time.time() - JOB_KEEP_DAYS * 86400
    gone = False
    for jid, j in list(svc.jobs.items()):
        if j.get("created", 0) < cutoff and not _active(j):
            for p in (svc.data_dir / "outputs").glob(f"SingMotion_{jid}*"):
                p.unlink(missing_ok=True)
                gone = True
            svc.jobs.pop(jid, None)
    if gone:
        svc.commit()
