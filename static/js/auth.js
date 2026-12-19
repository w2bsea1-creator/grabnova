// GrabNova Auth (Instagram-style login system)
(function () {
  function $(id) { return document.getElementById(id); }
  function showErr(el, msg) {
    if (!el) return;
    el.textContent = msg || "";
    el.style.display = msg ? "block" : "none";
  }
  async function api(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    let data = {};
    try { data = await res.json(); } catch (e) {}
    return { ok: res.ok && data.ok !== false, status: res.status, data };
  }
  function btnLoading(btn, on, text) {
    if (!btn) return;
    if (on) {
      btn.dataset.orig = btn.innerHTML;
      btn.innerHTML = text || "Please wait...";
      btn.disabled = true;
    } else {
      btn.innerHTML = btn.dataset.orig || btn.innerHTML;
      btn.disabled = false;
    }
  }

  // ---------- PASSWORDLESS LOGIN ----------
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

  // ---------- SIGNUP ----------
  if ($("signup_form")) {
    const uname = $("signup_username");
    const status = $("username_status");
    let timer = null;
    uname.addEventListener("input", () => {
      clearTimeout(timer);
      const v = uname.value.trim().toLowerCase();
      status.textContent = "";
      status.className = "field-status";
      if (v.length < 3) return;
      timer = setTimeout(async () => {
        const r = await api("/api/auth/check-username", { username: v });
        if (r.data.valid === false) {
          status.textContent = "Use 3-24 letters, numbers, dot or underscore";
          status.className = "field-status bad";
        } else if (r.data.available) {
          status.textContent = "✓ Username is available";
          status.className = "field-status good";
        } else {
          status.textContent = "✗ This username is taken";
          status.className = "field-status bad";
        }
      }, 350);
    });
    $("signup_form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("signup_error");
      const btn = $("signup_btn");
      showErr(err, "");
      btnLoading(btn, true, "Sending code...");
      const r = await api("/api/auth/signup", {
        email: $("signup_email").value.trim(),
        username: uname.value.trim().toLowerCase(),
      });
      btnLoading(btn, false);
      if (!r.ok) return showErr(err, r.data.message || "Could not sign up. Try again.");
      sessionStorage.setItem("gn_signup_email", $("signup_email").value.trim().toLowerCase());
      sessionStorage.setItem("gn_signup_username", uname.value.trim().toLowerCase());
      location.href = "/verify?email=" + encodeURIComponent($("signup_email").value.trim().toLowerCase());
    });
  }

  // ---------- VERIFY ----------
  if ($("verify_form")) {
    const email = new URLSearchParams(location.search).get("email") || sessionStorage.getItem("gn_signup_email") || "";
    if ($("verify_email_label") && email) $("verify_email_label").textContent = email;
    const codeInput = $("verify_code");
    const resendBtn = $("resend_btn");
    let cooldown = 0, cdTimer = null;
    function startCooldown(sec) {
      cooldown = sec;
      clearInterval(cdTimer);
      cdTimer = setInterval(() => {
        cooldown--;
        if (cooldown <= 0) {
          clearInterval(cdTimer);
          resendBtn.textContent = "Resend code";
          resendBtn.disabled = false;
        } else {
          resendBtn.textContent = "Resend code (" + cooldown + "s)";
          resendBtn.disabled = true;
        }
      }, 1000);
    }
    startCooldown(45);
    resendBtn.addEventListener("click", async () => {
      const r = await api("/api/auth/resend", { email });
      if (r.ok) {
        showErr($("verify_error"), "");
        const info = $("verify_info");
        if (info) { info.textContent = "A new code has been sent."; }
        startCooldown(45);
      } else {
        showErr($("verify_error"), r.data.message || "Could not resend code.");
      }
    });
    codeInput.addEventListener("input", () => {
      codeInput.value = codeInput.value.replace(/[^0-9a-zA-Z]/g, "");
      if (codeInput.value.length >= 6) $("verify_btn").click();
    });
    $("verify_form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("verify_error");
      const btn = $("verify_btn");
      showErr(err, "");
      if (!email) return showErr(err, "Missing email. Please start again from sign up.");
      btnLoading(btn, true, "Verifying...");
      const r = await api("/api/auth/verify", {
        email,
        code: codeInput.value.trim(),
        username: sessionStorage.getItem("gn_signup_username") || null,
      });
      btnLoading(btn, false);
      if (!r.ok) return showErr(err, r.data.message || "Invalid code. Try again.");
      try { localStorage.setItem("gn_account_hint", JSON.stringify({username: r.data.username || sessionStorage.getItem("gn_signup_username") || "profile"})); } catch (e) {}
      location.replace("/");
    });
  }

  // ---------- SETUP (password) ----------
  if ($("setup_form")) {
    (async () => {
      const r = await fetch("/api/auth/me");
      if (r.status === 401) { location.href = "/login"; return; }
      const d = await r.json();
      const u = d.user || {};
      if ($("setup_username_label")) $("setup_username_label").textContent = u.username ? "@" + u.username : "";
      // If the username is still auto-generated, let the user pick one now.
      if (u.username && /^user_[a-z0-9]{6,14}$/.test(u.username)) {
        const wrap = $("setup_username_wrap");
        if (wrap) wrap.style.display = "block";
      }
    })();
    $("setup_form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = $("setup_error");
      const btn = $("setup_btn");
      const p1 = $("setup_password").value;
      const p2 = $("setup_password2").value;
      showErr(err, "");
      if (p1.length < 8) return showErr(err, "Password must be at least 8 characters.");
      if (p1 !== p2) return showErr(err, "Passwords do not match.");
      const unameInput = $("setup_username");
      const username = (unameInput && unameInput.value.trim()) ? unameInput.value.trim().toLowerCase() : null;
      if (username && !/^[a-z0-9._]{3,24}$/.test(username)) {
        return showErr(err, "Username must be 3-24 letters, numbers, dot or underscore.");
      }
      btnLoading(btn, true, "Saving...");
      const r = await api("/api/auth/set-password", { password: p1, username });
      btnLoading(btn, false);
      if (!r.ok) return showErr(err, r.data.message || "Could not save password.");
      location.replace("/");
    });
  }

  // ---------- PROFILE ----------
  if ($("profile_card")) {
    let currentUser = null;
    let pendingAvatarUrl = null;
    const avatarPick = $("profile_avatar_pick");
    const avatarFile = $("profile_avatar_file");
    if (avatarPick && avatarFile) avatarPick.addEventListener("click", () => avatarFile.click());
    if (avatarFile) avatarFile.addEventListener("change", () => {
      const file = avatarFile.files && avatarFile.files[0];
      if (!file) return;
      if (!file.type.startsWith("image/")) { showErr($("profile_error"), "Choose an image file."); return; }
      const image = new Image();
      const reader = new FileReader();
      reader.onload = () => { image.onload = () => {
        const side = Math.min(image.width, image.height);
        const canvas = document.createElement("canvas"); canvas.width = 256; canvas.height = 256;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(image, (image.width-side)/2, (image.height-side)/2, side, side, 0, 0, 256, 256);
        pendingAvatarUrl = canvas.toDataURL("image/jpeg", .78);
        const av = $("profile_avatar"); av.textContent = ""; av.style.backgroundImage = `url("${pendingAvatarUrl}")`;
        av.style.backgroundSize = "cover"; av.style.backgroundPosition = "center";
        showErr($("profile_error"), "");
      }; image.src = reader.result; };
      reader.readAsDataURL(file);
    });
    (async () => {
      const r = await fetch("/api/auth/me");
      if (r.status === 401) { location.href = "/login?next=/profile"; return; }
      const d = await r.json();
      currentUser = d.user || {};
      $("profile_username").textContent = "@" + (currentUser.username || "user");
      $("profile_email").textContent = currentUser.email || "";
      $("profile_bio").value = currentUser.bio || "";
      $("profile_nickname").value = currentUser.nickname || "";
      $("profile_username_input").value = currentUser.username || "";
      const initial = (currentUser.nickname || currentUser.username || "G").charAt(0).toUpperCase();
      const av = $("profile_avatar");
      av.textContent = initial;
      av.style.background = currentUser.avatar_color || "#00a859";
      if (currentUser.avatar_url) { av.textContent = ""; av.style.backgroundImage = `url("${currentUser.avatar_url}")`; av.style.backgroundSize = "cover"; av.style.backgroundPosition = "center"; }
      document.querySelectorAll(".color-swatch").forEach((sw) => {
        sw.classList.toggle("active", sw.dataset.color === (currentUser.avatar_color || "#00a859"));
        sw.addEventListener("click", () => {
          av.style.background = sw.dataset.color;
          document.querySelectorAll(".color-swatch").forEach((s) => s.classList.remove("active"));
          sw.classList.add("active");
        });
      });
    })();
    $("profile_save").addEventListener("click", async () => {
      const err = $("profile_error");
      const btn = $("profile_save");
      showErr(err, "");
      const activeSwatch = document.querySelector(".color-swatch.active");
      btnLoading(btn, true, "Saving...");
      const r = await api("/api/auth/update-profile", {
        bio: $("profile_bio").value,
        nickname: $("profile_nickname").value.trim(),
        username: $("profile_username_input").value.trim().toLowerCase(),
        avatar_color: activeSwatch ? activeSwatch.dataset.color : null,
        avatar_url: pendingAvatarUrl,
      });
      btnLoading(btn, false);
      if (!r.ok) return showErr(err, r.data.message || "Could not save.");
      currentUser = { ...(currentUser || {}), nickname: $("profile_nickname").value.trim(), username: $("profile_username_input").value.trim().toLowerCase(), avatar_url: pendingAvatarUrl || (currentUser || {}).avatar_url };
      $("profile_username").textContent = "@" + currentUser.username;
      try { localStorage.setItem("gn_account_hint", JSON.stringify({username: currentUser.username, nickname: currentUser.nickname, avatar_url: currentUser.avatar_url, avatar_color: activeSwatch ? activeSwatch.dataset.color : null})); } catch (e) {}
      const info = $("profile_info");
      if (info) { info.textContent = "✓ Profile updated"; setTimeout(() => (info.textContent = ""), 2500); }
    });
    $("profile_logout").addEventListener("click", async () => {
      await api("/api/auth/logout", {});
      try { localStorage.removeItem("gn_account_hint"); } catch (e) {}
      location.href = "/";
    });
  }

  // ---------- CALLBACK (magic link landing) ----------
  if (document.body && document.body.id === "callback_page") {
    (async () => {
      const hash = location.hash.replace(/^#/, "");
      const params = new URLSearchParams(hash);
      const q = new URLSearchParams(location.search);
      const at = params.get("access_token") || q.get("access_token");
      const rt = params.get("refresh_token") || q.get("refresh_token");
      if (!at) {
        $("cb_status").textContent = "Invalid or expired link. Please try again.";
        setTimeout(() => (location.href = "/login"), 2200);
        return;
      }
      const r = await api("/api/auth/session", { access_token: at, refresh_token: rt });
      if (!r.ok) {
        $("cb_status").textContent = r.data.message || "Invalid or expired link.";
        setTimeout(() => (location.href = "/login"), 2200);
        return;
      }
      $("cb_status").textContent = "Success! Signing you in...";
      setTimeout(() => (location.href = r.data.needs_password ? "/setup" : "/"), 600);
    })();
  }
})();
