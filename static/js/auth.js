/* GrabNova accounts — OAuth only (Google, Instagram, TikTok, X, Facebook, Reddit).
   No password, OTP or sign-up form exists any more; every account is the one
   the visitor already owns on the provider. */
(() => {
  const $ = (id) => document.getElementById(id);
  const showErr = (el, msg) => {
    if (!el) return;
    el.textContent = msg || "";
    el.style.display = msg ? "block" : "none";
  };
  const showInfo = (el, msg) => {
    if (!el) return;
    el.textContent = msg || "";
  };
  async function api(path, body) {
    try {
      const r = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
      let data = {};
      try { data = await r.json(); } catch (e) {}
      return { ok: r.ok, status: r.status, data };
    } catch (e) {
      return { ok: false, status: 0, data: { message: "Network error. Please try again." } };
    }
  }
  function btnLoading(btn, busy, label) {
    if (!btn) return;
    if (busy) {
      btn.dataset.label = btn.dataset.label || btn.textContent;
      btn.textContent = label || "Please wait...";
      btn.disabled = true;
    } else {
      btn.textContent = btn.dataset.label || btn.textContent;
      btn.disabled = false;
    }
  }

  const params = new URLSearchParams(location.search);
  const nextPath = (() => {
    const n = params.get("next") || "/";
    return n.startsWith("/") && !n.startsWith("//") ? n : "/";
  })();

  // ---------------- LOGIN PAGE ----------------
  const grid = $("provider_grid");
  if (grid) {
    showErr($("login_error"), params.get("error") || "");

    // Buttons work as plain links even before this runs, so a slow/failed
    // providers call can never leave the page stuck.
    grid.querySelectorAll(".provider-btn").forEach((btn) => {
      const pid = btn.dataset.provider;
      btn.setAttribute("href", `/auth/${pid}?next=${encodeURIComponent(nextPath)}`);
      btn.addEventListener("click", (ev) => {
        if (btn.classList.contains("is-off")) {
          ev.preventDefault();
          showErr($("login_error"),
            `${btn.querySelector(".plabel").firstChild.textContent.trim()} sign-in is not configured yet.`);
        }
      });
    });

    fetch("/api/auth/providers", { cache: "no-store" })
      .then((r) => r.json())
      .then((d) => {
        const list = (d && d.providers) || [];
        const missing = [];
        list.forEach((p) => {
          const btn = grid.querySelector(`.provider-btn[data-provider="${p.id}"]`);
          if (!btn) return;
          if (!p.configured) {
            btn.classList.add("is-off");
            btn.setAttribute("aria-disabled", "true");
            const keys = (p.env || []).join(", ");
            btn.title = keys ? `Add ${keys} to switch this on` : "";
            missing.push(keys ? `${p.label} (${keys})` : p.label);
          } else {
            btn.classList.remove("is-off");
            btn.removeAttribute("aria-disabled");
          }
        });
        const hint = $("provider_setup_hint");
        const missingList = $("provider_missing_list");
        if (hint && missing.length) {
          hint.style.display = "block";
          if (missingList) missingList.textContent = missing.join(", ");
          if (!d.any_configured) {
            hint.innerHTML = "Sign-in is not switched on yet, so <b>downloads stay open to everyone</b>. " +
              "Add the provider keys to switch it on — the steps are in <code>OAUTH_SETUP.md</code>.";
            hint.style.display = "block";
          }
        } else if (hint) {
          hint.style.display = "none";
        }
      })
      .catch(() => {});
  }

  // ---------------- PROFILE PAGE ----------------
  const profileCard = $("profile_card");
  if (profileCard) {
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
      reader.onload = () => {
        image.onload = () => {
          const side = Math.min(image.width, image.height);
          const canvas = document.createElement("canvas");
          canvas.width = 256; canvas.height = 256;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, 0, 0, 256, 256);
          pendingAvatarUrl = canvas.toDataURL("image/jpeg", 0.78);
          const av = $("profile_avatar");
          av.textContent = "";
          av.style.backgroundImage = `url("${pendingAvatarUrl}")`;
          av.style.backgroundSize = "cover";
          av.style.backgroundPosition = "center";
          showErr($("profile_error"), "");
        };
        image.src = reader.result;
      };
      reader.readAsDataURL(file);
    });

    (async () => {
      const r = await fetch("/api/auth/me", { cache: "no-store" });
      if (r.status === 401) { location.href = "/login?next=/profile"; return; }
      const d = await r.json();
      currentUser = (d && d.user) || {};
      $("profile_username").textContent = "@" + (currentUser.username || "user");
      $("profile_email").textContent = currentUser.email
        || (currentUser.provider ? "Signed in with " + currentUser.provider : "");
      $("profile_bio").value = currentUser.bio || "";
      $("profile_nickname").value = currentUser.nickname || "";
      $("profile_username_input").value = currentUser.username || "";
      const initial = (currentUser.nickname || currentUser.username || "G").charAt(0).toUpperCase();
      const av = $("profile_avatar");
      av.textContent = initial;
      av.style.background = currentUser.avatar_color || "#00a859";
      if (currentUser.avatar_url) {
        av.textContent = "";
        av.style.backgroundImage = `url("${currentUser.avatar_url}")`;
        av.style.backgroundSize = "cover";
        av.style.backgroundPosition = "center";
      }
      document.querySelectorAll(".color-swatch").forEach((sw) => {
        sw.classList.toggle("active", sw.dataset.color === (currentUser.avatar_color || "#00a859"));
        sw.addEventListener("click", () => {
          av.style.background = sw.dataset.color;
          document.querySelectorAll(".color-swatch").forEach((s) => s.classList.remove("active"));
          sw.classList.add("active");
        });
      });
    })();

    const saveBtn = $("profile_save");
    if (saveBtn) saveBtn.addEventListener("click", async () => {
      const err = $("profile_error");
      showErr(err, "");
      const activeSwatch = document.querySelector(".color-swatch.active");
      btnLoading(saveBtn, true, "Saving...");
      const r = await api("/api/auth/update-profile", {
        bio: $("profile_bio").value,
        nickname: $("profile_nickname").value.trim(),
        username: $("profile_username_input").value.trim().toLowerCase(),
        avatar_color: activeSwatch ? activeSwatch.dataset.color : null,
        avatar_url: pendingAvatarUrl,
      });
      btnLoading(saveBtn, false);
      if (!r.ok) return showErr(err, r.data.message || "Could not save.");
      currentUser = Object.assign({}, currentUser || {}, {
        nickname: $("profile_nickname").value.trim(),
        username: r.data.username || $("profile_username_input").value.trim().toLowerCase(),
        avatar_url: pendingAvatarUrl || (currentUser || {}).avatar_url,
      });
      $("profile_username").textContent = "@" + currentUser.username;
      try {
        localStorage.setItem("gn_account_hint", JSON.stringify({
          username: currentUser.username,
          nickname: currentUser.nickname,
          avatar_url: currentUser.avatar_url,
          avatar_color: activeSwatch ? activeSwatch.dataset.color : null,
        }));
      } catch (e) {}
      showInfo($("profile_info"), "✓ Profile updated");
      setTimeout(() => showInfo($("profile_info"), ""), 2500);
    });

    const logoutBtn = $("profile_logout");
    if (logoutBtn) logoutBtn.addEventListener("click", async () => {
      await api("/api/auth/logout", {});
      try { localStorage.removeItem("gn_account_hint"); } catch (e) {}
      location.href = "/";
    });
  }

  // ---------------- HEADER (all pages) ----------------
  const headerLogout = $("header_logout");
  if (headerLogout) headerLogout.addEventListener("click", async (ev) => {
    ev.preventDefault();
    await api("/api/auth/logout", {});
    try { localStorage.removeItem("gn_account_hint"); } catch (e) {}
    location.href = "/";
  });
})();
