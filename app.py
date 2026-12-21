import os
import time
import re
import json
import shutil
import tempfile
import threading
import traceback
import asyncio
import socket
import subprocess
import urllib.request
import urllib.parse
import urllib.error
from typing import Optional
from urllib.parse import quote
from pathlib import Path

# Ensure local tool binaries are discoverable (aria2c, ffmpeg, ffprobe).
_BASE_DIR_BOOT = Path(__file__).resolve().parent
_extra_bins = [
    str(_BASE_DIR_BOOT / "bin"),
    str(Path.home() / ".local" / "bin"),
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
]
_os_path = os.environ.get("PATH", "")
for _p in _extra_bins:
    if _p and _p not in _os_path.split(":"):
        _os_path = _p + ":" + _os_path
os.environ["PATH"] = _os_path
os.environ.setdefault("DENO_DIR", "/tmp/deno_cache")
# The bgutil script-mode provider caches tokens under $XDG_CACHE_HOME (or
# $HOME/.cache). $HOME is read-only on Vercel, so point it at /tmp.
os.environ.setdefault("XDG_CACHE_HOME", "/tmp/gn_cache")
try:
    Path(os.environ["XDG_CACHE_HOME"]).mkdir(parents=True, exist_ok=True)
except Exception:
    pass

import yt_dlp
from fastapi import FastAPI, Query, HTTPException, Form, Request, BackgroundTasks
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

app = FastAPI(title="GrabNova - Online Video Downloader", version="3.0.0")

# Serve static assets (css/js/img)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ============================================================
#  SUPABASE AUTH CONFIG
# ============================================================
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://ndbatzewcxudyjiletzo.supabase.co")
SUPABASE_ANON_KEY = os.environ.get(
    "SUPABASE_ANON_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im5kYmF0emV3Y3h1ZHlqaWxldHpvIiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTczNTA1MTAsImV4cCI6MjExMjkyNjUxMH0.x1qg2wBecEXcNPjm5KBEP7HcZxUrShwrIk8YNP2CfZw",
)
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

GN_AT = "gn_at"
GN_RT = "gn_rt"


def sb_request(method: str, path: str, payload=None, token: Optional[str] = None, service: bool = False):
    """Call a Supabase REST/auth endpoint with stdlib urllib. Returns (status, json)."""
    url = SUPABASE_URL + path
    key = SUPABASE_SERVICE_KEY if service else SUPABASE_ANON_KEY
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("apikey", key)
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + (token or key))
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = resp.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body) if body.strip() else {}
            except Exception:
                parsed = {"raw": body[:500]}
            return resp.status, parsed
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body) if body.strip() else {}
        except Exception:
            parsed = {"message": body[:500]}
        return e.code, parsed
    except Exception as e:
        return 502, {"message": str(e)[:300]}


def _set_auth_cookies(response, session: dict):
    at = session.get("access_token")
    rt = session.get("refresh_token")
    if at:
        response.set_cookie(GN_AT, at, max_age=7 * 24 * 3600, httponly=True, samesite="lax", secure=True, path="/")
    if rt:
        response.set_cookie(GN_RT, rt, max_age=30 * 24 * 3600, httponly=True, samesite="lax", secure=True, path="/")
    return response


def _clear_auth_cookies(response):
    response.delete_cookie(GN_AT, path="/")
    response.delete_cookie(GN_RT, path="/")
    return response


def _validate_session(at: Optional[str], rt: Optional[str]):
    """Validate access token; auto-refresh with the refresh token if needed.
    Returns (user_dict_or_None, new_access_token_or_None, new_refresh_token_or_None)."""
    if at:
        status, data = sb_request("GET", "/auth/v1/user", token=at)
        if status == 200 and data.get("id"):
            return data, None, None
    if rt:
        status, data = sb_request("POST", "/auth/v1/token?grant_type=refresh_token", {"refresh_token": rt})
        if status == 200 and data.get("access_token"):
            user = data.get("user") or {}
            if not user.get("id"):
                st2, user = sb_request("GET", "/auth/v1/user", token=data["access_token"])
                if st2 != 200:
                    return None, None, None
            return user, data.get("access_token"), data.get("refresh_token")
    return None, None, None


async def _get_session_user(request: Request):
    """Return (user, new_tokens) where new_tokens is a dict when tokens were refreshed."""
    at = request.cookies.get(GN_AT)
    rt = request.cookies.get(GN_RT)
    if not at and not rt:
        return None, None
    loop = asyncio.get_event_loop()
    user, new_at, new_rt = await loop.run_in_executor(None, _validate_session, at, rt)
    tokens = None
    if new_at:
        tokens = {"access_token": new_at, "refresh_token": new_rt}
    return user, tokens


def _auth_json_error():
    return JSONResponse({"error": "auth_required", "message": "Please log in to continue."}, status_code=401)


async def _require_user(request: Request):
    user, tokens = await _get_session_user(request)
    return user, tokens


def _profile_get(uid: str):
    status, data = sb_request(
        "GET",
        f"/rest/v1/profiles?id=eq.{quote(uid)}&select=username,bio,avatar_color,password_set,created_at",
        service=True,
    )
    if status == 200 and isinstance(data, list) and data:
        return data[0]
    return None


def _username_available(username: str) -> bool:
    status, data = sb_request(
        "GET", f"/rest/v1/profiles?username=eq.{quote(username)}&select=id", service=True
    )
    if status == 200:
        return not (isinstance(data, list) and data)
    return True


def _find_email_by_username(username: str) -> Optional[str]:
    status, data = sb_request(
        "GET", f"/rest/v1/profiles?username=ilike.{quote(username)}&select=id", service=True
    )
    if status != 200 or not isinstance(data, list) or not data:
        return None
    uid = data[0]["id"]
    st2, usr = sb_request("GET", f"/auth/v1/admin/users/{uid}", service=True)
    if st2 == 200:
        return usr.get("email")
    return None


def _apply_username(uid: str, username: Optional[str], current_username: Optional[str]) -> Optional[str]:
    """Set the profile username after verification. Only replaces auto-generated fallback names."""
    if not username:
        return current_username
    username = username.strip().lower()
    if not USERNAME_RE.match(username):
        return current_username
    cur = (current_username or "").strip().lower()
    if cur == username:
        return current_username
    # Only overwrite auto-generated names (user_xxxxxxxxxx) to avoid stealing a chosen name.
    if cur and not re.match(r"^user_[a-z0-9]{6,14}$", cur):
        return current_username
    if not _username_available(username):
        return current_username
    sb_request("PATCH", f"/rest/v1/profiles?id=eq.{quote(str(uid))}", {"username": username}, service=True)
    sb_request("PUT", f"/auth/v1/admin/users/{uid}", {"user_metadata": {"username": username}}, service=True)
    return username


# ============================================================
#  PYDANTIC MODELS
# ============================================================
class ExtractReq(BaseModel):
    url: str


class SignupReq(BaseModel):
    email: str
    username: str


class VerifyReq(BaseModel):
    email: str
    code: str
    username: Optional[str] = None


class LoginReq(BaseModel):
    identifier: str
    password: str


class PasswordReq(BaseModel):
    password: str
    username: Optional[str] = None


class ProfileReq(BaseModel):
    bio: Optional[str] = ""
    avatar_color: Optional[str] = None
    nickname: Optional[str] = None
    username: Optional[str] = None
    avatar_url: Optional[str] = None


class SessionReq(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    username: Optional[str] = None


class EmailReq(BaseModel):
    email: str


class UsernameReq(BaseModel):
    username: str


# ============================================================
#  AUTH ENDPOINTS
# ============================================================
USERNAME_RE = re.compile(r"^[a-z0-9._]{3,24}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@app.post("/api/auth/check-username")
async def auth_check_username(payload: UsernameReq):
    username = (payload.username or "").strip().lower()
    if not USERNAME_RE.match(username):
        return JSONResponse({"available": False, "valid": False, "message": "3-24 letters, numbers, dot or underscore."})
    ok = await asyncio.get_event_loop().run_in_executor(None, _username_available, username)
    return JSONResponse({"available": ok, "valid": True})


@app.post("/api/auth/signup")
async def auth_signup(payload: SignupReq):
    email = (payload.email or "").strip().lower()
    username = (payload.username or "").strip().lower()
    if not EMAIL_RE.match(email):
        return JSONResponse({"ok": False, "message": "Please enter a valid email address."}, status_code=400)
    if not USERNAME_RE.match(username):
        return JSONResponse({"ok": False, "message": "Username must be 3-24 letters, numbers, dot or underscore."}, status_code=400)
    available = await asyncio.get_event_loop().run_in_executor(None, _username_available, username)
    if not available:
        return JSONResponse({"ok": False, "message": "This username is already taken. Try another."}, status_code=400)

    status, data = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: sb_request("POST", "/auth/v1/otp", {"email": email, "create_user": True, "data": {"username": username}}),
    )
    # Always report success to avoid account enumeration.
    return JSONResponse({"ok": True, "message": "Verification code sent to your email."})


@app.post("/api/auth/resend")
async def auth_resend(payload: EmailReq):
    email = (payload.email or "").strip().lower()
    if not EMAIL_RE.match(email):
        return JSONResponse({"ok": False, "message": "Invalid email."}, status_code=400)
    await asyncio.get_event_loop().run_in_executor(
        None, lambda: sb_request("POST", "/auth/v1/otp", {"email": email, "create_user": True})
    )
    return JSONResponse({"ok": True, "message": "A new code has been sent."})


@app.post("/api/auth/verify")
async def auth_verify(payload: VerifyReq):
    email = (payload.email or "").strip().lower()
    code = (payload.code or "").strip()
    if not email or not code:
        return JSONResponse({"ok": False, "message": "Email and code are required."}, status_code=400)
    def _do_verify(vtype):
        return sb_request("POST", "/auth/v1/verify", {"type": vtype, "email": email, "token": code})

    status, data = await asyncio.get_event_loop().run_in_executor(None, lambda: _do_verify("email"))
    if status != 200 or not data.get("access_token"):
        # Codes sent to already-verified users come from the magic-link flow.
        status2, data2 = await asyncio.get_event_loop().run_in_executor(None, lambda: _do_verify("magiclink"))
        if status2 == 200 and data2.get("access_token"):
            status, data = status2, data2
    if status != 200 or not data.get("access_token"):
        msg = data.get("msg") or data.get("message") or data.get("error_description") or "Invalid or expired code."
        return JSONResponse({"ok": False, "message": str(msg)[:200]}, status_code=400)
    user = data.get("user") or {}
    # Make sure profile row exists (trigger normally handles this).
    uid = user.get("id")
    meta_username = ((user.get("user_metadata") or {}).get("username") or "").strip().lower()
    if uid:
        def _ensure_profile():
            prof = _profile_get(uid)
            if prof is None:
                uname = meta_username or ("user_" + re.sub(r"[^a-z0-9]", "", (uid or ""))[:10])
                sb_request(
                    "POST",
                    "/rest/v1/profiles",
                    {"id": uid, "username": uname},
                    service=True,
                )
                prof = _profile_get(uid)
            final_u = _apply_username(uid, payload.username, (prof or {}).get("username"))
            if final_u != (prof or {}).get("username"):
                prof = _profile_get(uid)
            return prof
        prof = await asyncio.get_event_loop().run_in_executor(None, _ensure_profile)
    else:
        prof = None
    needs_password = not ((user.get("user_metadata") or {}).get("password_set"))
    resp = JSONResponse({"ok": True, "needs_password": bool(needs_password), "username": (prof or {}).get("username") or meta_username})
    return _set_auth_cookies(resp, data)


@app.post("/api/auth/login-code")
async def auth_login_code(payload: EmailReq):
    email = (payload.email or "").strip().lower()
    if not EMAIL_RE.match(email):
        return JSONResponse({"ok": False, "message": "Enter a valid email address."}, status_code=400)
    status, data = await asyncio.get_event_loop().run_in_executor(
        None, lambda: sb_request("POST", "/auth/v1/otp", {"email": email, "create_user": False})
    )
    if status not in (200, 201):
        message = data.get("msg") or data.get("message") or "Could not send sign-in code. Check the email and try again."
        return JSONResponse({"ok": False, "message": str(message)[:180]}, status_code=400)
    return JSONResponse({"ok": True, "message": "Sign-in code sent."})


@app.post("/api/auth/login-verify")
async def auth_login_verify(payload: VerifyReq):
    email = (payload.email or "").strip().lower()
    code = (payload.code or "").strip()
    if not EMAIL_RE.match(email) or not code:
        return JSONResponse({"ok": False, "message": "Enter your email and verification code."}, status_code=400)
    status, data = await asyncio.get_event_loop().run_in_executor(
        None, lambda: sb_request("POST", "/auth/v1/verify", {"type": "email", "email": email, "token": code})
    )
    if status != 200 or not data.get("access_token"):
        status, data = await asyncio.get_event_loop().run_in_executor(
            None, lambda: sb_request("POST", "/auth/v1/verify", {"type": "magiclink", "email": email, "token": code})
        )
    if status != 200 or not data.get("access_token"):
        msg = data.get("msg") or data.get("message") or "Invalid or expired code."
        return JSONResponse({"ok": False, "message": str(msg)[:180]}, status_code=400)
    user = data.get("user") or {}
    uid = user.get("id")
    prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, uid) if uid else None
    resp = JSONResponse({"ok": True, "username": (prof or {}).get("username") or ((user.get("user_metadata") or {}).get("username"))})
    return _set_auth_cookies(resp, data)


@app.post("/api/auth/login")
async def auth_login(payload: LoginReq):
    identifier = (payload.identifier or "").strip()
    password = payload.password or ""
    if not identifier or not password:
        return JSONResponse({"ok": False, "message": "Please fill in all fields."}, status_code=400)
    email = identifier.lower()
    if "@" not in identifier:
        email = await asyncio.get_event_loop().run_in_executor(None, _find_email_by_username, identifier.lower())
        if not email:
            return JSONResponse({"ok": False, "message": "Incorrect username or password."}, status_code=400)
    status, data = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: sb_request("POST", "/auth/v1/token?grant_type=password", {"email": email, "password": password}),
    )
    if status != 200 or not data.get("access_token"):
        msg = data.get("message") or data.get("error_description") or data.get("msg") or ""
        if "Invalid login credentials" in str(msg) or "invalid" in str(msg).lower():
            msg = "Incorrect username or password."
        elif "not confirmed" in str(msg).lower() or "confirm" in str(msg).lower():
            msg = "Please verify your email first."
        return JSONResponse({"ok": False, "message": str(msg)[:200]}, status_code=400)
    user = data.get("user") or {}
    uid = user.get("id")
    prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, uid) if uid else None
    resp = JSONResponse({"ok": True, "username": (prof or {}).get("username")})
    return _set_auth_cookies(resp, data)


@app.post("/api/auth/logout")
async def auth_logout(request: Request, background_tasks: BackgroundTasks):
    at = request.cookies.get(GN_AT)
    if at:
        # Return immediately while revoking the Supabase token in the background.
        background_tasks.add_task(sb_request, "POST", "/auth/v1/logout", None, at)
    resp = JSONResponse({"ok": True})
    return _clear_auth_cookies(resp)


@app.get("/api/auth/me")
async def auth_me(request: Request):
    user, tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    uid = user.get("id")
    prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, uid) if uid else None
    resp = JSONResponse({
        "ok": True,
        "user": {
            "id": uid,
            "email": user.get("email"),
            "username": (prof or {}).get("username") or ((user.get("user_metadata") or {}).get("username")),
            "nickname": ((user.get("user_metadata") or {}).get("nickname") or ""),
            "avatar_url": ((user.get("user_metadata") or {}).get("avatar_url") or ""),
            "bio": (prof or {}).get("bio") or "",
            "avatar_color": (prof or {}).get("avatar_color") or "#00a859",
            "password_set": bool((prof or {}).get("password_set") or (user.get("user_metadata") or {}).get("password_set")),
            "created_at": (prof or {}).get("created_at"),
        },
    })
    if tokens:
        _set_auth_cookies(resp, tokens)
    return resp


@app.post("/api/auth/set-password")
async def auth_set_password(request: Request, payload: PasswordReq):
    user, tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    password = payload.password or ""
    if len(password) < 8:
        return JSONResponse({"ok": False, "message": "Password must be at least 8 characters."}, status_code=400)
    # Allow setting the username here when it is still the auto-generated fallback.
    if payload.username:
        cur_prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, str(user.get("id")))
        await asyncio.get_event_loop().run_in_executor(
            None, lambda: _apply_username(str(user.get("id")), payload.username, (cur_prof or {}).get("username"))
        )
    at = (tokens or {}).get("access_token") or request.cookies.get(GN_AT)
    status, data = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: sb_request("PUT", "/auth/v1/user", {"password": password, "data": {"password_set": True}}, token=at),
    )
    if status != 200:
        msg = data.get("message") or data.get("msg") or "Could not set password."
        return JSONResponse({"ok": False, "message": str(msg)[:200]}, status_code=400)
    uid = user.get("id")
    await asyncio.get_event_loop().run_in_executor(
        None, lambda: sb_request("PATCH", f"/rest/v1/profiles?id=eq.{quote(str(uid))}", {"password_set": True}, service=True)
    )
    resp = JSONResponse({"ok": True})
    if tokens:
        _set_auth_cookies(resp, tokens)
    return resp


@app.post("/api/auth/update-profile")
async def auth_update_profile(request: Request, payload: ProfileReq):
    user, tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    uid = str(user.get("id"))
    updates = {}
    if payload.bio is not None:
        updates["bio"] = payload.bio[:150]
    if payload.avatar_color and re.match(r"^#[0-9a-fA-F]{6}$", payload.avatar_color):
        updates["avatar_color"] = payload.avatar_color
    meta = dict(user.get("user_metadata") or {})
    if payload.username is not None:
        username = payload.username.strip().lower()
        if not USERNAME_RE.match(username):
            return JSONResponse({"ok": False, "message": "Username must be 3–24 characters: letters, numbers, dot or underscore."}, status_code=400)
        current = (meta.get("username") or "").strip().lower()
        prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, uid)
        current = ((prof or {}).get("username") or current).strip().lower()
        if username != current:
            available = await asyncio.get_event_loop().run_in_executor(None, _username_available, username)
            if not available:
                return JSONResponse({"ok": False, "message": "That username is already taken."}, status_code=409)
            updates["username"] = username
        meta["username"] = username
    if payload.nickname is not None:
        meta["nickname"] = payload.nickname.strip()[:40]
    if payload.avatar_url is not None:
        avatar = payload.avatar_url.strip()
        if avatar and (not avatar.startswith("data:image/jpeg;base64,") or len(avatar) > 120000):
            return JSONResponse({"ok": False, "message": "Please choose a smaller JPEG profile photo."}, status_code=400)
        meta["avatar_url"] = avatar
    if updates:
        status, data = await asyncio.get_event_loop().run_in_executor(
            None, lambda: sb_request("PATCH", f"/rest/v1/profiles?id=eq.{quote(uid)}", updates, service=True)
        )
        if status not in (200, 204):
            return JSONResponse({"ok": False, "message": "Could not update profile. Try again."}, status_code=502)
    if payload.nickname is not None or payload.avatar_url is not None or payload.username is not None:
        status, data = await asyncio.get_event_loop().run_in_executor(
            None, lambda: sb_request("PUT", f"/auth/v1/admin/users/{quote(uid)}", {"user_metadata": meta}, service=True)
        )
        if status != 200:
            return JSONResponse({"ok": False, "message": "Could not update account details. Try again."}, status_code=502)
    resp = JSONResponse({"ok": True, "username": meta.get("username"), "nickname": meta.get("nickname")})
    if tokens:
        _set_auth_cookies(resp, tokens)
    return resp


@app.post("/api/auth/session")
async def auth_session(payload: SessionReq):
    """Accept tokens from a magic-link / OAuth-style redirect (#fragment) and store as cookies."""
    if not payload.access_token:
        return JSONResponse({"ok": False, "message": "Missing token."}, status_code=400)
    status, user = await asyncio.get_event_loop().run_in_executor(
        None, lambda: sb_request("GET", "/auth/v1/user", token=payload.access_token)
    )
    if status != 200 or not user.get("id"):
        return JSONResponse({"ok": False, "message": "Invalid or expired link."}, status_code=400)
    session = {"access_token": payload.access_token, "refresh_token": payload.refresh_token}
    # Ensure profile
    uid = user["id"]
    meta_username = ((user.get("user_metadata") or {}).get("username") or "").strip().lower()
    def _ensure():
        if _profile_get(uid) is None:
            uname = meta_username or ("user_" + re.sub(r"[^a-z0-9]", "", uid)[:10])
            sb_request("POST", "/rest/v1/profiles", {"id": uid, "username": uname}, service=True)
        prof = _profile_get(uid)
        _apply_username(uid, payload.username, (prof or {}).get("username"))
    await asyncio.get_event_loop().run_in_executor(None, _ensure)
    needs_password = not ((user.get("user_metadata") or {}).get("password_set"))
    resp = JSONResponse({"ok": True, "needs_password": bool(needs_password)})
    return _set_auth_cookies(resp, session)


@app.get("/auth/google")
async def auth_google():
    callback = "https://grabnova.vercel.app/auth/callback"
    target = f"{SUPABASE_URL}/auth/v1/authorize?provider=google&redirect_to={quote(callback, safe='')}"
    return RedirectResponse(url=target, status_code=302)


@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_callback():
    path = TEMPLATES_DIR / "callback.html"
    return HTMLResponse(path.read_text(encoding="utf-8") if path.exists() else "<h2>Processing sign-in...</h2>")


# ============================================================
#  AUTH PAGES
# ============================================================
def _page(name: str) -> HTMLResponse:
    p = TEMPLATES_DIR / name
    if not p.exists():
        return HTMLResponse("<h2>Page not found</h2>", status_code=404)
    return HTMLResponse(p.read_text(encoding="utf-8"))


@app.get("/login", response_class=HTMLResponse)
async def page_login():
    return _page("login.html")


@app.get("/signup", response_class=HTMLResponse)
async def page_signup():
    return _page("signup.html")


@app.get("/verify", response_class=HTMLResponse)
async def page_verify():
    return _page("verify.html")


@app.get("/setup", response_class=HTMLResponse)
async def page_setup():
    return _page("setup.html")


@app.get("/profile", response_class=HTMLResponse)
async def page_profile():
    return _page("profile.html")


# ============================================================
#  VIDEO ENGINE (yt-dlp + aria2c) -- existing
# ============================================================
def which(bin_name: str) -> Optional[str]:
    return shutil.which(bin_name)


def get_aria2c_version() -> Optional[str]:
    path = which("aria2c")
    if not path:
        return None
    try:
        out = subprocess.check_output([path, "--version"], text=True, stderr=subprocess.STDOUT, timeout=5)
        first = out.strip().splitlines()[0] if out.strip() else ""
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", first)
        return m.group(1) if m else first[:40]
    except Exception:
        return "installed"


def get_ffmpeg_location() -> Optional[str]:
    """Return ffmpeg binary path: system ffmpeg first, then bundled imageio-ffmpeg."""
    p = which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def get_ytdlp_version() -> str:
    try:
        return yt_dlp.version.__version__
    except Exception:
        return "unknown"


def get_supported_sites_count() -> int:
    try:
        extractors = yt_dlp.list_extractors()
        return len(extractors)
    except Exception:
        return 1800


def sanitize_filename(name: str) -> str:
    clean = re.sub(r'[\\/*?:"<>|]', "", name or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:120] or "video"


# Optional PO-token provider (https://github.com/Brainicism/bgutil-ytdlp-pot-provider).
# YouTube bot-checks datacenter IPs; a POT provider returns the tokens yt-dlp needs.
POT_PROVIDER_URL = (os.environ.get("GN_POT_PROVIDER_URL") or "").strip().rstrip("/")
# Script mode: fetch_bins.sh clones and builds the provider server into bin/, so the
# token can be generated inside this function (no extra host, no extra quota).
POT_SCRIPT_HOME = BASE_DIR / "bin" / "bgutil-pot-server"
POT_SCRIPT_MAIN = POT_SCRIPT_HOME / "build" / "main.js"
# Optional egress proxy (residential/mobile) - yt-dlp picks it up from here.
PROXY_URL = (os.environ.get("GN_PROXY_URL") or "").strip()


def _log(msg: str) -> None:
    print(f"[grabnova] {msg}", flush=True)


_js_runtime_cache: dict = {}
POT_NODE_XZ = BASE_DIR / "bin" / "node.xz"
POT_NODE_DIR = Path("/tmp/gn_node")


def _unpack_pot_node() -> Optional[str]:
    """The Python runtime has no node, so fetch_bins.sh ships an xz-packed copy
    of the node binary. Unpack it to /tmp (writable, unlike /) on first use."""
    target = POT_NODE_DIR / "node"
    if target.exists() and os.access(target, os.X_OK):
        return str(target)
    if not POT_NODE_XZ.exists():
        return None
    try:
        import lzma
        POT_NODE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = POT_NODE_DIR / "node.tmp"
        with lzma.open(POT_NODE_XZ, "rb") as src, open(tmp, "wb") as dst:
            while True:
                chunk = src.read(4 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
        os.chmod(tmp, 0o755)
        tmp.replace(target)
        _log(f"node unpacked to {target}")
        return str(target)
    except Exception as exc:  # noqa: BLE001
        _log(f"node unpack failed: {exc}")
        return None


def _js_runtime() -> dict:
    """Locate the JS runtime the bgutil *script* mode needs. Cached per process."""
    if _js_runtime_cache:
        return _js_runtime_cache
    info = {"name": None, "path": None, "version": None}
    bundled = None if shutil.which("node") else _unpack_pot_node()
    if bundled:
        # the provider plugin execs a bare `node`, so it has to be on PATH
        os.environ["PATH"] = str(POT_NODE_DIR) + os.pathsep + os.environ.get("PATH", "")
    for name in ("node", "deno"):
        path = shutil.which(name)
        if not path:
            continue
        version = None
        try:
            out = subprocess.check_output([path, "--version"], text=True,
                                          stderr=subprocess.STDOUT, timeout=8).strip()
            version = out.splitlines()[0][:40] if out else None
        except Exception:
            version = "unknown"
        info = {"name": name, "path": path, "version": version}
        break
    _js_runtime_cache.update(info)
    return _js_runtime_cache


WARP_ZIP = BASE_DIR / "bin" / "warp-plus.zip"
WARP_DIR = Path("/tmp/warp")
WARP_PORT = int(os.environ.get("GN_WARP_PORT") or 40000)
_warp_state: dict = {"proc": None, "proxy": None, "error": None}


def _unpack_warp() -> Optional[str]:
    """Extract the bundled warp-plus binary to /tmp (the only writable path)."""
    exe = WARP_DIR / "warp-plus"
    if exe.exists() and os.access(exe, os.X_OK):
        return str(exe)
    if not WARP_ZIP.exists():
        return None
    try:
        import zipfile
        WARP_DIR.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(WARP_ZIP) as archive:
            for info in archive.infolist():
                if info.is_dir() or info.file_size < 1_000_000:
                    continue
                exe.write_bytes(archive.read(info))
                os.chmod(exe, 0o755)
                return str(exe)
    except Exception as exc:  # noqa: BLE001
        _warp_state["error"] = f"unpack failed: {exc}"
    return None


# warp-plus modes to try, cheapest and most likely first. `scan` probes many
# Cloudflare endpoints, `cfon` chains through Psiphon (TCP-heavy, so it still has
# a chance where the pure-UDP WireGuard path is blocked).
_WARP_MODES = {
    "default": [],
    "ipv4": ["-4"],
    "scan": ["--scan"],
    "gool": ["--gool"],
    "cfon": ["--cfon", "--country", "US"],
}
_warp_states: dict = {}


def _warp_proxy(mode: str = "default", timeout: float = 25.0) -> Optional[str]:
    """Start warp-plus once per instance/mode and return its SOCKS5 URL.

    YouTube flags Vercel's datacenter IP: a valid PO token alone still returns
    LOGIN_REQUIRED (verified live). WARP changes the egress IP and needs no root,
    no TUN device and no account.
    """
    mode = (mode or "default").lower()
    if mode in ("1", "on", "yes", "true"):
        mode = "default"
    if mode == "auto":
        # first mode that actually opens its SOCKS port wins; the pure UDP path is
        # cheap to test but was seen failing on the deployment, so scan/cfon follow
        for candidate, budget in (("default", 15.0), ("ipv4", 15.0),
                                  ("scan", 45.0), ("cfon", 45.0)):
            if proxy := _warp_proxy(candidate, timeout=budget):
                return proxy
        return None
    if mode not in _WARP_MODES:
        mode = "default"
    state = _warp_states.setdefault(
        mode, {"proc": None, "proxy": None, "error": None, "log": str(Path(f"/tmp/warp-{mode}.log"))})
    if state["proxy"]:
        return state["proxy"]
    if state["error"]:
        return None
    exe = _unpack_warp()
    if not exe:
        state["error"] = _warp_state.get("error") or "warp-plus not bundled"
        return None
    log_path = Path(state["log"])
    base_port = WARP_PORT + list(_WARP_MODES).index(mode)
    try:
        Path("/tmp/warp_cache").mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "wb")
        proc = subprocess.Popen(
            [exe, "-b", f"127.0.0.1:{base_port}", "--cache-dir", "/tmp/warp_cache",
             "-v", *_WARP_MODES[mode]],
            stdout=log_fh, stderr=subprocess.STDOUT,
            start_new_session=True)
        state["proc"] = proc

        def _tail() -> str:
            try:
                data = log_path.read_bytes()[-600:]
                return data.decode("utf-8", "replace").strip()
            except Exception:  # noqa: BLE001
                return ""

        deadline = time.time() + timeout
        while time.time() < deadline:
            if proc.poll() is not None:
                state["error"] = f"[{mode}] exited (rc={proc.returncode}): {_tail()}"
                return None
            try:
                with socket.create_connection(("127.0.0.1", base_port), timeout=1):
                    state["proxy"] = f"socks5h://127.0.0.1:{base_port}"
                    _log(f"warp[{mode}]: socks5 ready on {base_port}")
                    return state["proxy"]
            except OSError:
                time.sleep(0.5)
        state["error"] = f"[{mode}] socks port never opened: {_tail()}"
    except Exception as exc:  # noqa: BLE001
        state["error"] = f"[{mode}] {type(exc).__name__}: {str(exc)[:160]}"
    _log(f"warp: {state['error']}")
    return None


def _pot_mode() -> str:
    """'http' when an external provider is configured, 'script' when the bundled
    provider is present and a JS runtime exists, otherwise '' (disabled)."""
    if POT_PROVIDER_URL:
        return "http"
    if POT_SCRIPT_MAIN.exists() and _js_runtime().get("name"):
        return "script"
    return ""


_cookie_file_cache: dict = {}


def _normalize_cookies(raw: str) -> str:
    """Accept real newlines and the escaped '\\n' form that pasting into an
    env-var box sometimes produces. Without this the cookie file is written
    as one broken line and YouTube silently ignores it."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if "\n" not in raw and "\\n" in raw:
        raw = raw.replace("\\r\\n", "\n").replace("\\n", "\n")
    if "\t" not in raw and "\\t" in raw:
        raw = raw.replace("\\t", "\t")
    return raw


def _cookie_line_stats(raw: str) -> tuple:
    """Return (data_lines, http_only_lines) for a Netscape cookie string."""
    data = 0
    http_only = 0
    for line in _normalize_cookies(raw).splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            http_only += 1
            data += 1
            continue
        if line.startswith("#"):
            continue
        data += 1
    return data, http_only


def _cookie_opts() -> dict:
    # Owner-provided YouTube cookies (GN_YT_COOKIES env var, Netscape cookies.txt format).
    raw = _normalize_cookies((os.environ.get("GN_YT_COOKIES") or "").strip())
    if not raw:
        return {}
    data_lines, http_only = _cookie_line_stats(raw)
    if data_lines < 1:
        _log("GN_YT_COOKIES is set but contains no cookie lines - ignoring it")
        return {}
    try:
        import hashlib
        key = hashlib.sha1(raw.encode("utf-8")).hexdigest()
        path = _cookie_file_cache.get(key)
        if not path:
            fd, path = tempfile.mkstemp(prefix="gnck_", suffix=".txt")
            os.close(fd)
            with open(path, "w", encoding="utf-8") as fh:
                if not raw.startswith("# Netscape"):
                    fh.write("# Netscape HTTP Cookie File\n")
                fh.write(raw if raw.endswith("\n") else raw + "\n")
            for old in list(_cookie_file_cache.values()):
                try:
                    os.remove(old)
                except Exception:
                    pass
            _cookie_file_cache.clear()
            _cookie_file_cache[key] = path
        _log(f"cookies loaded: {data_lines} lines ({http_only} HttpOnly)")
        return {"cookiefile": path}
    except Exception as e:
        _log(f"cookie file could not be written: {e}")
        return {}


def _base_ydl_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "nocheckcertificate": False,
        "geo_bypass": True,
        "retries": 3,
        "fragment_retries": 3,
        # yt-dlp enables only Deno by default; production ships QuickJS instead.
        "js_runtimes": {"quickjs": {}},
        "socket_timeout": 30,
        **({"ffmpeg_location": get_ffmpeg_location()} if get_ffmpeg_location() else {}),
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        },
    }
    mode = _pot_mode()
    if mode == "http":
        # Handled by the bgutil-ytdlp-pot-provider plugin installed from requirements.txt.
        opts["extractor_args"] = {"youtubepot-bgutilhttp": {"base_url": [POT_PROVIDER_URL]}}
    elif mode == "script":
        # values must be lists: yt-dlp iterates a bare string character by
        # character, which silently resolved server_home to '/'
        opts["extractor_args"] = {"youtubepot-bgutilscript": {"server_home": [str(POT_SCRIPT_HOME)]}}
    if mode:
        # yt-dlp's default fetch_pot=auto only fetches a token when a client marks
        # it required, which is why the live run got LOGIN_REQUIRED with a working
        # provider and no token fetch in the log.
        args = dict(opts.get("extractor_args") or {})
        youtube = dict(args.get("youtube") or {})
        youtube.setdefault("fetch_pot", ["always"])
        args["youtube"] = youtube
        opts["extractor_args"] = args
    if PROXY_URL:
        opts["proxy"] = PROXY_URL
    opts.update(_cookie_opts())
    return opts


def _set_player_clients(opts: dict, clients) -> None:
    """Merge a youtube player_client hint without dropping other extractor args."""
    if not clients:
        return
    args = dict(opts.get("extractor_args") or {})
    youtube = dict(args.get("youtube") or {})
    youtube["player_client"] = list(clients)
    args["youtube"] = youtube
    opts["extractor_args"] = args


# YouTube "Sign in to confirm you're not a bot" workaround: rotate player clients.
# android_music / android_vr use the innertube API and usually pass datacenter-IP checks.
_CLIENT_FALLBACKS: list = [
    ["android_music"],
    ["android_vr"],
    None,
    ["android"],
    ["mweb"],
    ["web_embedded"],
    ["ios"],
    ["tv_simply"],
    ["tv"],
]

# With a PO-token provider the web/tv clients can pass bot checks, and they are the
# only ones that actually consume PO tokens - so try them first.
_CLIENT_FALLBACKS_POT: list = [
    ["web_safari"],
    ["mweb"],
    ["tv"],
    ["web_embedded"],
    ["android_vr"],
    None,
]


def _client_fallbacks() -> list:
    return _CLIENT_FALLBACKS_POT if _pot_mode() else _CLIENT_FALLBACKS


def _is_bot_error(err: Exception) -> bool:
    msg = str(err).lower()
    return ("sign in to confirm" in msg) or ("not a bot" in msg) or ("confirm you" in msg) or ("use --cookies" in msg)


def _is_youtube_url(url: str) -> bool:
    u = (url or "").lower()
    return ("youtube.com/" in u) or ("youtu.be/" in u) or ("youtube-nocookie.com/" in u)


def _normalize_media_url(url: str) -> str:
    # Radio/list links (&list=RD...) trigger extra bot checks - reduce to one clean video URL.
    try:
        if not _is_youtube_url(url):
            return url
        from urllib.parse import urlparse, parse_qs
        u = urlparse(url.strip())
        host = (u.hostname or "").lower()
        vid = None
        if "youtu.be" in host:
            vid = u.path.lstrip("/").split("/")[0]
        else:
            parts = [p for p in u.path.split("/") if p]
            if parts and parts[0] == "watch":
                vid = (parse_qs(u.query).get("v") or [None])[0]
            elif len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
                vid = parts[1]
        if vid and re.fullmatch(r"[\w-]{5,20}", vid):
            return "https://www.youtube.com/watch?v=" + vid
        return url
    except Exception:
        return url


def _has_usable_formats(info) -> bool:
    if not info:
        return False
    if info.get("url") and not info.get("formats"):
        return True
    for f in info.get("formats") or []:
        if f.get("ext") != "mhtml" and not str(f.get("format_id", "")).startswith("sb"):
            return True
    return False


def _extract_info_with_fallback(url: str):
    url = _normalize_media_url(url)
    last_err = None
    first_real_err = None
    for clients in (_client_fallbacks() if _is_youtube_url(url) else [None]):
        opts = _base_ydl_opts()
        opts["skip_download"] = True
        _set_player_clients(opts, clients)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if _has_usable_formats(info):
                return info
            last_err = Exception("No downloadable formats returned (client=%s)." % (clients or "web"))
        except Exception as e:
            if first_real_err is None and not _is_bot_error(e):
                first_real_err = e
            last_err = e
            continue
    raise first_real_err or last_err or Exception("Could not extract video info.")


def _download_with_fallback(url: str, ydl_opts: dict) -> None:
    url = _normalize_media_url(url)
    last_err = None
    first_real_err = None
    for clients in (_client_fallbacks() if _is_youtube_url(url) else [None]):
        opts = dict(ydl_opts)
        _set_player_clients(opts, clients)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            return
        except Exception as e:
            if first_real_err is None and not _is_bot_error(e):
                first_real_err = e
            last_err = e
            continue
    raise first_real_err or last_err or Exception("Download failed.")


def _aria2c_downloader_opts() -> dict:
    aria2c = which("aria2c")
    if not aria2c:
        return {}
    return {
        "external_downloader": {"default": aria2c, "m3u8": "native", "dash": "native"},
        "external_downloader_args": {
            "default": [
                "--min-split-size=1M", "--max-connection-per-server=16", "--split=16",
                "--max-concurrent-downloads=16", "--file-allocation=none", "--summary-interval=0",
                "--console-log-level=warn", "--auto-file-renaming=false", "--allow-overwrite=true",
            ],
            "aria2c": [
                "--min-split-size=1M", "--max-connection-per-server=16", "--split=16",
                "--max-concurrent-downloads=16", "--file-allocation=none", "--summary-interval=0",
                "--console-log-level=warn", "--auto-file-renaming=false", "--allow-overwrite=true",
            ],
        },
    }



# --- Free proxy pool ---------------------------------------------------------
# Everything from this deployment's IP is refused: YouTube answers with the bot
# check, Cloudflare-fronted mirrors answer 403, and the WARP tunnel cannot pass
# traffic (UDP is blocked in this sandbox). So borrow other addresses: fetch
# public proxy lists, prove which ones can actually reach YouTube, and cache the
# winner. No account, no card.
PROXY_LISTS = [
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
    "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http"
    "&timeout=5000&country=all&ssl=all&anonymity=all",
]
PROXY_CACHE_FILE = Path("/tmp/gn_proxy_winner.txt")
_proxy_state: dict = {"ts": 0.0, "candidates": [], "good": []}
_PROXY_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _fetch_text(url: str, timeout: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _PROXY_UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _proxy_candidates(force: bool = False) -> list:
    """Collect candidate proxies (http + socks5) as scheme://host:port."""
    if not force and _proxy_state["candidates"] and time.time() - _proxy_state["ts"] < 900:
        return _proxy_state["candidates"]

    from concurrent.futures import ThreadPoolExecutor
    raw: list = []

    def _one(url):
        try:
            return url, _fetch_text(url, timeout=7.0)
        except Exception:  # noqa: BLE001
            return url, ""

    with ThreadPoolExecutor(max_workers=5) as pool:
        for url, text in pool.map(_one, PROXY_LISTS):
            scheme = "socks5" if "socks5" in url else "http"
            for line in (text or "").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                if line.startswith(("http://", "https://", "socks", "socks5://")):
                    raw.append(line if "://" in line else f"{scheme}://{line}")
                    continue
                raw.append(f"{scheme}://{line}")

    seen, candidates = set(), []
    for entry in raw:
        entry = entry.replace("https://", "http://")
        if entry not in seen and len(entry) < 60:
            seen.add(entry)
            candidates.append(entry)
    _proxy_state.update({"ts": time.time(), "candidates": candidates[:400]})
    _log(f"proxies: {len(candidates)} candidates from {len(PROXY_LISTS)} lists")
    return _proxy_state["candidates"]


def _proxy_works(proxy: str, timeout: float = 7.0) -> bool:
    """Prove the proxy can reach YouTube (robots.txt is tiny and needs no auth)."""
    try:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        opener = urllib.request.build_opener(handler)
        req = urllib.request.Request("https://www.youtube.com/robots.txt",
                                     headers={"User-Agent": _PROXY_UA})
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(200)
            return resp.status == 200 and b"User-agent" in body
    except Exception:  # noqa: BLE001
        return False


def _good_proxies(need: int = 3, budget: float = 25.0) -> list:
    """Test candidates in parallel and return working proxies, fast ones first."""
    cached_winner = None
    try:
        if PROXY_CACHE_FILE.exists() and time.time() - PROXY_CACHE_FILE.stat().st_mtime < 900:
            cached_winner = PROXY_CACHE_FILE.read_text().strip() or None
    except Exception:  # noqa: BLE001
        cached_winner = None

    good = list(_proxy_state["good"])
    if cached_winner and cached_winner not in good and _proxy_works(cached_winner, timeout=5.0):
        good.insert(0, cached_winner)
    if len(good) >= need:
        return good[:need]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    candidates = [c for c in _proxy_candidates(force=not good) if c not in good][:180]
    if not candidates:
        return good[:need]
    deadline = time.time() + budget
    with ThreadPoolExecutor(max_workers=40) as pool:
        futures = {pool.submit(_proxy_works, c): c for c in candidates}
        for fut in as_completed(futures, timeout=budget):
            if fut.result():
                proxy = futures[fut]
                if proxy not in good:
                    good.append(proxy)
                    _log(f"proxies: working -> {proxy}")
                    try:
                        PROXY_CACHE_FILE.write_text(proxy)
                    except Exception:  # noqa: BLE001
                        pass
                if len(good) >= need or time.time() > deadline:
                    break
    _proxy_state["good"] = good
    return good[:need]


# --- YouTube mirrors (free, no cookies, no account) --------------------------
# YouTube flags this deployment's datacenter IP, and a PO token does not bypass
# IP-based login restrictions (bgutil's own README says so). Public Piped and
# Invidious instances do the extraction from their own addresses, so they return
# working streams without cookies.
YT_MIRRORS_PIPED = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://api.piped.yt",
    "https://pipedapi.leptons.xyz",
    "https://pipedapi.reallyaweso.me",
]
YT_MIRRORS_INVIDIOUS = [
    "https://inv.nadeko.net",
    "https://yewtu.be",
    "https://invidious.nerdvpn.de",
    "https://iv.melmac.space",
    "https://invidious.f5.si",
]
_mirror_cache: dict = {}


def _youtube_id(url: str) -> Optional[str]:
    m = re.search(r"(?:[?&]v=|/shorts/|youtu\.be/|/embed/|/live/|/v/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


def _http_json(url: str, timeout: float = 12.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _fmt_options(pairs) -> list:
    """pairs: (direct_url, height, has_audio, size_bytes) -> UI options."""
    seen, options = set(), []
    for direct, height, has_audio, size in pairs:
        if not direct or not height or height < 144 or height in seen:
            continue
        seen.add(height)
        label = f"MP4 {height}p"
        if height >= 2160:
            label = f"MP4 4K ({height}p)"
        elif height >= 1440:
            label = f"MP4 2K ({height}p)"
        elif height >= 1080:
            label = "MP4 1080p (Full HD)"
        elif height >= 720:
            label = "MP4 720p (HD)"
        size_str = ""
        if size:
            try:
                mb = float(size) / (1024 * 1024)
                size_str = f"{mb:.1f} MB" if mb >= 1 else f"{float(size) / 1024:.0f} KB"
            except Exception:
                size_str = ""
        options.append({
            "format_id": direct,  # /api/download streams direct URLs as-is
            "height": height,
            "quality": label,
            "ext": "mp4",
            "resolution": f"{height}p",
            "size": size_str,
            "has_audio": has_audio,
            "is_audio": False,
        })
    options.sort(key=lambda x: x["height"], reverse=True)
    return options


PIPED_REGISTRY = "https://piped-instances.kavin.rocks/"
INVIDIOUS_REGISTRY = "https://api.invidious.io/instances.json?sort_by=health"


def _discover_mirrors() -> list:
    """Read the public instance registries so we never depend on a stale list.

    Hardcoded instances rot quickly (live check: 403/410/502/timeouts), while the
    registries publish which ones are actually up.
    """
    cached = _mirror_cache.get("_registry")
    if cached and cached[0] > time.time():
        return cached[1]

    found: list = []
    try:
        data = _http_json(PIPED_REGISTRY, timeout=8.0)
        for item in (data if isinstance(data, list) else []):
            api = str(item.get("api_url") or "").rstrip("/")
            uptime = item.get("uptime_24h")
            if api.startswith("http") and (uptime is None or float(uptime) >= 70):
                found.append(("piped", api))
    except Exception as exc:  # noqa: BLE001
        _log(f"registry piped failed: {type(exc).__name__}")

    try:
        data = _http_json(INVIDIOUS_REGISTRY, timeout=8.0)
        for entry in (data if isinstance(data, list) else []):
            if not (isinstance(entry, list) and len(entry) == 2):
                continue
            _host, meta = entry
            if not isinstance(meta, dict) or not meta.get("api"):
                continue
            if meta.get("type") != "https" or meta.get("cors") is False:
                continue
            health = (meta.get("monitor") or {}).get("uptime")
            if health is not None and float(health) < 70:
                continue
            uri = str(meta.get("uri") or "").rstrip("/")
            if uri.startswith("http"):
                found.append(("invidious", uri))
    except Exception as exc:  # noqa: BLE001
        _log(f"registry invidious failed: {type(exc).__name__}")

    if found:
        _mirror_cache["_registry"] = (time.time() + 1800, found[:18])
        _log(f"registry: {len(found)} live instances")
        return found[:18]
    fallback = [("piped", b) for b in YT_MIRRORS_PIPED] + \
               [("invidious", b) for b in YT_MIRRORS_INVIDIOUS]
    return fallback


def _mirror_piped(base: str, vid: str) -> Optional[dict]:
    data = _http_json(f"{base}/streams/{vid}", timeout=7.0)
    streams = data.get("videoStreams") or []
    muxed = [x for x in streams if not x.get("videoOnly") and (x.get("height") or 0) >= 144]
    options = _fmt_options([(x.get("url"), int(x.get("height") or 0), True,
                             x.get("contentLength") or 0) for x in muxed])
    if not options:
        options = _fmt_options([(x.get("url"), int(x.get("height") or 0), False,
                                 x.get("contentLength") or 0)
                                for x in streams if (x.get("height") or 0) >= 144])
    if not options:
        return None
    return {"success": True, "title": data.get("title") or "Video",
            "thumbnail": data.get("thumbnailUrl"), "duration": "",
            "platform": "YouTube (mirror)", "options": options, "mirror": base}


def _mirror_invidious(base: str, vid: str) -> Optional[dict]:
    data = _http_json(f"{base}/api/v1/videos/{vid}", timeout=7.0)
    pairs = []
    for x in (data.get("formatStreams") or []):
        height = int(re.sub(r"[^0-9]", "", str(x.get("resolution") or "")) or 0)
        size_b = 0
        size = x.get("size")
        if isinstance(size, str) and "MiB" in size:
            try:
                size_b = float(size.replace("MiB", "").strip()) * 1024 * 1024
            except ValueError:
                size_b = 0
        pairs.append((x.get("url"), height, True, size_b))
    options = _fmt_options(pairs)
    if not options:
        return None
    return {"success": True, "title": data.get("title") or "Video",
            "thumbnail": (data.get("videoThumbnails") or [{}])[0].get("url"),
            "duration": "", "platform": "YouTube (mirror)", "options": options,
            "mirror": base}


# --- Cloudflare Worker relay (optional, free) --------------------------------
# Vercel's datacenter IPs are refused by YouTube, so a free Cloudflare Worker can
# lend its address instead: it asks YouTube for the player response and also
# serves the bytes (googlevideo URLs only work from the address that minted
# them). Set GN_RELAY_URL to the deployed worker to switch it on.
GN_RELAY = (os.getenv("GN_RELAY_URL") or "").strip().rstrip("/")


def _relay_enabled() -> bool:
    return bool(GN_RELAY)


def _relay_payload(format_id: str) -> tuple:
    """relay:<base64url(client|media url)> -> (client, media url)."""
    import base64
    raw = str(format_id).split(":", 1)[-1]
    pad = "=" * (-len(raw) % 4)
    try:
        text = base64.urlsafe_b64decode(raw + pad).decode("utf-8")
    except Exception:  # noqa: BLE001
        return (None, None)
    if "|" in text:
        client, media = text.split("|", 1)
        return (client, media)
    return (None, text)


def _relay_decode(format_id: str) -> Optional[str]:
    return _relay_payload(format_id)[1]


def _relay_client_of(format_id: str) -> Optional[str]:
    return _relay_payload(format_id)[0]


def _relay_info(url: str) -> Optional[dict]:
    """Ask the relay worker for formats. Returns a UI payload or None."""
    global _relay_reason
    _relay_reason = ""
    if not _relay_enabled():
        return None

    data = None
    for attempt in range(3):
        try:
            data = _http_json(f"{GN_RELAY}/info?u={quote(url, safe='')}", timeout=25)
        except Exception as exc:  # noqa: BLE001
            _log(f"relay: info attempt {attempt + 1} failed: {type(exc).__name__}: {str(exc)[:100]}")
            data = None
        if isinstance(data, dict) and data.get("ok"):
            break
        if isinstance(data, dict) and data.get("attempts"):
            statuses = {(a or {}).get("playability") for a in data["attempts"] if isinstance(a, dict)}
            if statuses and statuses <= {"ERROR", "UNPLAYABLE"}:
                _relay_reason = "unavailable"
                _log("relay: video unavailable")
                return None
        data = None
        time.sleep(0.4)

    if not data:
        _log("relay: info gave up")
        return None

    raw = list(data.get("formats") or [])
    # Video+audio first, then the tallest video-only rungs, audio-only last.
    raw.sort(key=lambda f: (0 if f.get("has_audio") and f.get("height") else
                            1 if f.get("height") else 2,
                            -(f.get("height") or 0)))
    options = []
    for f in raw:
        ext = f.get("ext") or "mp4"
        options.append({
            "format_id": f.get("format_id"),
            "height": f.get("height") or 0,
            "quality": f.get("label") or f.get("format_id"),
            "ext": ext,
            "has_audio": bool(f.get("has_audio")),
            "filesize": f.get("filesize"),
        })
    if not options:
        return None

    duration_str = ""
    seconds = int(float(data.get("duration") or 0))
    if seconds:
        m, sec = divmod(seconds, 60)
        h, m = divmod(m, 60)
        duration_str = f"{h:d}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"

    return {
        "success": True,
        "_client": data.get("client"),
        "title": data.get("title") or "Video",
        "thumbnail": data.get("thumbnail"),
        "duration": duration_str,
        "platform": "YouTube",
        "url": url,
        "options": options,
    }


def _relay_stream_url(media: str, client: Optional[str] = None) -> str:
    url = f"{GN_RELAY}/stream?u={quote(media, safe='')}"
    if client:
        url += f"&c={quote(client, safe='')}"
    return url


def _relay_failure(exc: Exception, body_text: Optional[str] = None) -> str:
    """Short, log-safe description of a relay failure (status + upstream body)."""
    code = getattr(exc, "code", None)
    reason = getattr(exc, "reason", None)
    text = str(reason or exc)[:120].replace("\n", " ")
    body = (body_text or "").strip()
    if not body:
        try:
            body = (exc.read() or b"")[:200].decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            body = ""
    body = body.replace("\n", " ")[:600]
    return f"{type(exc).__name__}{f' {code}' if code else ''}: {text}{f' | {body}' if body else ''}"


# googlevideo refuses adaptive downloads with 403 unless the request carries a
# Range header - and it refuses ranges much bigger than 10 MB too (verified live:
# bytes=0- -> 403, bytes=0-10485759 -> 206, bytes=0-64641075 -> 403). So every
# download is pulled as a chain of bounded windows.
# 2 MB is the largest Range googlevideo answers reliably for these URLs; asking
# for more just burns a full mint+retry cycle inside the Worker, so windows start
# small and only grow while they keep succeeding.
_RELAY_WINDOW = 1024 * 1024
_RELAY_WINDOW_STEPS = (1024 * 1024, 512 * 1024, 256 * 1024,
                       64 * 1024, 16 * 1024)
APP_REV = "pot-22"


_grab_state: dict = {"checked": 0.0, "ready": False}


def _relay_grab_ready() -> bool:
    """Does the deployed Worker offer /grab (mint + stream in one invocation)?"""
    if not _relay_enabled():
        return False
    if time.time() - (_grab_state.get("checked") or 0) < 300:
        return bool(_grab_state.get("ready"))
    ready = False
    try:
        data = _http_json(f"{GN_RELAY}/health", timeout=8)
        routes = (data or {}).get("routes") or []
        ready = "/grab" in routes
    except Exception as exc:  # noqa: BLE001
        _log(f"relay: health probe failed: {type(exc).__name__}")
    _grab_state.update({"checked": time.time(), "ready": ready})
    return ready


_yt_pot_cache: dict = {}
_yt_vd_cache: dict = {"at": 0.0, "vd": ""}
_yt_pot_note: str = ""


def _relay_visitor() -> str:
    """The visitor id the Worker will use, so the token can be bound to it.

    A GVS token is bound to a video id *and* a visitor/session identity; a token
    minted for one visitor is refused when the player request carries another.
    """
    if _yt_vd_cache["vd"] and _yt_vd_cache["at"] > time.time() - 1800:
        return _yt_vd_cache["vd"]
    for attempt in range(2):
        try:
            # _http_json carries a browser user agent: Cloudflare answers 403 to
            # the default "Python-urllib" one, which silently cost us every token.
            blob = _http_json(f"{GN_RELAY}/vd?t={int(time.time())}{attempt}", timeout=10) or {}
            # The Worker answers percent-encoded ("%3D%3D" for "=="), and the
            # token provider refuses an id in that shape - which is exactly how a
            # minted token silently became no token.
            vd = urllib.parse.unquote(str(blob.get("visitor") or ""))
        except Exception as exc:  # noqa: BLE001
            _log(f"vd: {type(exc).__name__}: {str(exc)[:120]}")
            vd = ""
        if vd:
            _yt_vd_cache.update({"at": time.time(), "vd": vd})
            return vd
    return str(_yt_vd_cache.get("vd") or "")


def _yt_pot(video_id: str) -> tuple:
    """Mint a PO token and return the visitor id that same token belongs to.

    The provider refuses `--visitor-data` ("Visitor data is deprecated") and
    answers a client-supplied content binding by minting its own visitor, and
    it reports that visitor back as `contentBinding`. So the pair that YouTube
    will accept is (poToken, contentBinding) from one single run - the Worker
    visitor from /vd is only a fallback when the provider reports none.
    """
    global _yt_pot_note
    if not video_id or _pot_mode() != "script" or not POT_SCRIPT_MAIN.exists():
        _yt_pot_note = f"skip: mode={_pot_mode() or 'none'}"
        return "", ""
    hit = _yt_pot_cache.get(video_id)
    if hit and hit[0] > time.time() and hit[1]:
        _yt_pot_note = "cached"
        return hit[1], hit[2]
    node = _js_runtime().get("path") or "node"
    env = dict(os.environ)
    env.setdefault("XDG_CACHE_HOME", "/tmp/gn_cache")
    # No -c and no -v: the provider generates the visitor itself and tells us
    # which one it used, which is the only way the pair stays consistent.
    cmd = [node, "build/generate_once.js"]
    token = ""
    visitor = ""
    try:
        proc = subprocess.run(cmd, cwd=str(POT_SCRIPT_HOME), capture_output=True,
                              text=True, timeout=90, env=env)
    except Exception as exc:  # noqa: BLE001
        _yt_pot_note = f"generation failed: {type(exc).__name__}: {str(exc)[:120]}"
        _log(f"pot: generation failed: {type(exc).__name__}: {str(exc)[:120]}")
        return "", _relay_visitor()
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            blob = json.loads(line) or {}
        except Exception:  # noqa: BLE001
            continue
        token = str(blob.get("poToken") or "")
        visitor = urllib.parse.unquote(str(blob.get("contentBinding") or ""))
        if token:
            break
    if token:
        visitor = visitor or _relay_visitor()
        _yt_pot_note = f"minted visitor={'yes' if visitor else 'no'}"
        if len(_yt_pot_cache) > 60:
            _yt_pot_cache.clear()
        _yt_pot_cache[video_id] = (time.time() + 1800, token, visitor)
        _log(f"pot: minted for {video_id} (visitor {'yes' if visitor else 'no'})")
        return token, visitor
    _yt_pot_note = f"no token (rc={proc.returncode}): {(proc.stderr or proc.stdout or '')[-160:]}"
    _log(f"pot: no token in output ({proc.returncode}): {(proc.stdout or '')[-120:]!r}")
    return "", _relay_visitor()


_relay_served: dict = {}
_YT_JOB: dict = {"state": "idle"}
_RELAY_LOOSE = False


def _relay_grab_url(video_url: str, media: str, client: Optional[str] = None,
                    kind: str = "video", height: int = 0) -> Optional[str]:
    """Turn a pick into a /grab call: the video id plus the rung's itag."""
    vid = _youtube_id(video_url or "") or ""
    if not vid or not media:
        return None
    try:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(media).query)
        itag = (query.get("itag") or [""])[0]
    except Exception:  # noqa: BLE001
        return None
    if not itag:
        return None
    url = f"{GN_RELAY}/grab?u={quote(vid, safe='')}"
    if not _RELAY_LOOSE:
        url += f"&itag={quote(itag, safe='')}"
    token, visitor = _yt_pot(vid)
    # A token is only useful to the clients that accept one, so let the Worker
    # lead with those instead of pinning the client that minted this pick.
    if client and not token:
        url += f"&c={quote(client, safe='')}"
    if kind:
        url += f"&kind={quote(kind, safe='')}"
    if height:
        url += f"&h={int(height)}"
    if token:
        url += f"&pot={quote(token, safe='')}"
        if visitor:
            url += f"&vd={quote(visitor, safe='')}"
    return url


def _relay_open(media: str, client: Optional[str] = None,
                byte_range: str = f"bytes=0-{_RELAY_WINDOW - 1}",
                video_url: str = "", kind: str = "video", height: int = 0):
    """Open a stream through the relay, preferring the one-shot /grab route.

    /stream replays a URL minted by an earlier request; /grab mints and streams
    inside the same invocation, which is what keeps googlevideo happy.
    """
    headers = {"User-Agent": "GrabNova/1.0", "Range": byte_range}
    target = None
    if _relay_grab_ready():
        target = _relay_grab_url(video_url, media, client, kind, height)
    if not target:
        target = _relay_stream_url(media, client)
    req = urllib.request.Request(target, headers=headers)
    return urllib.request.urlopen(req, timeout=120)


def _yt_refresh_pick(url: str, pick: dict) -> Optional[dict]:
    """Re-mint the info and hand back the same rung with a fresh, usable URL."""
    _YT_INFO_CACHE.pop(_youtube_id(url) or url, None)
    info = _yt_info(url)
    if not info:
        return None
    same = [f for f in (info.get("options") or [])
            if bool(f.get("has_audio")) == bool(pick.get("has_audio"))
            and (f.get("height") or 0) == (pick.get("height") or 0)
            and (f.get("ext") or "mp4") == (pick.get("ext") or "mp4")]
    if not same:
        return None
    size = pick.get("filesize") or 0
    same.sort(key=lambda f: abs((f.get("filesize") or 0) - size))
    return same[0]


def _relay_stream_windows(pick: dict, start: int = 0, total: Optional[int] = None,
                          refresh=None, video_url: str = ""):
    """Yield one stream as a sequence of Range windows, adaptively sized.

    googlevideo refuses a fetch per request, not per video: the same rung that
    answers 206 for one Range answers 403 for the next, and the tolerated Range
    size drifts. So every window is grabbed with the size that last worked, and
    a 403 simply means "ask for less" (or "the URL is burnt" - then the caller
    re-mints and starts over).
    """
    media = _relay_decode(pick["format_id"])
    client = _relay_client_of(pick["format_id"])
    known = int(total or pick.get("filesize") or 0)
    pos = max(0, int(start))
    step = 0
    streak = 0
    refreshes = 0
    while True:
        if known and pos >= known:
            return
        end = pos + _RELAY_WINDOW_STEPS[step] - 1
        if known:
            end = min(end, known - 1)
        try:
            resp = _relay_open(media, client, f"bytes={pos}-{end}", video_url,
                               "audio" if not pick.get("height") else "video",
                               int(pick.get("height") or 0))
        except urllib.error.HTTPError as exc:  # noqa: PERF203
            if exc.code in (403, 416) and step + 1 < len(_RELAY_WINDOW_STEPS):
                step += 1
                streak = 0
                continue
            # Even a tiny window is refused: this URL is burnt. Ask for a newly
            # minted one and continue from the same byte.
            fresh = refresh(pick) if (refresh and refreshes < 8) else None
            if fresh and fresh.get("format_id") != pick.get("format_id"):
                pick = fresh
                media = _relay_decode(pick["format_id"])
                client = _relay_client_of(pick["format_id"])
                if not known:
                    known = int(pick.get("filesize") or 0)
                step = 0
                streak = 0
                refreshes += 1
                continue
            raise
        got = 0
        try:
            # What the Worker actually served, so the bitrate/height/audio the
            # user was promised can be checked against the pick that was asked.
            global _relay_served
            _relay_served = {k: resp.headers.get(k) for k in
                             ("x-grabnova-itag", "x-grabnova-height",
                              "x-grabnova-audio", "x-grabnova-substitute", "x-grabnova-client")
                             if resp.headers.get(k)}
            match = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)",
                             resp.headers.get("Content-Range") or "")
            if match and match.group(3).isdigit():
                known = int(match.group(3))
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                got += len(chunk)
                yield chunk
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
        if not got:
            return
        pos += got
        streak += 1
        # Three clean windows in a row: try a bigger one again, so a stream that
        # had to shrink down to small windows still finishes quickly.
        if step and streak >= 3 and (not known or known - pos > _RELAY_WINDOW_STEPS[step - 1]):
            step -= 1
            streak = 0


def _relay_pick(info: dict, want: str) -> Optional[dict]:
    """want: 'audio' -> best audio-only, 'video' -> tallest video-only,
    'progressive' -> a stream that already has both."""
    formats = info.get("formats") or info.get("options") or []

    def meta(f):
        try:
            return json.loads(f.get("meta") or "{}")
        except Exception:  # noqa: BLE001
            return {}

    progressive = [f for f in formats if f.get("has_audio") and f.get("height")]
    audio_only = [f for f in formats if f.get("has_audio") and not f.get("height")]
    video_only = [f for f in formats if not f.get("has_audio") and f.get("height")]

    if want == "progressive":
        return (sorted(progressive, key=lambda f: -(f.get("height") or 0)) or [None])[0]
    if want == "audio":
        # The Worker lists the original track first and the auto-dubbed ones
        # after it; picking by size alone is how a video ends up in the wrong
        # language, so keep its order.
        return (audio_only or [None])[0]
    return (sorted(video_only, key=lambda f: -(f.get("height") or 0)) or [None])[0]


_relay_probe_cache: dict = {}
_relay_reason: str = ""


def _relay_ascii(name: str, ext: str) -> str:
    """Header-safe filename: browsers choke on emoji in Content-Disposition."""
    base = re.sub(r"[^A-Za-z0-9 ._-]+", "_", (name or "video")).strip(" ._") or "video"
    base = re.sub(r"_+", "_", base)[:80]
    return f"{base}.{ext}"


def _relay_probe(format_id: str) -> bool:
    """Ask for one byte through the relay before trusting a format."""
    cached = _relay_probe_cache.get(format_id)
    if cached is not None:
        return cached
    media = _relay_decode(format_id)
    ok = False
    if media:
        try:
            req = urllib.request.Request(
                _relay_stream_url(media, _relay_client_of(format_id)),
                headers={"Range": "bytes=0-1", "User-Agent": "GrabNova/probe"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                ok = resp.status in (200, 206) and bool(resp.read(2))
        except Exception:  # noqa: BLE001
            ok = False
    if len(_relay_probe_cache) > 400:
        _relay_probe_cache.clear()
    _relay_probe_cache[format_id] = ok
    return ok


def _relay_streamable(info: dict, want: str, limit: int = 4) -> Optional[dict]:
    """First candidate of this kind that provably streams."""
    formats = info.get("formats") or info.get("options") or []
    if want == "audio":
        pool = [f for f in formats if f.get("has_audio") and not f.get("height")]
        pool.sort(key=lambda f: -(f.get("filesize") or 0))
    elif want == "progressive":
        pool = [f for f in formats if f.get("has_audio") and f.get("height")]
        pool.sort(key=lambda f: -(f.get("height") or 0))
    else:
        pool = [f for f in formats if not f.get("has_audio") and f.get("height")]
        pool.sort(key=lambda f: -(f.get("height") or 0))

    for cand in pool[:limit]:
        if _relay_probe(cand["format_id"]):
            return cand
    for cand in pool[limit:limit * 2]:
        if _relay_probe(cand["format_id"]):
            return cand
    return None


# --- YouTube: one clean path -------------------------------------------------
# Everything below replaces the old "try yt-dlp, then mirrors, then proxies"
# pile. YouTube is only ever reached through the Worker relay, never from our
# own IP, because that IP is permanently bot-checked.
_YT_INFO_CACHE: dict = {}
_YT_INFO_TTL = 600
_YT_MUX_CACHE: dict = {}


def _size_str(num) -> str:
    if not num:
        return ""
    try:
        mb = float(num) / 1048576.0
    except Exception:  # noqa: BLE001
        return ""
    return f"{mb:.0f} MB" if mb >= 1 else f"{mb:.1f} MB"


def _disposition(filename: str) -> str:
    """ASCII fallback + RFC 5987 so the page gets the real name and extension."""
    fallback = re.sub(r"[^A-Za-z0-9 ._-]+", "_", filename) or "video.mp4"
    return (f'attachment; filename="{fallback}"; '
            f"filename*=UTF-8''{quote(filename, safe='')}")


def _probe_media(path: Path) -> dict:
    """What is actually inside the produced file: container streams + duration."""
    ff = get_ffmpeg_location()
    if not ff:
        return {"error": "no ffmpeg"}
    try:
        proc = subprocess.run([ff, "-hide_banner", "-i", str(path)],
                              capture_output=True, text=True, timeout=60)
        text = proc.stderr or ""
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    streams = re.findall(r"Stream #0:\d+.*?: (Video|Audio): ([A-Za-z0-9_]+)", text)
    duration = re.search(r"Duration: (\d+:\d+:\d+\.\d+)", text)
    try:
        size_mb = round(path.stat().st_size / 1048576.0, 2)
    except OSError:
        size_mb = None
    return {"streams": [f"{kind.lower()}:{codec}" for kind, codec in streams],
            "duration": duration.group(1) if duration else None,
            "size_mb": size_mb,
            "suffix": path.suffix}


def _sink_body(chunks, fh, budget: Optional[int]) -> tuple:
    """Write chunks to fh until `budget` bytes (None = everything); return (total, head)."""
    total, head = 0, b""
    while budget is None or total < budget:
        try:
            chunk = next(chunks)
        except StopIteration:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8", "replace")
        if not head:
            head = chunk[:2048]
        fh.write(chunk)
        total += len(chunk)
    return total, head


def _yt_info(url: str) -> Optional[dict]:
    """Relay formats for a YouTube URL, cached briefly (Worker calls are slowish)."""
    key = _youtube_id(url) or url
    hit = _YT_INFO_CACHE.get(key)
    if hit and time.time() - hit[0] < _YT_INFO_TTL:
        return hit[1]
    info = _relay_info(url)
    if info:
        if len(_YT_INFO_CACHE) > 200:
            _YT_INFO_CACHE.clear()
        _YT_INFO_CACHE[key] = (time.time(), info)
    return info


def _yt_best_mp4(info: dict, audio: Optional[dict], cap_mb: int = 150) -> Optional[dict]:
    """Tallest H.264 rung that still fits alongside the audio track."""
    pool = [f for f in (info.get("options") or [])
            if f.get("height") and (f.get("ext") or "") == "mp4"]
    for cand in sorted(pool, key=lambda f: -(f.get("height") or 0)):
        if _relay_fits(cand, audio, cap_mb):
            return cand
    return pool[0] if pool else None


def _yt_total(pick: dict, audio: Optional[dict]) -> int:
    """What the file will weigh: a video-only rung gets muxed with the audio."""
    size = int(pick.get("filesize") or 0)
    if pick.get("has_audio") or not pick.get("height"):
        return size
    return size + int((audio or {}).get("filesize") or 0)


def _yt_best_rung(info: dict, audio: Optional[dict] = None) -> Optional[dict]:
    """The one rung "best" means, so the label, the size and the download agree.

    "best" used to be re-decided at download time, so the page advertised a 23 MB
    1920p rung and the ladder handed back a 2 MB 1080p one.
    """
    audio = audio if audio is not None else _relay_pick(info, "audio")
    muxable = _yt_best_mp4(info, audio)
    progressive = _relay_pick(info, "progressive")
    if progressive and (not muxable
                        or (progressive.get("height") or 0) > (muxable.get("height") or 0)):
        return progressive
    return muxable or progressive


def _yt_options(info: dict) -> list:
    """What the page shows: the way savefrom does it - MP4 rungs + one audio."""
    formats = info.get("options") or []

    by_height: dict = {}
    for f in formats:
        height = f.get("height") or 0
        if not height:
            continue
        if (f.get("ext") or "") not in ("mp4", "webm"):
            continue
        # Prefer H.264/mp4 at the same height: it muxes cleanly into .mp4.
        better = (f.get("ext") == "mp4" and (by_height.get(height, {}).get("ext") != "mp4"))
        smaller = (f.get("ext") == by_height.get(height, {}).get("ext")
                   and (f.get("filesize") or 0) < (by_height.get(height, {}).get("filesize") or 10 ** 12))
        if height not in by_height or better or smaller:
            by_height[height] = f

    # Name every rung after the container the user will actually receive:
    # H.264 -> .mp4, VP9/AV1 -> .mkv (VP9 + AAC is not legal inside mp4).
    def _tag(ext: Optional[str]) -> str:
        return "MP4" if (ext or "mp4") == "mp4" else "MKV"

    audio_pick = _relay_pick(info, "audio")
    options = []
    if by_height:
        top = max(by_height)
        best = _yt_best_rung(info, audio_pick) or by_height[top]
        best_tag = _tag(best.get("ext"))
        options.append({
            "quality": f"{best_tag} Best · {best.get('height') or top}p"
                       + (" (with sound)" if best.get("has_audio") else ""),
            "size": _size_str(_yt_total(best, audio_pick)),
            "format_id": "best",
            "is_audio": False,
        })
        seen_labels = set()
        for height in sorted(by_height, reverse=True):
            f = by_height[height]
            muxed = "" if (f.get("has_audio") or not f.get("height")) else " + sound"
            label = f"{_tag(f.get('ext'))} {height}p{muxed}"
            if label in seen_labels:
                continue
            seen_labels.add(label)
            options.append({
                "quality": label,
                "size": _size_str(_yt_total(f, audio_pick)),
                "format_id": f.get("format_id"),
                "is_audio": False,
            })

    if audio_pick:
        audio = audio_pick
        ext = "mp3" if (audio.get("ext") == "mp3") else "m4a"
        options.append({
            "quality": f"{ext.upper()} Audio · best",
            "size": _size_str(audio.get("filesize")),
            "format_id": audio.get("format_id"),
            "is_audio": True,
        })
    return options


def _yt_payload(url: str, info: dict) -> dict:
    options = _yt_options(info)
    return {
        "success": True,
        "title": info.get("title") or "Video",
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration") or "",
        "platform": "YouTube",
        "url": url,
        "options": options,
    }


def _relay_fetch_temp(pick: dict, refresh=None, video_url: str = "",
                      suffix: str = ".bin") -> tuple:
    """Pull a whole stream into a temp file and check we really got all of it.

    A refused window used to end the pipe mid-file, so the browser saved a
    silently truncated video (23 MB advertised, 2.3 MB on disk). Downloading to
    a file first lets the size be verified before anything is served.
    """
    work = Path(tempfile.mkdtemp(prefix="gnfile-"))
    path = work / f"stream{suffix}"
    got = 0
    with open(path, "wb") as fh:
        for chunk in _relay_stream_windows(pick, refresh=refresh, video_url=video_url):
            fh.write(chunk)
            got += len(chunk)
    expected = int(pick.get("filesize") or 0)
    if expected and got < expected * 0.97:
        raise RuntimeError(f"short stream: {got} of {expected} bytes")
    if not got:
        raise RuntimeError("empty stream")
    return path, got


async def _relay_pipe(pick: dict, filename: str, request, media_type: str = "video/mp4",
                      primed: Optional[tuple] = None, refresh=None,
                      video_url: str = ""):
    """Same-origin byte pipe from the Worker, correct name + extension.

    The stream is pulled in bounded windows (see _RELAY_WINDOW) because a single
    large Range request is refused upstream. One window is read up front so a
    refused stream still becomes an honest JSON error, not a broken file.
    """
    start = 0
    match = re.match(r"bytes=(\d+)-", request.headers.get("range") or "")
    if match:
        start = int(match.group(1))

    ctype = "video/mp4" if media_type == "video/mp4" and (pick.get("ext") or "mp4") == "mp4" \
        else ("video/webm" if (pick.get("ext") or "") == "webm" else media_type)
    expected = int(pick.get("filesize") or 0)
    if not start and expected and expected <= 400 * 1024 * 1024:
        if primed:
            try:
                primed[1].close()
            except Exception:  # noqa: BLE001
                pass
        loop = asyncio.get_event_loop()
        try:
            path, got = await loop.run_in_executor(
                None, _relay_fetch_temp, pick, refresh, video_url,
                "." + (pick.get("ext") or "mp4"))
        except Exception as exc:  # noqa: BLE001
            detail = _relay_failure(exc)
            _log(f"yt: pipe download failed: {detail}")
            return JSONResponse({"success": False,
                                 "error": "YouTube cut this stream off - pick another quality.",
                                 "detail": detail}, status_code=502)
        _log(f"yt: served {got} bytes from a verified file")
        return FileResponse(str(path), media_type=ctype, filename=filename,
                            headers={"Content-Disposition": _disposition(filename),
                                     "Cache-Control": "no-store"})

    if primed:
        first, windows = primed
    else:
        windows = _relay_stream_windows(pick, start, pick.get("filesize"), refresh, video_url)
        loop = asyncio.get_event_loop()
        try:
            first = await loop.run_in_executor(None, next, windows)
        except StopIteration:
            return JSONResponse({"success": False, "error": "This stream is empty."},
                                status_code=502)
        except Exception as exc:  # noqa: BLE001
            detail = _relay_failure(exc)
            _log(f"yt: pipe failed: {detail}")
            return JSONResponse({"success": False,
                                 "error": "YouTube refused this stream - pick another quality.",
                                 "detail": detail},
                                status_code=502)

    headers = {"Content-Disposition": _disposition(filename), "Cache-Control": "no-store",
               "Accept-Ranges": "bytes"}

    def _pump():
        try:
            yield first
            for chunk in windows:
                yield chunk
        finally:
            try:
                windows.close()
            except Exception:  # noqa: BLE001
                pass

    return StreamingResponse(_pump(), media_type=ctype, headers=headers,
                             status_code=206 if start else 200)


_yt_mux_error: str = ""


def _yt_mux(info: dict, title: str, video: dict, audio: Optional[dict],
            refresh=None, video_url: str = "") -> Optional[Path]:
    """Mux a video+audio pair, and never trust a cache entry that is too small.

    A truncated download used to be muxed and cached, so every later attempt kept
    serving the short file (a 23 MB pick that stayed 2.3 MB forever).
    """
    key = f"{video.get('format_id')}|{(audio or {}).get('format_id')}"
    expected = int(video.get("filesize") or 0) + int((audio or {}).get("filesize") or 0)
    cached = _YT_MUX_CACHE.get(key)
    if cached and Path(cached).exists():
        size = Path(cached).stat().st_size
        if not expected or size >= expected * 0.9:
            return Path(cached)
        _log(f"relay: cached mux is short ({size} of ~{expected}), dropping it")
        _YT_MUX_CACHE.pop(key, None)
        try:
            Path(cached).unlink()
        except OSError:
            pass
    path = _relay_muxed_file(info, _relay_ascii(title, "mp4")[:-4], video, audio, refresh,
                             video_url)
    if path:
        size = path.stat().st_size
        if expected and size < expected * 0.9:
            _log(f"relay: mux is short ({size} of ~{expected}), not serving it")
            global _yt_mux_error
            _yt_mux_error = f"short mux: {size} of ~{expected} bytes"
            return None
        _YT_MUX_CACHE[key] = str(path)
    return path


def _yt_fallbacks(info: dict, audio: Optional[dict]) -> list:
    """Rungs to try when the first pick is too heavy: mp4 first, then anything small."""
    formats = info.get("options") or []
    out: list = []
    best = _yt_best_mp4(info, audio)
    if best:
        out.append(best)
    prog = _relay_pick(info, "progressive")
    if prog:
        out.append(prog)
    videos = [f for f in formats if f.get("height") and not f.get("has_audio")]
    # Walk down the quality ladder: a substitute must be the nearest lower rung,
    # never the smallest file on offer (that is how a 23 MB pick arrived as 2.3 MB).
    videos.sort(key=lambda f: (0 if (f.get("ext") == "mp4") else 1,
                               -(f.get("height") or 0)))
    for cand in videos:
        if _relay_fits(cand, audio):
            out.append(cand)
    seen, unique = set(), []
    for f in out:
        fid = f.get("format_id")
        if fid and fid not in seen:
            seen.add(fid)
            unique.append(f)
    return unique


def _yt_serve_muxed(path: Path, title: str) -> FileResponse:
    """Serve a muxed file with a name + media type that match its container."""
    suffix = (path.suffix.lstrip(".") or "mp4").lower()
    ctype = {"mp4": "video/mp4", "mkv": "video/x-matroska",
             "webm": "video/webm"}.get(suffix, "application/octet-stream")
    name = _relay_ascii(title, suffix)
    return FileResponse(str(path), media_type=ctype, filename=name,
                        headers={"Content-Disposition": _disposition(name)})


def _yt_candidates(info: dict, chosen: Optional[dict], audio: Optional[dict]) -> list:
    """Ordered (kind, pick) attempts: what the user asked for, then what fits."""
    out: list = []

    def _add(pick: Optional[dict]):
        if not pick or not pick.get("format_id"):
            return
        kind = "pipe" if (pick.get("has_audio") and pick.get("height")) else "mux"
        if all(p.get("format_id") != pick.get("format_id") for _, p in out):
            out.append((kind, pick))

    _add(chosen)
    for cand in _yt_fallbacks(info, audio):
        _add(cand)
    return out


async def _relay_prime(pick: dict, refresh=None, video_url: str = "") -> tuple:
    """Open a stream and read its first chunk: (chunk, generator) or (None, reason)."""
    gen = _relay_stream_windows(pick, refresh=refresh, video_url=video_url)
    loop = asyncio.get_event_loop()
    try:
        first = await loop.run_in_executor(None, next, gen)
        return first, gen
    except StopIteration:
        return None, "empty stream"
    except Exception as exc:  # noqa: BLE001
        detail = _relay_failure(exc)
        _log(f"yt: prime failed ({pick.get('quality')}): {detail}")
        return None, detail


def _relay_drop(gen) -> None:
    try:
        gen.close()
    except Exception:  # noqa: BLE001
        pass


async def _yt_download(url: str, format_id: str, is_audio: bool, title: str, request):
    """One entry point for every YouTube download the page can ask for.

    googlevideo binds a stream URL to the IP that minted it, while the relay mints
    them from whichever Cloudflare edge answers - so a rung that answers 206 for
    one request can answer 403 for the next. A refusal therefore means "get a
    fresh URL and try again", which is what this loop does: new info every round,
    a shorter ladder inside each round, and a candidate is only committed to once
    its first chunk has actually arrived.
    """
    loop = asyncio.get_event_loop()
    want = str(format_id or "best")
    # Every rung is protected now: "best" resolves to one concrete format, so a
    # smaller substitute is a decision to report, not a detail to hide.
    explicit = want not in ("", "None")
    started = time.time()
    errors: list = []
    unavailable = False
    mux_attempts = 0
    audio_note = ""

    for round_no in range(5):
        if round_no:
            _YT_INFO_CACHE.pop(_youtube_id(url) or url, None)
            await asyncio.sleep(0.4 * round_no)
        if time.time() - started > 230:
            break

        info = await loop.run_in_executor(None, _yt_info, url)
        if not info:
            unavailable = (_relay_reason == "unavailable")
            if unavailable:
                break
            continue

        def _refresh(pick: dict, _url: str = url) -> Optional[dict]:
            return _yt_refresh_pick(_url, pick)

        audio = _relay_pick(info, "audio")
        formats = info.get("options") or []

        if is_audio:
            if not audio:
                audio_note = "no audio"
                continue
            first, gen = await _relay_prime(audio, _refresh, url)
            if first is None:
                errors.append(gen)
                continue
            ext = "mp3" if (audio.get("ext") or "") == "mp3" else "m4a"
            ctype = "audio/mpeg" if ext == "mp3" else "audio/mp4"
            return await _relay_pipe(audio, _relay_ascii(title, ext), request, ctype,
                                     primed=(first, gen), refresh=_refresh, video_url=url)

        chosen = None
        if want not in ("", "best", "None"):
            chosen = next((f for f in formats if f.get("format_id") == want), None)
        if chosen is None:
            chosen = _yt_best_rung(info, audio)
        if chosen is None:
            return JSONResponse({"success": False, "error": "No downloadable format found."},
                                status_code=502)

        for kind, pick in _yt_candidates(info, chosen, audio):
            if time.time() - started > 250:
                break
            if explicit and pick.get("format_id") != chosen.get("format_id") and round_no < 2:
                # Give the quality the user actually picked two full rounds
                # before falling back to anything smaller.
                continue
            serve_title = title
            if pick.get("format_id") != chosen.get("format_id"):
                rung = pick.get("height") or 0
                # Say it in the name: a hyphen survives the ASCII scrub, and the
                # file itself then tells the user which rung they really got.
                serve_title = f"{title} - {rung}p" if rung else title
            if kind == "pipe":
                first, gen = await _relay_prime(pick, _refresh, url)
                if first is None:
                    errors.append(gen)
                    continue
                ext = pick.get("ext") or "mp4"
                ctype = "video/webm" if ext == "webm" else "video/mp4"
                return await _relay_pipe(pick, _relay_ascii(serve_title, ext), request, ctype,
                                         primed=(first, gen), refresh=_refresh, video_url=url)

            # Video-only rung: make sure both halves really stream before paying
            # for a full mux, or a burnt URL costs a 60 MB download for nothing.
            if mux_attempts >= 3:
                continue
            first, gen = await _relay_prime(pick, _refresh, url)
            if first is None:
                errors.append(gen)
                continue
            _relay_drop(gen)
            if audio:
                afirst, agen = await _relay_prime(audio, _refresh, url)
                if afirst is None:
                    errors.append(agen)
                    continue
                _relay_drop(agen)
            mux_attempts += 1
            muxed = await loop.run_in_executor(None, _yt_mux, info, serve_title, pick, audio,
                                               _refresh, url)
            if muxed:
                return _yt_serve_muxed(muxed, serve_title)
            errors.append(_yt_mux_error or "mux failed")

        if errors and time.time() - started < 200:
            # Nobody would serve the exact rung we asked for. Ask the Worker for
            # the best stream it can actually deliver for this kind instead of
            # failing the page outright.
            global _RELAY_LOOSE
            _RELAY_LOOSE = True
            try:
                first, gen = await _relay_prime(chosen, _refresh, url)
                if first is None:
                    errors.append(gen)
                elif chosen.get("has_audio"):
                    return await _relay_pipe(chosen, _relay_ascii(title, "mp4"), request,
                                             "video/mp4", primed=(first, gen),
                                             refresh=_refresh, video_url=url)
                else:
                    _relay_drop(gen)
                    muxed = await loop.run_in_executor(
                        None, _yt_mux, info, title, chosen, audio, _refresh, url)
                    if muxed:
                        return _yt_serve_muxed(muxed, title)
                    errors.append(_yt_mux_error or "mux failed (loose)")
            finally:
                _RELAY_LOOSE = False

    if unavailable:
        return JSONResponse(
            {"success": False,
             "error": "This YouTube video is unavailable (removed, private or region-locked)."},
            status_code=404)
    if audio_note:
        return JSONResponse({"success": False, "error": "No audio track available."},
                            status_code=502)
    return JSONResponse({"success": False,
                         "error": "YouTube is refusing this video from our server right now. "
                                  "Please tap Download again in a few seconds.",
                         "detail": "; ".join(errors[-3:])[:300]},
                        status_code=502)


_STREAM_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


async def _relay_stream_response(pick: dict, name: str, request,
                                 media_type: str = "application/octet-stream"):
    """Stream the Worker's bytes through our own origin.

    A 302 to workers.dev looks like an opaque redirect to the page's fetch(), which
    surfaced as "Please log in again", so keep the download same-origin and only
    take the filename from here (ASCII-safe, because the header is latin-1).
    """
    media = _relay_decode(pick["format_id"])
    filename = _relay_ascii(name, pick.get("ext") or "mp4")
    target = _relay_stream_url(media, _relay_client_of(pick["format_id"]))
    target += f"&name={quote(filename, safe='')}"

    def _open():
        req = urllib.request.Request(target, headers={"User-Agent": _STREAM_UA})
        rng = request.headers.get("range")
        if rng:
            req.add_header("Range", rng)
        return urllib.request.urlopen(req, timeout=120)

    loop = asyncio.get_event_loop()
    try:
        upstream = await loop.run_in_executor(None, _open)
    except Exception as exc:  # noqa: BLE001
        _log(f"relay: stream failed: {type(exc).__name__}: {str(exc)[:120]}")
        return JSONResponse({"success": False,
                             "error": "YouTube refused this stream - try another quality."},
                            status_code=502)

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    for key in ("Content-Range", "Accept-Ranges"):
        value = upstream.headers.get(key)
        if value:
            headers[key] = value
    headers.setdefault("Accept-Ranges", "bytes")
    # Content-Length is deliberately not forwarded: if the upstream connection
    # ends early a stale length makes the browser report a broken download.
    headers["X-GrabNova-Source"] = "relay"
    ctype = upstream.headers.get("Content-Type") or media_type

    def _pump():
        try:
            while True:
                chunk = upstream.read(262144)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                upstream.close()
            except Exception:  # noqa: BLE001
                pass

    return StreamingResponse(_pump(), media_type=ctype, headers=headers,
                             status_code=upstream.status)


def _relay_fits(pick: dict, audio: Optional[dict], cap_mb: int = 150) -> bool:
    total = (pick.get("filesize") or 0) + ((audio or {}).get("filesize") or 0)
    return 0 < total <= cap_mb * 1024 * 1024


def _relay_fittable_video(info: dict, audio: Optional[dict], cap_mb: int = 150) -> Optional[dict]:
    """Tallest video-only rung (mp4/H.264 first) whose size plus audio fits."""
    formats = info.get("options") or info.get("formats") or []
    pool = [f for f in formats if f.get("height") and not f.get("has_audio")]
    # H.264 in mp4 muxes cleanly; VP9 does not, so only use webm when nothing else fits.
    pool.sort(key=lambda f: (0 if (f.get("ext") == "mp4") else 1, -(f.get("height") or 0)))
    for cand in pool:
        if _relay_fits(cand, audio, cap_mb):
            return cand
    return None


def _relay_muxed_file(info: dict, safe_title: str, video: Optional[dict] = None,
                      audio: Optional[dict] = None, refresh=None,
                      video_url: str = "") -> Optional[Path]:
    """Download a video + audio pair through the relay and mux them to mp4."""
    ffmpeg = get_ffmpeg_location()
    video = video or _relay_pick(info, "video")
    audio = audio or _relay_pick(info, "audio")
    if not video or not audio:
        return None
    global _yt_mux_error
    _yt_mux_error = ""
    if (video.get("filesize") or 0) + (audio.get("filesize") or 0) > 150 * 1024 * 1024:
        _yt_mux_error = "too large to mux"
        _log("relay: too large to mux, will fall back")
        return None
    if not ffmpeg:
        _log("relay: no ffmpeg, cannot mux")
        return None

    work = Path(tempfile.mkdtemp(prefix="gnmux-"))
    vpath = work / "v.bin"
    apath = work / "a.bin"
    # VP9 in an mp4 container plays as green garbage in most players, so a webm
    # source is muxed into .mkv instead (VP9 + AAC is legal there).
    container = "mp4" if (video.get("ext") == "mp4") else "mkv"
    out = work / f"{safe_title}.{container}"
    try:
        for target, opt in ((vpath, video), (apath, audio)):
            want_bytes = int(opt.get("filesize") or 0)
            got = 0
            with open(target, "wb") as fh:
                for chunk in _relay_stream_windows(opt, refresh=refresh, video_url=video_url):
                    fh.write(chunk)
                    got += len(chunk)
            # A short stream muxes into a short file without any error, which is
            # how a 23 MB pick turned into a 2.3 MB download.
            if not got or (want_bytes and got < want_bytes * 0.97):
                _yt_mux_error = f"short stream: {got} of {want_bytes or '?'} bytes"
                _log(f"relay: {_yt_mux_error}")
                return None
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(vpath), "-i", str(apath),
               "-c", "copy", "-map", "0:v:0", "-map", "1:a:0"]
        if container == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(out))
        proc = subprocess.run(cmd, capture_output=True, timeout=240)
        if proc.returncode != 0 or not out.exists():
            _yt_mux_error = f"ffmpeg: {proc.stderr[:160]!r}"
            _log(f"relay: mux failed: {proc.stderr[:200]!r}")
            return None
        return out
    except Exception as exc:  # noqa: BLE001
        _yt_mux_error = _relay_failure(exc)
        _log(f"relay: mux error: {type(exc).__name__}: {str(exc)[:150]}")
        return None


def _extract_via_proxy(url: str, max_proxies: int = 3) -> Optional[dict]:
    """yt-dlp extraction through free proxies, since this IP is refused."""
    from yt_dlp import YoutubeDL
    proxies = _good_proxies(need=max_proxies)
    if not proxies:
        return None
    for proxy in proxies:
        try:
            opts = _base_ydl_opts()
            opts.update({"skip_download": True, "quiet": True, "no_warnings": True,
                         "noplaylist": True, "socket_timeout": 25, "retries": 1,
                         "proxy": proxy})
            opts.pop("cookiefile", None)  # never leak cookies to a stranger's proxy
            _set_player_clients(opts, ["android_vr"] if not _pot_mode() else ["web_safari"])
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if info and info.get("formats"):
                _log(f"proxy: extraction ok via {proxy}")
                info["_via_proxy"] = proxy
                return info
        except Exception as exc:  # noqa: BLE001
            _log(f"proxy: {proxy} failed: {type(exc).__name__}: {str(exc)[:120]}")
            try:
                _proxy_state["good"] = [p for p in _proxy_state["good"] if p != proxy]
            except Exception:  # noqa: BLE001
                pass
    return None


def _mirror_youtube_info(url: str) -> Optional[dict]:
    """Ask public Piped/Invidious instances for streams - all in parallel.

    YouTube flags this deployment's datacenter IP (a PO token does not bypass
    IP-based login restrictions), so the instances do the extraction from their
    own addresses. No cookies, no account, no card.
    """
    vid = _youtube_id(url)
    if not vid:
        return None
    cached = _mirror_cache.get(vid)
    if cached and cached[0] > time.time():
        return cached[1]

    from concurrent.futures import ThreadPoolExecutor, as_completed
    kinds = {"piped": _mirror_piped, "invidious": _mirror_invidious}
    jobs = [(base, kinds.get(kind, _mirror_piped)) for kind, base in _discover_mirrors()]
    for base in YT_MIRRORS_PIPED:
        jobs.append((base, _mirror_piped))
    for base in YT_MIRRORS_INVIDIOUS:
        jobs.append((base, _mirror_invidious))
    seen_bases, unique_jobs = set(), []
    for base, fn in jobs:
        if base not in seen_bases:
            seen_bases.add(base)
            unique_jobs.append((base, fn))
    jobs = unique_jobs
    errors: list = []

    def _call(job):
        base, fn = job
        try:
            return base, fn(base, vid), None
        except urllib.error.HTTPError as exc:  # noqa: BLE001
            return base, None, f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001
            return base, None, f"{type(exc).__name__}: {str(exc)[:60]}"

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_call, job) for job in jobs]
        for fut in as_completed(futures, timeout=20):
            base, info, err = fut.result()
            if info:
                info["url"] = url
                info["options"].append({"format_id": "bestaudio", "height": 0,
                                        "quality": "Audio MP3 (Best Quality)", "ext": "mp3",
                                        "resolution": "Audio Only", "size": "",
                                        "has_audio": True, "is_audio": True})
                _mirror_cache[vid] = (time.time() + 600, info)
                _log(f"mirror: served {vid} via {base}")
                return info
            errors.append(f"{base}: {err}")

    _log("mirror: all instances failed -> " + "; ".join(errors[:5]))
    _mirror_cache[vid] = (time.time() + 60, {"success": False, "errors": errors[:10]})
    return None


def get_video_info(url: str) -> dict:
    info = _extract_info_with_fallback(url)
    if not info:
        raise ValueError("Could not retrieve video information.")
    return _info_to_payload(info, url)


def _info_to_payload(info: dict, url: str) -> dict:
    """Turn raw yt-dlp info into the payload the UI renders."""
    if "entries" in info and info.get("entries"):
        entries = [e for e in info["entries"] if e]
        if not entries:
            raise ValueError("No downloadable entries found.")
        info = entries[0]

    title = info.get("title") or "Video"
    thumbnail = info.get("thumbnail")
    duration = info.get("duration")
    extractor = (info.get("extractor_key") or "Generic").replace("IE", "")
    extractor = re.sub(r"(?<=[a-z])([A-Z])", r" \1", extractor).strip()
    formats = info.get("formats") or []

    duration_str = ""
    if duration:
        try:
            total = int(float(duration))
            m, s = divmod(total, 60)
            h, m = divmod(m, 60)
            duration_str = f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
        except Exception:
            duration_str = ""

    options = []
    seen_heights = set()
    for f in formats:
        f_id = f.get("format_id")
        height = f.get("height")
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        filesize = f.get("filesize") or f.get("filesize_approx")
        size_str = ""
        if filesize:
            try:
                mb = float(filesize) / (1024 * 1024)
                size_str = f"{mb:.1f} MB" if mb >= 1 else f"{float(filesize) / 1024:.0f} KB"
            except Exception:
                size_str = ""

        if vcodec != "none" and height and height >= 144:
            quality_label = f"MP4 {height}p"
            if height >= 2160:
                quality_label = f"MP4 4K ({height}p)"
            elif height >= 1440:
                quality_label = f"MP4 2K ({height}p)"
            elif height >= 1080:
                quality_label = "MP4 1080p (Full HD)"
            elif height >= 720:
                quality_label = "MP4 720p (HD)"
            elif height >= 480:
                quality_label = "MP4 480p"
            elif height >= 360:
                quality_label = "MP4 360p"

            if height not in seen_heights:
                seen_heights.add(height)
                options.append({
                    "format_id": f_id,
                    "height": height,
                    "quality": quality_label,
                    "ext": "mp4",
                    "resolution": f"{f.get('width', '')}x{height}".strip("x"),
                    "size": size_str,
                    "has_audio": acodec != "none",
                    "is_audio": False,
                })

    options.sort(key=lambda x: x["height"], reverse=True)

    if not options:
        options.append({
            "format_id": "best", "height": 720, "quality": "MP4 Best Quality",
            "ext": "mp4", "resolution": "Default", "size": "", "has_audio": True, "is_audio": False,
        })

    options.append({
        "format_id": "bestaudio", "height": 0, "quality": "Audio MP3 (Best Quality)",
        "ext": "mp3", "resolution": "Audio Only", "size": "", "has_audio": True, "is_audio": True,
    })

    return {
        "success": True,
        "title": title,
        "thumbnail": thumbnail,
        "duration": duration_str,
        "platform": extractor,
        "url": url,
        "options": options,
    }


@app.middleware("http")
async def no_stale_cache(request, call_response):
    if request.url.path == "/api/yt-test":
        # A bare 500 tells us nothing when the only way to reach this deployment
        # is a smoke-test URL, so hand the crash back as JSON.
        try:
            response = await call_response(request)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "rev": APP_REV,
                                 "crash": f"{type(exc).__name__}: {str(exc)[:300]}",
                                 "trace": "".join(traceback.format_exception(exc))[-1500:]})
    else:
        response = await call_response(request)
    response.headers["Cache-Control"] = "no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    return response


@app.get("/", response_class=HTMLResponse)
async def index():
    index_path = TEMPLATES_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>GrabNova</h1><p>Template not found.</p>", status_code=500)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.post("/api/extract")
async def extract_api(request: Request, payload: ExtractReq):
    user, tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    url = (payload.url or "").strip()
    if not url:
        return JSONResponse({"success": False, "error": "Please enter a valid video link."}, status_code=400)
    if _relay_enabled() and _is_youtube_url(url):
        info = await asyncio.get_event_loop().run_in_executor(None, _yt_info, url)
        if not info:
            unavailable = _relay_reason == "unavailable"
            resp = JSONResponse(
                {"success": False,
                 "error": "This YouTube video is unavailable (removed, private or "
                          "region-locked)." if unavailable else
                          "YouTube relay is busy right now - please try again in a moment."},
                status_code=404 if unavailable else 502)
            if tokens:
                _set_auth_cookies(resp, tokens)
            return resp
        resp = JSONResponse(_yt_payload(url, info))
        if tokens:
            _set_auth_cookies(resp, tokens)
        return resp

    try:
        loop = asyncio.get_event_loop()
        info = await loop.run_in_executor(None, get_video_info, url)
        resp = JSONResponse(info)
        if tokens:
            _set_auth_cookies(resp, tokens)
        return resp
    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        msg = re.sub(r"^ERROR:\s*", "", msg)
        msg = msg.split("\n")[0][:400]
        low = msg.lower()
        bot = ("sign in to confirm" in low) or ("not a bot" in low) or ("use --cookies" in low)
        if _relay_enabled() and _is_youtube_url(url):
            # Relay first: the bot check is guaranteed for this IP, so don't pay
            # for a doomed yt-dlp attempt.
            try:
                relayed = await asyncio.get_event_loop().run_in_executor(None, _relay_info, url)
            except Exception:  # noqa: BLE001
                relayed = None
            if relayed:
                resp = JSONResponse(relayed)
                if tokens:
                    _set_auth_cookies(resp, tokens)
                return resp
            if _relay_reason == "unavailable":
                return JSONResponse(
                    {"success": False,
                     "error": "This YouTube video is unavailable (removed, private or "
                              "region-locked)."},
                    status_code=404,
                    headers={})
        if bot and _relay_enabled():
            try:
                relayed = await asyncio.get_event_loop().run_in_executor(None, _relay_info, url)
            except Exception:  # noqa: BLE001
                relayed = None
            if relayed:
                resp = JSONResponse(relayed)
                if tokens:
                    _set_auth_cookies(resp, tokens)
                return resp
        if bot:
            try:
                cached = None
                if PROXY_CACHE_FILE.exists() and time.time() - PROXY_CACHE_FILE.stat().st_mtime < 1800:
                    cached = PROXY_CACHE_FILE.read_text().strip() or None
            except Exception:  # noqa: BLE001
                cached = None
            if cached:
                try:
                    proxied = await asyncio.get_event_loop().run_in_executor(
                        None, _extract_via_proxy, url, 2)
                except Exception:  # noqa: BLE001
                    proxied = None
                if proxied:
                    try:
                        resp = JSONResponse(_info_to_payload(proxied, url))
                        if tokens:
                            _set_auth_cookies(resp, tokens)
                        return resp
                    except Exception:  # noqa: BLE001
                        pass
        if bot and _youtube_id(url):
            try:
                mirrored = await asyncio.get_event_loop().run_in_executor(
                    None, _mirror_youtube_info, url)
            except Exception:  # noqa: BLE001
                mirrored = None
            if mirrored:
                resp = JSONResponse(mirrored)
                if tokens:
                    _set_auth_cookies(resp, tokens)
                return resp
        if bot:
            msg = ("YouTube is asking for a bot-check from our servers right now. "
                   "Please try again in a minute - if it keeps happening, contact the site owner.")
        return JSONResponse({"success": False, "error": f"Could not fetch video: {msg}"}, status_code=400)
    except Exception as e:
        return JSONResponse({"success": False, "error": f"Failed to fetch video: {str(e)[:300]}"}, status_code=500)


@app.post("/grabnova.php")
async def grabnova_form_endpoint(request: Request, url_input: str = Form(..., alias="sf_url")):
    user, tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    url = (url_input or "").strip()
    if not url:
        return JSONResponse({"success": False, "error": "Please enter a video URL."}, status_code=400)
    try:
        loop = asyncio.get_event_loop()
        info = await loop.run_in_executor(None, get_video_info, url)
        return JSONResponse(info)
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)[:300]}, status_code=500)


@app.get("/api/download")
async def download_video(
    request: Request,
    url: str = Query(..., description="Video source URL"),
    format_id: Optional[str] = Query("best", description="yt-dlp format id or height"),
    is_audio: bool = Query(False, description="Convert to MP3 audio only"),
    title: Optional[str] = Query("video", description="Video title for download"),
):
    user, tokens = await _get_session_user(request)
    if not user:
        # Browser navigation (anchor click) -> redirect to login
        return RedirectResponse(url="/login?next=/", status_code=302)
    safe_title = sanitize_filename(title or "video")
    if _relay_enabled() and _is_youtube_url(url):
        return await _yt_download(url, str(format_id or "best"), bool(is_audio),
                                  title or "video", request)

    if format_id and str(format_id).startswith("http"):
        # mirror fallback handed us a ready stream URL - proxy it, no yt-dlp needed
        ext = "mp3" if is_audio else "mp4"

        def _proxy_stream():
            req = urllib.request.Request(str(format_id), headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                "Referer": "https://www.youtube.com/",
            })
            if request.headers.get("range"):
                req.add_header("Range", request.headers["range"])
            return urllib.request.urlopen(req, timeout=60)

        try:
            upstream = await asyncio.get_event_loop().run_in_executor(None, _proxy_stream)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"success": False, "error": f"Stream failed: {str(exc)[:200]}"},
                                status_code=502)
        headers = {"Content-Disposition": f'attachment; filename="{safe_title}.{ext}"'}
        for h in ("Content-Length", "Content-Range", "Accept-Ranges"):
            if upstream.headers.get(h):
                headers[h] = upstream.headers[h]
        headers.setdefault("Content-Type", "application/octet-stream")
        return StreamingResponse(upstream, media_type=headers.pop("Content-Type"),
                                 headers=headers)
    temp_dir = tempfile.mkdtemp(prefix="grabnova_")
    out_template = os.path.join(temp_dir, f"{safe_title}.%(ext)s")

    common = _base_ydl_opts()
    common["outtmpl"] = out_template

    if is_audio:
        ydl_opts = {
            **common,
            "format": "bestaudio/best",
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
            ],
        }
    else:
        if format_id and format_id != "best":
            fid = str(format_id)
            if fid.isdigit():
                fmt_str = f"{fid}+bestaudio/{fid}/bestvideo[height<={fid}]+bestaudio/best[height<={fid}]/best"
            else:
                fmt_str = f"{fid}+bestaudio/best/{fid}/best"
        else:
            fmt_str = "bestvideo+bestaudio/best"
        ydl_opts = {**common, "format": fmt_str, "merge_output_format": "mp4"}

    aria_opts = _aria2c_downloader_opts()
    ydl_opts_with_aria = {**ydl_opts, **aria_opts}

    loop = asyncio.get_event_loop()
    try:
        if aria_opts:
            try:
                await loop.run_in_executor(None, lambda: _download_with_fallback(url, ydl_opts_with_aria))
            except Exception:
                for f in os.listdir(temp_dir):
                    try:
                        os.remove(os.path.join(temp_dir, f))
                    except Exception:
                        pass
                await loop.run_in_executor(None, lambda: _download_with_fallback(url, ydl_opts))
        else:
            await loop.run_in_executor(None, lambda: _download_with_fallback(url, ydl_opts))
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        msg = re.sub(r"^ERROR:\s*", "", str(e)).split("\n")[0][:400]
        low = msg.lower()
        if ("sign in to confirm" in low) or ("not a bot" in low) or ("use --cookies" in low):
            msg = ("YouTube is asking for a bot-check from our servers right now. "
                   "Please try again in a minute - if it keeps happening, contact the site owner.")
        raise HTTPException(status_code=500, detail=f"Download failed: {msg}")
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Download failed: {str(e)[:300]}")

    created_files = [f for f in os.listdir(temp_dir) if os.path.isfile(os.path.join(temp_dir, f))]
    if not created_files:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail="Downloaded file could not be created.")

    created_files.sort(key=lambda f: os.path.getsize(os.path.join(temp_dir, f)), reverse=True)
    final_filepath = os.path.join(temp_dir, created_files[0])
    file_size = os.path.getsize(final_filepath)
    actual_filename = os.path.basename(final_filepath)

    async def iterfile():
        try:
            with open(final_filepath, "rb") as f:
                while True:
                    chunk = f.read(1024 * 256)
                    if not chunk:
                        break
                    yield chunk
        finally:
            try:
                shutil.rmtree(temp_dir, ignore_errors=True)
            except Exception:
                pass

    encoded_filename = quote(actual_filename)
    content_type = "audio/mpeg" if is_audio else "video/mp4"
    lower = actual_filename.lower()
    if lower.endswith(".webm"):
        content_type = "audio/webm" if is_audio else "video/webm"
    elif lower.endswith(".m4a"):
        content_type = "audio/mp4"
    elif lower.endswith(".mp3"):
        content_type = "audio/mpeg"
    elif lower.endswith(".mp4"):
        content_type = "video/mp4"
    elif lower.endswith(".mkv"):
        content_type = "video/x-matroska"

    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
        "Content-Length": str(file_size),
        "Accept-Ranges": "none",
    }
    return StreamingResponse(iterfile(), media_type=content_type, headers=headers)


@app.get("/api/health")
async def health():
    aria2c_version = get_aria2c_version()
    ytdlp_version = get_ytdlp_version()
    sites = get_supported_sites_count()
    cookie_lines, cookie_http_only = _cookie_line_stats(os.environ.get("GN_YT_COOKIES") or "")
    return {
        "status": "ok",
        "service": "GrabNova Downloader",
        "engine": {"ytdlp": ytdlp_version, "aria2c": aria2c_version},
        "ytdlp_version": ytdlp_version,
        "aria2c_version": aria2c_version,
        "aria2c_available": bool(aria2c_version),
        "supported_sites": sites,
        "extractors": sites,
        "mode": "yt-dlp + aria2c" if aria2c_version else "yt-dlp",
        "pot_provider": bool(POT_PROVIDER_URL),
        "pot_mode": _pot_mode() or None,
        "pot_script_ready": POT_SCRIPT_MAIN.exists(),
        "js_runtime": _js_runtime().get("version"),
        "warp_bundled": WARP_ZIP.exists(),
        "warp_proxy": next((v["proxy"] for v in _warp_states.values() if v.get("proxy")), None),
        "warp_modes": {m: (v.get("proxy") or v.get("error")) for m, v in _warp_states.items()},
        "proxy": bool(PROXY_URL),
        "relay": GN_RELAY or None,
        "cookies": {"lines": cookie_lines, "http_only": cookie_http_only},
    }


@app.get("/api/pot-test")
async def pot_test(request: Request):
    """Check that this deployment can reach the PO-token provider over HTTP."""
    user, _tokens = await _get_session_user(request)
    if not user:
        return _auth_json_error()
    mode = _pot_mode()
    if mode == "script":
        return {"ok": True, "configured": True, "mode": "script",
                "server_home": str(POT_SCRIPT_HOME),
                "js_runtime": _js_runtime(), "main_exists": POT_SCRIPT_MAIN.exists()}
    if not POT_PROVIDER_URL:
        return JSONResponse({"ok": False, "configured": False, "mode": None,
                             "js_runtime": _js_runtime(),
                             "pot_script_ready": POT_SCRIPT_MAIN.exists(),
                             "message": "No PO-token provider configured (set GN_POT_PROVIDER_URL "
                                        "or ship bin/bgutil-pot-server via fetch_bins.sh)."},
                            status_code=400)

    def _ping():
        req = urllib.request.Request(
            POT_PROVIDER_URL + "/ping", headers={"User-Agent": "GrabNova/3.0"}
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(500).decode("utf-8", "replace")

    try:
        status, body = await asyncio.get_event_loop().run_in_executor(None, _ping)
    except Exception as e:
        return JSONResponse({"ok": False, "configured": True, "url": POT_PROVIDER_URL,
                             "error": f"{type(e).__name__}: {str(e)[:300]}"}, status_code=502)
    return {"ok": 200 <= status < 300, "configured": True, "url": POT_PROVIDER_URL,
            "status": status, "body": body}


@app.get("/api/yt-test")
async def yt_test(url: str = Query(""), pot: int = Query(0),
                  verbose: int = Query(0), nocookies: int = Query(0),
                  client: str = Query(""), warp: str = Query(""), src: str = Query(""),
                  fmt: str = Query(""), audio: int = Query(0),
                  full: int = Query(0), pick: int = Query(0),
                  rg: str = Query(""), rng: str = Query(""),
                  cf: str = Query(""), norange: int = Query(0)):
    """Public, read-only smoke test: does this deployment still hit the bot check?

    Example: /api/yt-test?url=https://www.youtube.com/shorts/UfmcxX3R9Q0
    Metadata only (no download), YouTube URLs only.
    """
    if not url or not re.match(r"^https?://([a-z0-9-]+\.)*(youtube\.com|youtu\.be)/", url, re.I):
        return JSONResponse({"ok": False,
                             "error": "pass ?url=https://www.youtube.com/shorts/<id> (YouTube only)"},
                            status_code=400)
    started = time.time()
    payload = {"ok": False, "rev": APP_REV, "url": url,
               "pot_mode": _pot_mode() or None, "pot_note": _yt_pot_note,
               "js_runtime": _js_runtime().get("version")}
    if src == "proxylist":
        def _list():
            cands = _proxy_candidates(force=True)
            return {"candidates": len(cands), "sample": cands[:5]}
        payload["proxylist"] = await asyncio.get_event_loop().run_in_executor(None, _list)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src in ("proxycheck", "proxylog"):
        log_path = Path("/tmp/gn_proxycheck.json")
        if src == "proxylog" or (log_path.exists() and time.time() - log_path.stat().st_mtime < 600):
            try:
                payload["proxycheck_cached"] = json.loads(log_path.read_text())
                payload["elapsed"] = round(time.time() - started, 2)
                return payload
            except Exception:  # noqa: BLE001
                pass

        def _check():
            began = time.time()
            cands = _proxy_candidates(force=True)
            from concurrent.futures import ThreadPoolExecutor, as_completed
            working = []
            pool = ThreadPoolExecutor(max_workers=60)
            try:
                futs = {pool.submit(_proxy_works, c, 5.0): c for c in cands[:60]}
                for fut in as_completed(futs, timeout=9):
                    try:
                        ok = fut.result()
                    except Exception:  # noqa: BLE001
                        ok = False
                    if ok:
                        working.append(futs[fut])
                        if len(working) >= 3:
                            break
                    if time.time() - began > 12:
                        break
            except Exception:  # noqa: BLE001
                pass
            finally:
                pool.shutdown(wait=False)
            result = {"candidates": len(cands), "working": working[:5],
                      "working_count": len(working),
                      "seconds": round(time.time() - began, 1)}
            if working:
                _proxy_state["good"] = working
                try:
                    PROXY_CACHE_FILE.write_text(working[0])
                    log_path.write_text(json.dumps(result))
                except Exception:  # noqa: BLE001
                    pass
            return result
        payload["proxycheck"] = await asyncio.get_event_loop().run_in_executor(None, _check)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "relay":
        def _r():
            info = _relay_info(url)
            if not info:
                return {"ok": False, "relay": GN_RELAY or None}
            return {"ok": True, "title": info["title"], "options": info["options"][:6],
                    "options_count": len(info["options"])}
        payload["relay"] = await asyncio.get_event_loop().run_in_executor(None, _r)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "relaystream":
        def _rs():
            import traceback
            info = _relay_info(url)
            if not info:
                return {"ok": False, "error": "relay info failed"}
            idx = max(0, min(int(pick or 0), len(info["options"]) - 1))
            pick_opt = info["options"][idx]
            media = _relay_decode(pick_opt["format_id"])
            target = _relay_stream_url(media, _relay_client_of(pick_opt["format_id"]))
            req = urllib.request.Request(target, headers={"Range": rg or "bytes=0-2047",
                                                          "User-Agent": "GrabNova/test"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    blob = resp.read(2048)
                    return {"ok": bool(blob), "status": resp.status, "bytes": len(blob),
                            "pick": pick_opt.get("quality"),
                            "ctype": resp.headers.get("Content-Type"),
                            "range": resp.headers.get("Content-Range")}
            except Exception as exc:  # noqa: BLE001
                host = (re.sub(r"^https?://([^/]+).*", r"\1", target) or "")[:60]
                return {"ok": False, "pick": pick_opt.get("quality"),
                        "error": _relay_failure(exc), "host": host,
                        "range": req.get_header("Range"),
                        "ext": pick_opt.get("ext"),
                        "trace": traceback.format_exc()[-300:]}
            finally:
                pass
        payload["relaystream"] = await asyncio.get_event_loop().run_in_executor(None, _rs)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src in ("muxstart", "muxpoll"):
        # A whole 24 MB mux takes longer than a smoke-test URL may stay open, so
        # the download runs in the background and the next poll reports its size.
        # That is the only way to prove "advertised 23.8 MB" really arrives.
        if src == "muxpoll":
            # Vercel freezes the container between requests, so the worker thread
            # only advances while a request is open: hold this one for a moment.
            deadline = time.time() + 9
            while _YT_JOB.get("state") == "running" and time.time() < deadline:
                await asyncio.sleep(0.3)
            payload["job"] = dict(_YT_JOB)
            payload["ok"] = _YT_JOB.get("state") == "done"
            payload["elapsed"] = round(time.time() - started, 2)
            return payload
        if _YT_JOB.get("state") == "running":
            payload["job"] = dict(_YT_JOB)
            payload["ok"] = True
            payload["elapsed"] = round(time.time() - started, 2)
            return payload
        _YT_JOB.clear()
        _YT_JOB.update({"state": "running", "started": time.time(), "fmt": fmt or "best"})

        def _job() -> None:
            loop = asyncio.new_event_loop()
            try:
                class _R:
                    headers: dict = {}

                async def _go():
                    return await _yt_download(url, fmt or "best", bool(audio),
                                              "probe video", _R())

                resp = loop.run_until_complete(_go())
                if isinstance(resp, JSONResponse):
                    _YT_JOB.update({"state": "error",
                                    "body": resp.body.decode("utf-8", "replace")[:300]})
                else:
                    got = Path(str(getattr(resp, "path", "")))
                    _YT_JOB.update({
                        "state": "done",
                        "name": resp.headers.get("content-disposition"),
                        "bytes": got.stat().st_size if got.exists() else 0,
                        "mb": round((got.stat().st_size / 1048576), 2) if got.exists() else 0,
                        "served": dict(_relay_served),
                    })
            except Exception as exc:  # noqa: BLE001
                _YT_JOB.update({"state": "crash",
                                "error": f"{type(exc).__name__}: {str(exc)[:300]}"})
            finally:
                try:
                    loop.close()
                except Exception:  # noqa: BLE001
                    pass
                _YT_JOB["seconds"] = round(time.time() - _YT_JOB.get("started", time.time()), 1)

        threading.Thread(target=_job, daemon=True).start()
        payload["job"] = dict(_YT_JOB)
        payload["ok"] = True
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "fmt":
        # Compact view of what the app believes about each rung: the dropdown and
        # the download both read this, so a mismatch here is the whole bug.
        got = await asyncio.get_event_loop().run_in_executor(None, _yt_info, url)
        if not got:
            return {"ok": False, "rev": APP_REV, "error": "info failed"}
        audio_pick = _relay_pick(got, "audio")
        rows = []
        for f in (got.get("options") or []):
            rows.append({"q": f.get("quality"), "h": f.get("height"),
                         "ext": f.get("ext"), "mb": round((f.get("filesize") or 0) / 1048576, 2),
                         "total_mb": round(_yt_total(f, audio_pick) / 1048576, 2),
                         "audio": bool(f.get("has_audio"))})
        best = _yt_best_rung(got, audio_pick) or {}
        payload["info"] = {"client": got.get("_client"), "duration": got.get("duration"),
                           "audio_pick": (audio_pick or {}).get("quality"),
                           "best": {"q": best.get("quality"), "h": best.get("height"),
                                    "mb": round(_yt_total(best, audio_pick) / 1048576, 2)},
                           "rungs": rows}
        payload["ok"] = True
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "grab":
        # Raw look at the Worker's one-shot /grab route (mint + fetch together).
        def _gr():
            began = time.time()
            itag = (rg or "").strip()
            option = None
            if not itag:
                got = _yt_info(url)
                if not got:
                    return {"ok": False, "error": "reply info failed"}
                option = _relay_pick(got, "audio") if audio else _relay_pick(got, "video")
                decoded = _relay_decode(option["format_id"]) or ""
                itag = (urllib.parse.parse_qs(urllib.parse.urlsplit(decoded).query).get("itag") or [""])[0]
            vid = _youtube_id(url) or ""
            cname = client or ""
            if not cname and option:
                cname = _relay_client_of(option.get("format_id") or "") or ""
            token, visitor = _yt_pot(vid) if pot else ("", "")
            forced = (cf or "").upper()
            target = f"{GN_RELAY}/grab?u={quote(vid, safe='')}&itag={quote(itag, safe='')}"
            if token:
                target += f"&pot={quote(token, safe='')}"
                if visitor:
                    target += f"&vd={quote(visitor, safe='')}"
            if forced:
                target += f"&c={quote(forced, safe='')}"
            elif cname and not token:
                target += f"&c={quote(cname, safe='')}"
            probe_headers = {"User-Agent": _STREAM_UA}
            if not norange:
                probe_headers["Range"] = rng or "bytes=0-1048575"
            req = urllib.request.Request(target, headers=probe_headers)
            out = {"itag": itag, "client": cname, "pot": "yes" if token else "no",
                   "visitor": "yes" if visitor else "no",
                   "range_sent": probe_headers.get("Range"),
                   "grab_ready": _relay_grab_ready()}
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    blob = resp.read(262144)
                    out.update({"ok": True, "status": resp.status, "bytes": len(blob),
                                "ctype": resp.headers.get("Content-Type"),
                                "client": resp.headers.get("x-grabnova-client"),
                                "served_itag": resp.headers.get("x-grabnova-itag"),
                                "served_height": resp.headers.get("x-grabnova-height"),
                                "pot_url": resp.headers.get("x-grabnova-pot-url"),
                                "served_audio": resp.headers.get("x-grabnova-audio"),
                                "range": resp.headers.get("Content-Range")})
            except Exception as exc:  # noqa: BLE001
                raw = b""
                try:
                    raw = exc.read() or b""
                except Exception:  # noqa: BLE001
                    raw = b""
                out.update({"ok": False,
                            "error": _relay_failure(exc, raw.decode("utf-8", "replace"))})
                if raw[:1] == b"{":
                    try:
                        out["body"] = json.loads(raw.decode("utf-8", "replace"))
                    except Exception:  # noqa: BLE001
                        pass
            out["seconds"] = round(time.time() - began, 2)
            return out
        payload["grab"] = await asyncio.get_event_loop().run_in_executor(None, _gr)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "bytestream":
        # Read one whole window through the Worker: does it truncate or refuse?
        def _bs():
            info = _relay_info(url)
            if not info:
                return {"ok": False, "error": "relay info failed"}
            idx = max(0, min(int(pick or 0), len(info["options"]) - 1))
            option = info["options"][idx]
            total = 0
            try:
                with _relay_open(_relay_decode(option["format_id"]),
                                 _relay_client_of(option["format_id"]),
                                 rg or "bytes=0-1048575") as resp:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                return {"ok": True, "bytes": total, "pick": option.get("quality"),
                        "range": rg or "bytes=0-1048575"}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "bytes": total, "pick": option.get("quality"),
                        "error": _relay_failure(exc)}
        payload["bytestream"] = await asyncio.get_event_loop().run_in_executor(None, _bs)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "directfetch":
        # Can this box reach googlevideo itself (no Cloudflare in between)?
        def _df():
            info = _relay_info(url)
            if not info:
                return {"ok": False, "error": "relay info failed"}
            idx = max(0, min(int(pick or 0), len(info["options"]) - 1))
            option = info["options"][idx]
            target = _relay_decode(option["format_id"])
            client = _relay_client_of(option["format_id"])
            ua = _STREAM_UA
            if client:
                for line in ():
                    pass
            req = urllib.request.Request(target, headers={
                "User-Agent": ua, "Range": rg or "bytes=0-1048575",
                "Origin": "https://www.youtube.com", "Referer": "https://www.youtube.com/"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    blob = resp.read(262144)
                    return {"ok": True, "status": resp.status, "bytes": len(blob),
                            "pick": option.get("quality"),
                            "ctype": resp.headers.get("Content-Type"),
                            "range": resp.headers.get("Content-Range")}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "pick": option.get("quality"),
                        "error": _relay_failure(exc)}
        payload["directfetch"] = await asyncio.get_event_loop().run_in_executor(None, _df)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "windowstream":
        def _ws():
            info = _relay_info(url)
            if not info:
                return {"ok": False, "error": "relay info failed"}
            idx = max(0, min(int(pick or 0), len(info["options"]) - 1))
            option = info["options"][idx]
            ropt = rg or None
            gen = _relay_stream_windows(option) if not ropt else _relay_stream_windows(option)
            try:
                first = next(gen)
                return {"ok": True, "pick": option.get("quality"),
                        "ext": option.get("ext"), "first_chunk": len(first),
                        "head": first[:4].hex()}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "pick": option.get("quality"),
                        "error": _relay_failure(exc)}
        payload["windowstream"] = await asyncio.get_event_loop().run_in_executor(None, _ws)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "dl":
        # Runs the exact code path the page's Download button hits, then reports
        # what it produced (status, name, first bytes) instead of a file.
        class _Req:
            # A Range probe keeps the light check cheap; a full run must ask for
            # the whole body or upstream honours the range and stops at 1 KB.
            headers = {} if full else {"range": "bytes=0-1023"}

        def _run():
            loop = asyncio.new_event_loop()
            try:
                resp = loop.run_until_complete(
                    _yt_download(url, opts_fmt, bool(opts_audio), "test video", _Req()))
            finally:
                loop.close()
            return resp
        opts_fmt = fmt or "best"
        opts_audio = audio
        payload["request"] = {"fmt": opts_fmt, "audio": bool(opts_audio), "full": bool(full)}
        resp = await asyncio.get_event_loop().run_in_executor(None, _run)
        if isinstance(resp, JSONResponse):
            payload["dl"] = {"ok": False, "status": resp.status_code,
                             "body": resp.body.decode("utf-8", "replace")[:300]}
        else:
            body = b""
            budget = None if full else 2048
            blob: Optional[Path] = None
            drained = 0
            try:
                if hasattr(resp, "path"):
                    blob = Path(str(resp.path))
                    with open(blob, "rb") as fh:
                        body = fh.read(budget or 2048)
                    if full:
                        body = body or b"\0"
                else:
                    it = getattr(resp, "body_iterator", None)
                    if it is None:
                        raise RuntimeError("response has no body to read")
                    work = Path(tempfile.mkdtemp(prefix="gndl-"))
                    blob = work / "body.bin"
                    with open(blob, "wb") as fh:
                        if hasattr(it, "__anext__"):
                            while budget is None or drained < budget:
                                try:
                                    chunk = await it.__anext__()
                                except StopAsyncIteration:
                                    break
                                if isinstance(chunk, str):
                                    chunk = chunk.encode("utf-8", "replace")
                                if not body:
                                    body = chunk[:2048]
                                fh.write(chunk)
                                drained += len(chunk)
                        else:
                            drained, head = await asyncio.get_event_loop().run_in_executor(
                                None, _sink_body, it, fh, budget)
                            body = body or head
            except Exception as exc:  # noqa: BLE001
                payload["dl_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            headers = {k: v for k, v in dict(resp.headers).items()
                       if k.lower() in ("content-type", "content-disposition", "content-range")}
            payload["dl"] = {"ok": bool(body), "status": getattr(resp, "status_code", 200),
                             "bytes": len(body), "headers": headers,
                             "head": body[:8].hex()}
            if full:
                payload["dl"]["bytes"] = drained or len(body)
            if full and blob and blob.exists():
                payload["dl"]["file"] = _probe_media(blob)
                if hasattr(resp, "path"):
                    payload["dl"]["served_from"] = "mux-cache-file"
            if blob and not hasattr(resp, "path"):
                try:
                    shutil.rmtree(blob.parent, ignore_errors=True)
                except Exception:  # noqa: BLE001
                    pass
        payload["ok"] = bool((payload.get("dl") or {}).get("ok"))
        if _relay_served:
            payload["dl"]["served"] = dict(_relay_served)
        if _yt_mux_error:
            payload["mux_error"] = _yt_mux_error
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "extract":
        # The exact list the page's dropdown gets, without needing a POST.
        def _ex():
            info = _yt_info(url)
            if not info:
                return {"ok": False, "reason": _relay_reason or "relay failed"}
            return {"ok": True, "payload": _yt_payload(url, info)}
        payload["extract"] = await asyncio.get_event_loop().run_in_executor(None, _ex)
        payload["ok"] = bool((payload.get("extract") or {}).get("ok"))
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "relayresolve":
        def _rr():
            info = _relay_info(url)
            if not info:
                return {"ok": False, "reason": _relay_reason or "relay failed"}
            video = _relay_streamable(info, "video")
            audio = _relay_streamable(info, "audio")
            progressive = _relay_streamable(info, "progressive")
            audio_pick = _relay_pick(info, "audio")
            chosen = _relay_pick(info, "progressive") or _relay_pick(info, "video")
            fits = bool(chosen and _relay_fits(chosen, audio_pick))
            return {"ok": bool(video or progressive), "client": info.get("_client"),
                    "route": ("stream" if (progressive or (chosen and chosen.get("has_audio")))
                              else "mux-" + (chosen or {}).get("ext", "?")
                              if fits else "mux-fittable" if _relay_fittable_video(info, audio_pick)
                              else "video-only"),
                    "video": (video or {}).get("quality"),
                    "audio": (audio or {}).get("quality"),
                    "progressive": (progressive or {}).get("quality"),
                    "options": len(info["options"])}
        payload["relayresolve"] = await asyncio.get_event_loop().run_in_executor(None, _rr)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "proxy":
        def _proxied():
            info = _extract_via_proxy(url)
            if not info:
                return {"ok": False, "good_proxies": _proxy_state.get("good", [])[:5],
                        "candidates": len(_proxy_state.get("candidates") or [])}
            return {"ok": True, "via": info.get("_via_proxy"), "title": info.get("title"),
                    "formats": len(info.get("formats") or [])}
        payload["proxy_test"] = await asyncio.get_event_loop().run_in_executor(None, _proxied)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "registry":
        try:
            found = await asyncio.get_event_loop().run_in_executor(None, _discover_mirrors)
        except Exception as exc:  # noqa: BLE001
            found = []
            payload["registry_error"] = f"{type(exc).__name__}: {exc}"
        payload["registry"] = [f"{k}:{b}" for k, b in found][:18]
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if src == "mirror":
        try:
            mirrored = await asyncio.get_event_loop().run_in_executor(
                None, _mirror_youtube_info, url)
        except Exception as exc:  # noqa: BLE001
            mirrored = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
        if mirrored is None:
            cached_fail = _mirror_cache.get(_youtube_id(url) or "", (0, {}))[1]
            payload["mirror_errors"] = (cached_fail or {}).get("errors")
        payload["mirror"] = ({"ok": bool(mirrored), "via": (mirrored or {}).get("mirror"),
                              "title": (mirrored or {}).get("title"),
                              "options": [o["quality"] for o in (mirrored or {}).get("options", [])][:6]}
                             if mirrored else "all instances failed")
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if pot and src == "potlive":
        # The whole point of this probe: does the app's own token path work in
        # production? It is the one call /grab needs, nothing else.
        try:
            token, visitor = await asyncio.get_event_loop().run_in_executor(
                None, lambda: _yt_pot(_youtube_id(url) or ""))
        except Exception as exc:  # noqa: BLE001
            token, visitor = "", ""
            payload["pot_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        payload["pot"] = {
            "mode": _pot_mode() or None,
            "token_len": len(token or ""),
            "token_head": (token or "")[:24],
            "visitor": (visitor or "")[:40],
            "note": _yt_pot_note,
        }
        payload["ok"] = bool(token)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload
    if pot:
        help_flag = bool(help)
        # Run the bundled provider script directly so a failing runtime is
        # visible instead of being swallowed by yt-dlp.
        def _pot_probe() -> dict:
            node = _js_runtime().get("path") or "node"
            env = dict(os.environ)
            env.setdefault("XDG_CACHE_HOME", "/tmp/gn_cache")
            out: dict = {"node": node, "cwd": str(POT_SCRIPT_HOME)}
            if help_flag:
                try:
                    h = subprocess.run([node, "build/generate_once.js", "--help"], cwd=str(POT_SCRIPT_HOME),
                                       capture_output=True, text=True, timeout=60, env=env)
                    out["help"] = ((h.stdout or "") + (h.stderr or ""))[:2000]
                except Exception as exc:  # noqa: BLE001
                    out["help_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
                return out
            try:
                extra_args = (pa or "").split()
                binding = _youtube_id(url) or "grabnova-probe"
                if vd:
                    extra_args = ["-v", vd, *extra_args]
                out["args"] = ["-c", binding, *extra_args]
                proc = subprocess.run(
                    [node, "build/generate_once.js", "-c", binding, *extra_args],
                    cwd=str(POT_SCRIPT_HOME), capture_output=True, text=True,
                    timeout=120, env=env)
                out["returncode"] = proc.returncode
                out["stdout_tail"] = (proc.stdout or "")[-800:]
                out["stderr_tail"] = (proc.stderr or "")[-1200:]
            except Exception as exc:  # noqa: BLE001
                out["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            return out

        payload["pot_probe"] = await asyncio.get_event_loop().run_in_executor(None, _pot_probe)
        payload["elapsed"] = round(time.time() - started, 2)
        return payload

    lines: list = []

    class _Collector:
        def debug(self, msg):
            lines.append(str(msg))

        def info(self, msg):
            lines.append(str(msg))

        def warning(self, msg):
            lines.append("WARN " + str(msg))

        def error(self, msg):
            lines.append("ERR " + str(msg))

    def _run() -> dict:
        from yt_dlp import YoutubeDL
        opts = _base_ydl_opts()
        opts.update({"skip_download": True, "quiet": True, "no_warnings": True,
                     "noplaylist": True, "extract_flat": False})
        if verbose:
            opts.update({"quiet": False, "no_warnings": False, "verbose": True,
                         "logger": _Collector()})
        if nocookies:
            opts.pop("cookiefile", None)
        wanted = [c.strip() for c in client.split(",") if c.strip()] or (
            _client_fallbacks()[0] or [])
        _set_player_clients(opts, wanted)
        if warp:
            proxy = _warp_proxy(warp, timeout=75.0 if warp in ("scan", "cfon", "gool") else 30.0)
            payload["warp"] = proxy or _warp_states.get(warp, {}).get("error")
            if proxy:
                opts["proxy"] = proxy
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        formats = info.get("formats") or []
        return {"title": info.get("title"), "uploader": info.get("uploader"),
                "duration": info.get("duration"), "formats": len(formats),
                "format_ids": [f.get("format_id") for f in formats[:5]],
                "protocols": sorted({f.get("protocol") for f in formats if f.get("protocol")})[:5]}

    try:
        payload.update(await asyncio.get_event_loop().run_in_executor(None, _run))
        payload["ok"] = True
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        payload["error"] = msg[:600]
        payload["bot_check"] = "Sign in to confirm" in msg or "not a bot" in msg
    if verbose and lines:
        keep = ("pot", "bgutil", "token", "bot", "cookie", "client", "player",
                "ERROR", "WARN", "Traceback")
        picked = [ln for ln in lines if any(k.lower() in ln.lower() for k in keep)]
        payload["log"] = [ln[:300] for ln in picked[-40:]]
    payload["elapsed"] = round(time.time() - started, 2)
    return payload


@app.get("/api/sites")
async def sites():
    count = get_supported_sites_count()
    names = []
    try:
        for ie in yt_dlp.list_extractors()[:60]:
            name = getattr(ie, "IE_NAME", None)
            if name and name not in ("generic", "Generic"):
                names.append(name)
        seen = set()
        uniq = []
        for n in names:
            if n.lower() not in seen:
                seen.add(n.lower())
                uniq.append(n)
        names = uniq[:40]
    except Exception:
        names = []
    return {"supported_sites": count, "sample": names}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    host = os.environ.get("HOST", "0.0.0.0")
    print("=" * 60)
    print("  GrabNova - Video Downloader")
    print(f"  Engine: yt-dlp + aria2c")
    print(f"  yt-dlp: {get_ytdlp_version()}")
    print(f"  aria2c: {get_aria2c_version() or 'NOT FOUND'}")
    print(f"  Supported extractors: {get_supported_sites_count()}")
    print(f"  Listening on http://{host}:{port}")
    print("=" * 60)
    uvicorn.run("app:app", host=host, port=port, reload=False)
