from pathlib import Path
import re

def replace(path, old, new):
    p = Path(path)
    s = p.read_text()
    markers = {"templates/profile.html": "profile-avatar-picker", "templates/login.html": "google-continue-button", "static/js/auth.js": "pendingAvatarUrl", "static/js/main.js": "const photo = user.avatar_url"}
    if path in markers and markers[path] in s:
        return
    if old not in s:
        if new in s:
            return
        raise RuntimeError(f"profile patch target not found: {path}")
    p.write_text(s.replace(old, new, 1))

# Profile form fields and image picker.
replace('templates/profile.html', '''      <div class="profile-avatar" id="profile_avatar">G</div>
      <h2 class="auth-title" id="profile_username">@username</h2>
      <p class="auth-lead" id="profile_email">email@example.com</p>

      <div class="profile-field">
        <label>Bio</label>''', '''      <button type="button" class="profile-avatar-picker" id="profile_avatar_pick" aria-label="Change profile picture">
        <span class="profile-avatar" id="profile_avatar">G</span>
        <span class="avatar-edit-hint">Change photo</span>
      </button>
      <input id="profile_avatar_file" type="file" accept="image/*" hidden>
      <h2 class="auth-title" id="profile_username">@username</h2>
      <p class="auth-lead" id="profile_email">email@example.com</p>

      <div class="profile-field">
        <label for="profile_nickname">Nickname</label>
        <input id="profile_nickname" class="auth-input" type="text" maxlength="40" placeholder="Your display name" autocomplete="nickname">
      </div>
      <div class="profile-field">
        <label for="profile_username_input">Username</label>
        <div class="profile-handle-input"><span>@</span><input id="profile_username_input" class="auth-input" type="text" maxlength="24" placeholder="yourname" autocomplete="username"></div>
        <small class="profile-help">3–24 letters, numbers, dots, or underscores.</small>
      </div>

      <div class="profile-field">
        <label for="profile_bio">Bio</label>''')

# Replace the login page's secondary promo card with the Google sign-in CTA.
replace('templates/login.html', '''    <section class="auth-card auth-card-small">
      <p class="auth-alt">Get the app — save videos from 1,800+ sites.</p>
    </section>''', '''    <section class="auth-card auth-card-small google-cta-card">
      <p class="google-cta-kicker">QUICK & SECURE</p>
      <a class="google-continue-button" href="/auth/google" aria-label="Continue with Google">
        <svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.91c-.58 2.96-2.24 5.48-4.71 7.18l7.58 5.88c4.43-4.09 7.2-10.12 7.2-17.53z"/><path fill="#FBBC05" d="M10.54 28.59A14.4 14.4 0 0 1 9.75 24c0-1.59.27-3.13.76-4.59l-7.98-6.19A23.9 23.9 0 0 0 0 24c0 3.87.93 7.52 2.56 10.78l7.98-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.9-5.92l-7.58-5.88c-2.1 1.4-4.78 2.23-8.32 2.23-6.26 0-11.57-4.22-13.46-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>
        <span>Continue with Google</span>
      </a>
      <p class="google-cta-note">One secure sign-in for your GrabNova account</p>
    </section>''')

# Extend profile model and auth response.
replace('app_real.py', '''class ProfileReq(BaseModel):
    bio: Optional[str] = ""
    avatar_color: Optional[str] = None''', '''class ProfileReq(BaseModel):
    bio: Optional[str] = ""
    avatar_color: Optional[str] = None
    nickname: Optional[str] = None
    username: Optional[str] = None
    avatar_url: Optional[str] = None''')
replace('app_real.py', '''            "username": (prof or {}).get("username") or ((user.get("user_metadata") or {}).get("username")),
            "bio": (prof or {}).get("bio") or "",
            "avatar_color": (prof or {}).get("avatar_color") or "#00a859",''', '''            "username": (prof or {}).get("username") or ((user.get("user_metadata") or {}).get("username")),
            "nickname": ((user.get("user_metadata") or {}).get("nickname") or ""),
            "avatar_url": ((user.get("user_metadata") or {}).get("avatar_url") or ""),
            "bio": (prof or {}).get("bio") or "",
            "avatar_color": (prof or {}).get("avatar_color") or "#00a859",''')

# Add proper profile editing with unique handles and compact image data stored in auth metadata.
p = Path('app_real.py')
s = p.read_text()
pat = r'@app\.post\("/api/auth/update-profile"\)\nasync def auth_update_profile\(request: Request, payload: ProfileReq\):.*?(?=\n\n@app\.post\("/api/auth/session"\))'
rep = '''@app.post("/api/auth/update-profile")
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
        prof = await asyncio.get_event_loop().run_in_executor(None, _profile_get, uid)
        current = ((prof or {}).get("username") or meta.get("username") or "").strip().lower()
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
        status, _ = await asyncio.get_event_loop().run_in_executor(
            None, lambda: sb_request("PATCH", f"/rest/v1/profiles?id=eq.{quote(uid)}", updates, service=True)
        )
        if status not in (200, 204):
            return JSONResponse({"ok": False, "message": "Could not update profile. Try again."}, status_code=502)
    if payload.nickname is not None or payload.avatar_url is not None or payload.username is not None:
        status, _ = await asyncio.get_event_loop().run_in_executor(
            None, lambda: sb_request("PUT", f"/auth/v1/admin/users/{quote(uid)}", {"user_metadata": meta}, service=True)
        )
        if status != 200:
            return JSONResponse({"ok": False, "message": "Could not update account details. Try again."}, status_code=502)
    resp = JSONResponse({"ok": True, "username": meta.get("username"), "nickname": meta.get("nickname")})
    if tokens:
        _set_auth_cookies(resp, tokens)
    return resp'''
s, n = re.subn(pat, rep, s, count=1, flags=re.S)
assert n == 1, 'profile update route target missing'
p.write_text(s)

# Google OAuth entry point; provider credentials must be enabled in Supabase Auth first.
replace('app_real.py', '''@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_callback():''', '''@app.get("/auth/google")
async def auth_google():
    callback = "https://grabnova.vercel.app/auth/callback"
    target = f"{SUPABASE_URL}/auth/v1/authorize?provider=google&redirect_to={quote(callback, safe='')}"
    return RedirectResponse(url=target, status_code=302)


@app.get("/auth/callback", response_class=HTMLResponse)
async def auth_callback():''')

# Profile client-side: image picker, editable nickname/username, and persisted account hints.
p = Path('static/js/auth.js')
s = p.read_text()
replace('static/js/auth.js', '''  if ($("profile_card")) {
    let currentUser = null;
    (async () => {''', '''  if ($("profile_card")) {
    let currentUser = null;
    let pendingAvatarUrl = null;
    const avatarPick = $("profile_avatar_pick");
    const avatarFile = $("profile_avatar_file");
    if (avatarPick && avatarFile) avatarPick.addEventListener("click", () => avatarFile.click());
    if (avatarFile) avatarFile.addEventListener("change", () => {
      const file = avatarFile.files && avatarFile.files[0];
      if (!file) return;
      if (!file.type.startsWith("image/")) { showErr($("profile_error"), "Choose an image file."); return; }
      const image = new Image(); const reader = new FileReader();
      reader.onload = () => { image.onload = () => {
        const side = Math.min(image.width, image.height); const canvas = document.createElement("canvas");
        canvas.width = 256; canvas.height = 256; const ctx = canvas.getContext("2d");
        ctx.drawImage(image, (image.width-side)/2, (image.height-side)/2, side, side, 0, 0, 256, 256);
        pendingAvatarUrl = canvas.toDataURL("image/jpeg", .78);
        const av = $("profile_avatar"); av.textContent = ""; av.style.backgroundImage = `url("${pendingAvatarUrl}")`;
        av.style.backgroundSize = "cover"; av.style.backgroundPosition = "center"; showErr($("profile_error"), "");
      }; image.src = reader.result; };
      reader.readAsDataURL(file);
    });
    (async () => {''')
replace('static/js/auth.js', '''      currentUser = d.user || {};
      $("profile_username").textContent = "@" + (currentUser.username || "user");
      $("profile_email").textContent = currentUser.email || "";
      $("profile_bio").value = currentUser.bio || "";
      const initial = (currentUser.username || "G").charAt(0).toUpperCase();
      const av = $("profile_avatar");
      av.textContent = initial;
      av.style.background = currentUser.avatar_color || "#00a859";''', '''      currentUser = d.user || {};
      $("profile_username").textContent = "@" + (currentUser.username || "user");
      $("profile_email").textContent = currentUser.email || "";
      $("profile_bio").value = currentUser.bio || "";
      $("profile_nickname").value = currentUser.nickname || "";
      $("profile_username_input").value = currentUser.username || "";
      const initial = (currentUser.nickname || currentUser.username || "G").charAt(0).toUpperCase();
      const av = $("profile_avatar");
      av.textContent = initial;
      av.style.background = currentUser.avatar_color || "#00a859";
      if (currentUser.avatar_url) { av.textContent = ""; av.style.backgroundImage = `url("${currentUser.avatar_url}")`; av.style.backgroundSize = "cover"; av.style.backgroundPosition = "center"; }''')
replace('static/js/auth.js', '''      const r = await api("/api/auth/update-profile", {
        bio: $("profile_bio").value,
        avatar_color: activeSwatch ? activeSwatch.dataset.color : null,
      });''', '''      const r = await api("/api/auth/update-profile", {
        bio: $("profile_bio").value,
        nickname: $("profile_nickname").value.trim(),
        username: $("profile_username_input").value.trim().toLowerCase(),
        avatar_color: activeSwatch ? activeSwatch.dataset.color : null,
        avatar_url: pendingAvatarUrl,
      });''')
replace('static/js/auth.js', '''      if (!r.ok) return showErr(err, r.data.message || "Could not save.");
      const info = $("profile_info");''', '''      if (!r.ok) return showErr(err, r.data.message || "Could not save.");
      currentUser = { ...(currentUser || {}), nickname: $("profile_nickname").value.trim(), username: $("profile_username_input").value.trim().toLowerCase(), avatar_url: pendingAvatarUrl || (currentUser || {}).avatar_url };
      $("profile_username").textContent = "@" + currentUser.username;
      try { localStorage.setItem("gn_account_hint", JSON.stringify({username: currentUser.username, nickname: currentUser.nickname, avatar_url: currentUser.avatar_url, avatar_color: activeSwatch ? activeSwatch.dataset.color : null})); } catch (e) {}
      const info = $("profile_info");''')
p.write_text(s)

# Avatar-only account control; preserve the profile link and render a saved photo when present.
replace('static/js/main.js', '''    if (authAvatar) {
      authAvatar.textContent = (user.username || "G").charAt(0).toUpperCase();
      authAvatar.style.background = user.avatar_color || "#00a859";
    }''', '''    if (authAvatar) {
      const photo = user.avatar_url || "";
      authAvatar.textContent = photo ? "" : (user.nickname || user.username || "G").charAt(0).toUpperCase();
      authAvatar.style.backgroundColor = user.avatar_color || "#00a859";
      authAvatar.style.backgroundImage = photo ? `url("${photo}")` : "none";
      authAvatar.style.backgroundSize = "cover";
      authAvatar.style.backgroundPosition = "center";
    }''')
replace('static/js/main.js', 'localStorage.setItem("gn_account_hint", JSON.stringify({username: window.GN_USER.username, avatar_color: window.GN_USER.avatar_color}));', 'localStorage.setItem("gn_account_hint", JSON.stringify({username: window.GN_USER.username, nickname: window.GN_USER.nickname, avatar_color: window.GN_USER.avatar_color, avatar_url: window.GN_USER.avatar_url}));')

# Google CTA, avatar-only nav, and polished profile editor styles.
Path('static/css/style.css').open('a').write('''
/* GN_GOOGLE_CONTINUE_CTA_V1 */
.google-cta-card{width:100%;max-width:430px;text-align:left;border-color:rgba(85,242,161,.22)}.google-cta-kicker{margin:0 0 12px;color:#8fa79a;font-size:10px;font-weight:800;letter-spacing:.18em}.google-continue-button{display:flex;align-items:center;justify-content:center;gap:12px;width:100%;min-height:54px;padding:12px 18px;border:1px solid rgba(255,255,255,.15);border-radius:14px;background:rgba(255,255,255,.96);color:#18211d;font-size:15px;font-weight:750;box-shadow:0 10px 28px rgba(0,0,0,.2);transition:transform .18s ease,box-shadow .18s ease,background .18s ease}.google-continue-button:hover{background:#fff;color:#111a15;transform:translateY(-1px);box-shadow:0 14px 32px rgba(0,0,0,.3)}.google-continue-button svg{width:20px;height:20px;flex:0 0 20px}.google-cta-note{margin:12px 0 0;text-align:center;color:#82958c;font-size:12px}
.user-chip{width:48px;height:48px;justify-content:center;padding:4px;border-radius:50%}.user-chip #user_chip_name,.user-chip::after{display:none!important}.user-chip-avatar{width:38px;height:38px;flex:0 0 38px}
.profile-avatar-picker{display:flex;flex-direction:column;align-items:center;gap:8px;margin:6px auto 14px;padding:0;border:0;background:transparent;cursor:pointer;color:#9eb1a8}.profile-avatar-picker .profile-avatar{display:flex;align-items:center;justify-content:center;overflow:hidden;width:86px;height:86px;margin:0;border-radius:50%;background-size:cover;background-position:center;font-size:30px;transition:transform .2s ease,box-shadow .2s ease}.profile-avatar-picker:hover .profile-avatar{transform:scale(1.04);box-shadow:0 0 0 7px rgba(85,242,161,.12),0 0 34px rgba(31,231,130,.32)}.avatar-edit-hint{font-size:12px;font-weight:700;color:#55f2a1}.profile-handle-input{display:flex;align-items:center;gap:8px;padding:0 13px;background:rgba(5,13,10,.7);border:1px solid rgba(178,222,201,.16);border-radius:12px;color:#55f2a1}.profile-handle-input>span{font-weight:800}.profile-handle-input .auth-input{min-width:0;padding:12px 0;border:0;background:transparent;box-shadow:none}.profile-handle-input .auth-input:focus{border:0;box-shadow:none}.profile-help{display:block;margin-top:7px;color:#81948b;font-size:11px}
@media(max-width:520px){.google-cta-card{padding:18px 20px}.user-chip{width:44px;height:44px}.user-chip-avatar{width:34px;height:34px;flex-basis:34px}}
''')
