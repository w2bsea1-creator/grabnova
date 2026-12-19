from pathlib import Path
p = Path('app.py')
s = p.read_text()
# Add passwordless email login endpoints before existing password login endpoint.
anchor = '@app.post("/api/auth/login")\nasync def auth_login(payload: LoginReq):'
assert anchor in s
addition = '''@app.post("/api/auth/login-code")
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


'''
s = s.replace(anchor, addition + anchor, 1)
p.write_text(s)

# Persist a fast, display-only cached account chip; server remains authoritative.
p = Path('static/js/main.js')
s = p.read_text()
old = '''  window.GN_USER = null;
  (async () => {
    try {
      const r = await fetch("/api/auth/me");
      if (r.ok) {
        const d = await r.json();
        window.GN_USER = d.user || null;
        const login = document.getElementById("btn_login");
        const signup = document.getElementById("btn_signup");
        const chip = document.getElementById("user_chip");
        if (window.GN_USER && chip) {
          if (login) login.style.display = "none";
          if (signup) signup.style.display = "none";
          chip.style.display = "flex";
          const nameEl = document.getElementById("user_chip_name");
          const avEl = document.getElementById("user_chip_avatar");
          if (nameEl) nameEl.textContent = "@" + (window.GN_USER.username || "profile");
          if (avEl) {
            avEl.textContent = (window.GN_USER.username || "G").charAt(0).toUpperCase();
            avEl.style.background = window.GN_USER.avatar_color || "#00a859";
          }
        }
      }
    } catch (e) {}
  })();'''
new = '''  window.GN_USER = null;
  const authLogin = document.getElementById("btn_login");
  const authSignup = document.getElementById("btn_signup");
  const authChip = document.getElementById("user_chip");
  const authName = document.getElementById("user_chip_name");
  const authAvatar = document.getElementById("user_chip_avatar");
  function paintUser(user) {
    if (!user || !authChip) return;
    authChip.style.display = "flex";
    if (authLogin) authLogin.style.display = "none";
    if (authSignup) authSignup.style.display = "none";
    if (authName) authName.textContent = "@" + (user.username || "profile");
    if (authAvatar) {
      authAvatar.textContent = (user.username || "G").charAt(0).toUpperCase();
      authAvatar.style.background = user.avatar_color || "#00a859";
    }
  }
  // Cached username is only for instant display; every protected request still validates server cookies.
  try { const cached = JSON.parse(localStorage.getItem("gn_account_hint") || "null"); if (cached) paintUser(cached); } catch (e) {}
  (async () => {
    try {
      const r = await fetch("/api/auth/me", { cache: "no-store" });
      if (r.ok) {
        const d = await r.json();
        window.GN_USER = d.user || null;
        if (window.GN_USER) {
          paintUser(window.GN_USER);
          localStorage.setItem("gn_account_hint", JSON.stringify({username: window.GN_USER.username, avatar_color: window.GN_USER.avatar_color}));
        }
      } else {
        localStorage.removeItem("gn_account_hint");
        if (authChip) authChip.style.display = "none";
        if (authLogin) authLogin.style.display = "";
        if (authSignup) authSignup.style.display = "";
      }
    } catch (e) {}
  })();'''
assert old in s
p.write_text(s.replace(old, new, 1))

# Switch existing login page to email-code sign-in, retaining same visual style.
p = Path('templates/login.html')
s = p.read_text()
old = '''      <form id="login_form" class="auth-form" autocomplete="on">
        <input id="login_identifier" class="auth-input" type="text" placeholder="Username or email" autocomplete="username" required>
        <input id="login_password" class="auth-input" type="password" placeholder="Password" autocomplete="current-password" required>
        <button id="login_btn" class="auth-btn" type="submit">Log In</button>
        <div id="login_error" class="auth-error"></div>
      </form>'''
new = '''      <form id="login_form" class="auth-form" autocomplete="on">
        <input id="login_identifier" class="auth-input" type="email" placeholder="Email address" autocomplete="email" required>
        <div id="login_code_wrap" style="display:none">
          <input id="login_code" class="auth-input code-input" type="text" inputmode="numeric" autocomplete="one-time-code" placeholder="Email verification code" maxlength="12">
        </div>
        <button id="login_btn" class="auth-btn" type="submit">Send sign-in code</button>
        <div id="login_error" class="auth-error"></div>
        <div id="login_info" class="auth-info"></div>
      </form>'''
assert old in s
p.write_text(s.replace(old, new, 1))

# Replace login handler; keep URLs and page layout unchanged.
p = Path('static/js/auth.js')
s = p.read_text()
start = s.index('  // ---------- LOGIN ----------')
end = s.index('  // ---------- SIGNUP ----------', start)
block = '''  // ---------- PASSWORDLESS LOGIN ----------
  if ($("login_form")) {
    let codeSent = false;
    $("login_form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("login_error"), info = $("login_info"), btn = $("login_btn");
      showErr(err, "");
      if (!codeSent) {
        btnLoading(btn, true, "Sending code...");
        const r = await api("/api/auth/login-code", { email: $("login_identifier").value.trim() });
        btnLoading(btn, false);
        if (!r.ok) return showErr(err, r.data.message || "Could not send sign-in code.");
        codeSent = true;
        $("login_code_wrap").style.display = "block";
        $("login_identifier").readOnly = true;
        btn.textContent = "Verify & Log In";
        if (info) info.textContent = "Code sent. Enter it to continue.";
        $("login_code").focus();
        return;
      }
      btnLoading(btn, true, "Verifying...");
      const r = await api("/api/auth/login-verify", {
        email: $("login_identifier").value.trim(), code: $("login_code").value.trim()
      });
      btnLoading(btn, false);
      if (!r.ok) return showErr(err, r.data.message || "Invalid or expired code.");
      try { localStorage.setItem("gn_account_hint", JSON.stringify({username: r.data.username || "profile"})); } catch (e) {}
      location.replace(new URLSearchParams(location.search).get("next") || "/");
    });
  }

'''
s = s[:start] + block + s[end:]
# After successful signup verification, account is authenticated and should go straight home.
s = s.replace('''      if (r.data.needs_password) {
        location.href = "/setup";
      } else {
        location.href = "/";
      }''','''      try { localStorage.setItem("gn_account_hint", JSON.stringify({username: r.data.username || sessionStorage.getItem("gn_signup_username") || "profile"})); } catch (e) {}
      location.replace("/");''',1)
# Setup success info doesn't matter but also persist hint after success.
s = s.replace('''      if (!r.ok) return showErr(err, r.data.message || "Could not save password.");
      location.href = "/";''','''      if (!r.ok) return showErr(err, r.data.message || "Could not save password.");
      location.replace("/");''',1)
p.write_text(s)
print('Passwordless signup/login and instant cached account display patched')
