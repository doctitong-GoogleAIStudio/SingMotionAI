"""Free test of the phone API (singmotion/phone_api.py) on the PC: plain dicts instead of Modal Dicts, fake Google
sign-in, fake Google Play, fake GPU runner. Nothing is uploaded and nothing costs money.

    .venv\\Scripts\\python scripts\\test_phone_api.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from singmotion import accounts as AC  # noqa: E402
from singmotion import phone_api as PA  # noqa: E402

OWNER_KEY = "owner-test-key"
CFG = {"SINGMOTION_TOTAL_BUDGET_USD": "50", "SINGMOTION_MAX_JOB_COST_USD": "5", "SINGMOTION_MAX_CONCURRENT_JOBS": "3",
       "SINGMOTION_GOOGLE_WEB_CLIENT_ID": "web-client.apps.googleusercontent.com"}
SPENT = {"usd": 40.0}
SPAWNED, CANCELLED = [], []
FAIL = []


class FakePlay:
    def __init__(self):
        self.subs, self.products, self.acked, self.consumed = {}, {}, [], []

    def subscription(self, token):
        return self.subs[token]

    def ack_subscription(self, product_id, token):
        self.acked.append(token)

    def product(self, product_id, token):
        return self.products[token]

    def consume_product(self, product_id, token):
        self.consumed.append(token)
        self.products[token]["consumptionState"] = 1


PLAY = FakePlay()


def iso(ts):
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fake_verify(id_token, client_id):
    assert client_id == CFG["SINGMOTION_GOOGLE_WEB_CLIENT_ID"]
    if not id_token.startswith("good-"):
        raise ValueError("bad token")
    who = id_token.removeprefix("good-")
    return {"sub": f"sub-{who}", "email": f"{who}@example.com", "name": who.title(), "email_verified": True}


def check(name, cond, detail=""):
    if not cond:
        FAIL.append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))


def main():
    data = Path(tempfile.mkdtemp())
    (data / "outputs").mkdir()
    svc = PA.Services(jobs={}, users={}, sessions={}, purchases={}, reports={},
                      cfg=lambda k, d: CFG.get(k, d), data_dir=data,
                      spawn_job=lambda jid: SPAWNED.append(jid) or f"fc-{jid}", cancel_call=CANCELLED.append,
                      spent_usd=lambda: SPENT["usd"] + sum(j["estimate_usd"] for j in svc.jobs.values()
                                                           if PA._active(j)),
                      estimate=lambda d: {"usd": 0.85 * d / 10, "seconds": 588}, model_label="test model",
                      verify_google=fake_verify, play=lambda: PLAY, owner_key=OWNER_KEY)
    c = TestClient(PA.build_app(svc))
    files = lambda: {"photo": ("p.jpg", b"\xff\xd8jpeg"), "song": ("s.mp3", b"ID3song")}  # noqa: E731
    consent = {"consent_photo": "true", "consent_song": "true"}
    OWN = {"Authorization": f"Bearer {OWNER_KEY}"}

    # public config
    r = c.get("/v1/config").json()
    check("config: sign-in and billing on, 3 plans", r["sign_in_enabled"] and r["billing_enabled"] and len(r["plans"]) == 3)
    check("no key -> 401", c.get("/v1/status").status_code == 401)
    check("bad session -> 401", c.get("/v1/status", headers={"Authorization": "Bearer nope"}).status_code == 401)

    # owner
    r = c.get("/v1/status", headers=OWN).json()
    check("owner status shows budget", r["owner"] and r["budget_usd"] == 50 and "left_usd" in r)
    r = c.post("/v1/jobs", headers=OWN, files=files(), data={"duration_s": "10"})
    check("job without consent -> 400", r.status_code == 400)
    r = c.post("/v1/jobs", headers=OWN, files=files(), data={"duration_s": "10", **consent})
    check("owner job starts", r.status_code == 200 and SPAWNED, r.text)
    oj = r.json()["id"]
    check("owner busy while running", c.get("/v1/status", headers=OWN).json()["busy"])
    r = c.delete(f"/v1/jobs/{oj}", headers=OWN).json()
    check("owner cancel", r["cancelled"] and f"fc-{oj}" in CANCELLED)

    # customer sign-in
    check("bad Google token -> 401", c.post("/v1/auth/google", json={"id_token": "bad"}).status_code == 401)
    r = c.post("/v1/auth/google", json={"id_token": "good-ana"}).json()
    A = {"Authorization": f"Bearer {r['session']}"}
    uid_a = "g:sub-ana"
    check("sign-in gives session, terms not yet ok", r["session"] and not r["terms_ok"])
    check("account_ref has no email", "@" not in r["account_ref"] and len(r["account_ref"]) == 64)
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("job before terms -> 403", r.status_code == 403)
    r = c.post("/v1/me/terms", headers=A, json={"version": AC.TERMS_VERSION, "age_confirmed": False})
    check("under 18 refused", r.status_code == 403)
    r = c.post("/v1/me/terms", headers=A, json={"version": "old", "age_confirmed": True})
    check("old terms version refused", r.status_code == 409)
    r = c.post("/v1/me/terms", headers=A, json={"version": AC.TERMS_VERSION, "age_confirmed": True})
    check("terms accepted", r.status_code == 200)
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("no videos -> 402", r.status_code == 402)
    st = c.get("/v1/status", headers=A).json()
    check("customer status hides budget", "budget_usd" not in st and st["videos"]["left"] == 0)

    # subscription purchase
    exp = time.time() + 30 * 86400
    PLAY.subs["tok-sub-1"] = {"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                              "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING",
                              "lineItems": [{"productId": "singmotion_plus", "expiryTime": iso(exp)}],
                              "externalAccountIdentifiers": {"obfuscatedExternalAccountId": AC.account_ref(uid_a)}}
    r = c.post("/v1/billing/verify", headers=A, json={"product_id": "singmotion_plus", "purchase_token": "tok-sub-1"})
    check("Plus bought: 6 videos, acknowledged", r.status_code == 200 and r.json()["videos"]["left"] == 6
          and "tok-sub-1" in PLAY.acked, r.text)
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("customer job starts", r.status_code == 200 and "estimate_usd" not in r.json(), r.text)
    j1 = r.json()["id"]
    check("one video used", c.get("/v1/me", headers=A).json()["videos"]["left"] == 5)
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("second job while one runs -> 409", r.status_code == 409)
    g = c.get(f"/v1/jobs/{j1}", headers=A).json()
    check("job view hides internals", not any(k in g for k in ("uid", "call_id", "reserved", "estimate_usd")))
    r = c.delete(f"/v1/jobs/{j1}", headers=A).json()
    check("cancel before GPU gives the video back", r["refunded"]
          and c.get("/v1/me", headers=A).json()["videos"]["left"] == 6)

    # failed job -> refund; done job -> used
    j2 = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent}).json()["id"]
    PA.finish_job(svc, j2, {"status": "failed", "error": "boom"})
    check("failed video gives the video back", c.get("/v1/me", headers=A).json()["videos"]["left"] == 6)
    j3 = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent}).json()["id"]
    (data / "outputs" / f"SingMotion_{j3}.mp4").write_bytes(b"mp4")
    PA.finish_job(svc, j3, {"status": "done", "output": f"SingMotion_{j3}.mp4"})
    check("finished video counts", c.get("/v1/me", headers=A).json()["videos"]["left"] == 5)
    r = c.get(f"/v1/jobs/{j3}/video", headers=A)
    check("download", r.status_code == 200 and r.content == b"mp4")

    # another customer cannot see it
    r = c.post("/v1/auth/google", json={"id_token": "good-ben"}).json()
    B = {"Authorization": f"Bearer {r['session']}"}
    check("other customer cannot see the video", c.get(f"/v1/jobs/{j3}", headers=B).status_code == 404)
    r = c.post("/v1/billing/verify", headers=B, json={"product_id": "singmotion_plus", "purchase_token": "tok-sub-1"})
    check("purchase of another account -> 409", r.status_code == 409)

    # renewal starts a new allowance
    u = svc.users[uid_a]
    u["sub"]["expiry"] = time.time() - 1
    svc.users[uid_a] = u
    PLAY.subs["tok-sub-1"]["lineItems"][0]["expiryTime"] = iso(exp + 30 * 86400)
    check("renewal resets the allowance", c.get("/v1/me", headers=A).json()["videos"]["left"] == 6)
    # cancelled subscription keeps access until the end of the period, then stops
    PLAY.subs["tok-sub-1"]["subscriptionState"] = "SUBSCRIPTION_STATE_CANCELED"
    u = svc.users[uid_a]
    u["sub"]["state"] = "SUBSCRIPTION_STATE_CANCELED"
    svc.users[uid_a] = u
    check("cancelled plan still works until it ends", c.get("/v1/me", headers=A).json()["videos"]["left"] == 6)
    u = svc.users[uid_a]
    u["sub"]["expiry"] = time.time() - 1
    svc.users[uid_a] = u
    PLAY.subs["tok-sub-1"]["lineItems"][0]["expiryTime"] = iso(time.time() - 1)
    PLAY.subs["tok-sub-1"]["subscriptionState"] = "SUBSCRIPTION_STATE_EXPIRED"
    check("expired plan gives no videos", c.get("/v1/me", headers=A).json()["videos"]["left"] == 0)

    # extra video, idempotent
    PLAY.products["tok-x-1"] = {"purchaseState": 0, "consumptionState": 0, "acknowledgementState": 0,
                                "obfuscatedExternalAccountId": AC.account_ref(uid_a)}
    for _ in range(2):
        r = c.post("/v1/billing/verify", headers=A, json={"product_id": AC.EXTRA_PRODUCT, "purchase_token": "tok-x-1"})
    check("extra video counted once and consumed", r.json()["videos"]["extra"] == 1 and "tok-x-1" in PLAY.consumed)

    # capacity and budget
    CFG["SINGMOTION_MAX_CONCURRENT_JOBS"] = "1"
    c.post("/v1/me/terms", headers=B, json={"version": AC.TERMS_VERSION, "age_confirmed": True})
    jb = c.post("/v1/jobs", headers=OWN, files=files(), data={"duration_s": "6", **consent}).json()["id"]
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("all machines busy -> 429, video not used", r.status_code == 429
          and c.get("/v1/me", headers=A).json()["videos"]["extra"] == 1)
    c.delete(f"/v1/jobs/{jb}", headers=OWN)
    CFG["SINGMOTION_MAX_CONCURRENT_JOBS"] = "3"
    SPENT["usd"] = 49.5
    r = c.post("/v1/jobs", headers=A, files=files(), data={"duration_s": "10", **consent})
    check("budget used up: customer 503 without budget details", r.status_code == 503 and "$" not in r.text)
    r = c.post("/v1/jobs", headers=OWN, files=files(), data={"duration_s": "10", **consent})
    check("budget used up: owner 402 with details", r.status_code == 402 and "$" in r.text)
    SPENT["usd"] = 40.0

    # report, delete account
    r = c.post("/v1/report", headers=A, json={"reason": "Someone used my face", "details": "x", "job_id": j3})
    check("report stored", r.status_code == 200 and len(svc.reports) == 1)
    r = c.delete("/v1/me", headers=A)
    check("account deleted", r.status_code == 200 and uid_a not in svc.users
          and not (data / "outputs" / f"SingMotion_{j3}.mp4").exists())
    check("deleted account's session refused", c.get("/v1/me", headers=A).status_code == 401)
    check("owner account cannot be deleted", c.delete("/v1/me", headers=OWN).status_code == 400)

    print(f"\n{'ALL PASSED' if not FAIL else 'FAILED: ' + ', '.join(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
