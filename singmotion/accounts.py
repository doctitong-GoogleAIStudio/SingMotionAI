"""Customer accounts for the SingMotion AI phone app: plans, monthly video allowances, Google Play purchases.

Pure logic on plain dicts, so it can be tested on the PC. The phone API (singmotion/phone_api.py) stores the records
in Modal Dicts. Google sign-in gives each customer a stable id ("g:<Google subject>"); the developer's own app key
is the "owner" account (no allowance, only the Modal budget applies).
"""
from __future__ import annotations

import hashlib
import json
import time

# Changing the terms or privacy policy: raise this, and every customer is asked to accept again.
TERMS_VERSION = "2026-12-08"
OWNER_UID = "owner"

# Google Play product ids (create them with exactly these ids in Play Console, see docs/PLAY_SETUP.md).
# Each subscription has one monthly auto-renewing base plan; unused videos do not roll over.
PLANS = {
    "singmotion_starter": {"name": "Starter", "videos": 3, "list_price": "$4.99/month"},
    "singmotion_plus": {"name": "Plus", "videos": 6, "list_price": "$9.99/month"},
    "singmotion_pro": {"name": "Pro", "videos": 12, "list_price": "$19.99/month"},
}
EXTRA_PRODUCT = "singmotion_extra_video"   # one-time, consumable: one extra video, never expires
EXTRA_LIST_PRICE = "$1.99"

# subscriptionsv2 states that still give access until expiryTime (CANCELED = auto-renew off, paid period not over)
_ENTITLED_STATES = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD", "SUBSCRIPTION_STATE_CANCELED"}


class NoVideosLeft(Exception):
    pass


def account_ref(uid: str) -> str:
    """The id handed to Google Play as obfuscatedAccountId: ties a purchase to the account, contains no personal
    data (Play rejects ids that look like emails)."""
    return hashlib.sha256(("singmotion:" + uid).encode()).hexdigest()[:64]


def token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_user(uid: str, email: str = "", name: str = "") -> dict:
    return {"uid": uid, "email": email, "name": name, "created": time.time(), "terms_version": None,
            "terms_at": None, "age_confirmed": False, "sub": None, "period_key": None, "used_in_period": 0,
            "extra_videos": 0}


def terms_ok(user: dict) -> bool:
    return user.get("uid") == OWNER_UID or (user.get("terms_version") == TERMS_VERSION and bool(user.get("age_confirmed")))


def active_plan(user: dict, now: float | None = None) -> tuple[str | None, float | None]:
    """(product id, period end) of the subscription that gives access now, else (None, None)."""
    now = now or time.time()
    s = user.get("sub") or {}
    if s.get("product_id") in PLANS and s.get("state") in _ENTITLED_STATES and float(s.get("expiry") or 0) > now:
        return s["product_id"], float(s["expiry"])
    return None, None


def _sync_period(user: dict, now: float) -> None:
    """A new paid period (renewal changes the expiry) starts a fresh allowance."""
    plan, end = active_plan(user, now)
    key = f"{plan}:{int(end)}" if plan else None
    if key != user.get("period_key"):
        user["period_key"] = key
        user["used_in_period"] = 0


def videos_left(user: dict, now: float | None = None) -> dict:
    now = now or time.time()
    _sync_period(user, now)
    plan, end = active_plan(user, now)
    allowance = PLANS[plan]["videos"] if plan else 0
    used = int(user.get("used_in_period") or 0) if plan else 0
    extra = int(user.get("extra_videos") or 0)
    return {"plan": plan, "plan_name": PLANS[plan]["name"] if plan else None, "allowance": allowance,
            "used": used, "plan_left": max(0, allowance - used), "extra": extra,
            "left": max(0, allowance - used) + extra, "period_end": end}


def reserve_video(user: dict, now: float | None = None) -> dict:
    """Takes one video from the plan's allowance first, then from extra videos. Returns how, for a refund."""
    now = now or time.time()
    v = videos_left(user, now)
    if v["plan_left"] > 0:
        user["used_in_period"] = v["used"] + 1
        return {"source": "plan", "period_key": user["period_key"]}
    if v["extra"] > 0:
        user["extra_videos"] = v["extra"] - 1
        return {"source": "extra"}
    raise NoVideosLeft()


def refund_video(user: dict, reserved: dict | None) -> None:
    """Gives a video back (the video failed, or was cancelled before the GPU started)."""
    if not reserved:
        return
    if reserved.get("source") == "plan" and reserved.get("period_key") == user.get("period_key"):
        user["used_in_period"] = max(0, int(user.get("used_in_period") or 0) - 1)
    elif reserved.get("source") == "extra":
        user["extra_videos"] = int(user.get("extra_videos") or 0) + 1


def _rfc3339(ts: str) -> float:
    import datetime as dt
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def parse_subscription(resp: dict) -> dict:
    """The parts of an Android Publisher purchases.subscriptionsv2.get response that matter here."""
    items = resp.get("lineItems") or []
    best = max(items, key=lambda i: _rfc3339(i.get("expiryTime", "1970-01-01T00:00:00Z")), default={})
    return {"product_id": best.get("productId"),
            "expiry": _rfc3339(best["expiryTime"]) if best.get("expiryTime") else 0.0,
            "state": resp.get("subscriptionState"),
            "acknowledged": resp.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED",
            "account_ref": (resp.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId"),
            "test": "testPurchase" in resp}


def parse_product(resp: dict) -> dict:
    """The parts of an Android Publisher purchases.products.get response that matter here."""
    return {"purchased": resp.get("purchaseState") == 0, "consumed": resp.get("consumptionState") == 1,
            "acknowledged": resp.get("acknowledgementState") == 1,
            "account_ref": resp.get("obfuscatedExternalAccountId"), "test": resp.get("purchaseType") == 0}


class PlayClient:
    """Google Play Developer API (Android Publisher v3) with a service account that has access to the app in
    Play Console. Needs google-auth and requests."""
    BASE = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}/purchases"

    def __init__(self, package: str, service_account_json: str):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_info(
            json.loads(service_account_json), scopes=["https://www.googleapis.com/auth/androidpublisher"])
        self.s = AuthorizedSession(creds)
        self.base = self.BASE.format(pkg=package)

    def _call(self, method: str, path: str) -> dict:
        r = self.s.request(method, self.base + path, timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(f"Google Play API {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def subscription(self, token: str) -> dict:
        return self._call("GET", f"/subscriptionsv2/tokens/{token}")

    def ack_subscription(self, product_id: str, token: str) -> None:
        self._call("POST", f"/subscriptions/{product_id}/tokens/{token}:acknowledge")

    def product(self, product_id: str, token: str) -> dict:
        return self._call("GET", f"/products/{product_id}/tokens/{token}")

    def consume_product(self, product_id: str, token: str) -> None:
        self._call("POST", f"/products/{product_id}/tokens/{token}:consume")


def verify_google_id_token(id_token: str, client_id: str) -> dict:
    """Checks a Google sign-in ID token (signature, expiry, audience = our web client id). Returns its claims."""
    from google.auth.transport import requests as gar
    from google.oauth2 import id_token as gid
    claims = gid.verify_oauth2_token(id_token, gar.Request(), audience=client_id)
    if claims.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise ValueError("wrong issuer")
    if not claims.get("email_verified", False):
        raise ValueError("email not verified")
    return claims
