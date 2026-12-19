// GrabNova Web Application Core Script
// Email-link flow: if we landed with auth tokens in the hash, hand off to /auth/callback
if (location.hash && location.hash.indexOf("access_token") !== -1) {
  location.replace("/auth/callback" + location.hash);
}

document.addEventListener("DOMContentLoaded", () => {
  const sfForm = document.getElementById("sf_form");
  const sfUrlInput = document.getElementById("sf_url");
  const sfSubmitBtn = document.getElementById("sf_submit");
  const btnClear = document.getElementById("btn_clear");
  const btnPaste = document.getElementById("btn_paste");

  const resultSection = document.getElementById("result_section");
  const loadingBox = document.getElementById("loading_box");
  const errorBox = document.getElementById("error_box");
  const mediaResultCard = document.getElementById("media_result_card");

  // Result card elements
  const mediaThumbImg = document.getElementById("media_thumb_img");
  const mediaDuration = document.getElementById("media_duration");
  const mediaPlatform = document.getElementById("media_platform");
  const mediaTitle = document.getElementById("media_title");
  const qualitySelect = document.getElementById("quality_select");
  const btnCardDownload = document.getElementById("btn_card_download");

  // Keep state
  let currentVideoData = null;

  // ---- Auth state (GrabNova login system) ----
  window.GN_USER = null;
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
      const photo = user.avatar_url || "";
      authAvatar.textContent = photo ? "" : (user.nickname || user.username || "G").charAt(0).toUpperCase();
      authAvatar.style.backgroundColor = user.avatar_color || "#00a859";
      authAvatar.style.backgroundImage = photo ? `url("${photo}")` : "none";
      authAvatar.style.backgroundSize = "cover";
      authAvatar.style.backgroundPosition = "center";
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
          localStorage.setItem("gn_account_hint", JSON.stringify({username: window.GN_USER.username, nickname: window.GN_USER.nickname, avatar_color: window.GN_USER.avatar_color, avatar_url: window.GN_USER.avatar_url}));
        }
      } else {
        localStorage.removeItem("gn_account_hint");
        if (authChip) authChip.style.display = "none";
        if (authLogin) authLogin.style.display = "";
        if (authSignup) authSignup.style.display = "";
      }
    } catch (e) {}
  })();

  // 1. Clear button
  if (btnClear) {
    btnClear.addEventListener("click", (e) => {
      e.preventDefault();
      sfUrlInput.value = "";
      sfUrlInput.focus();
      hideResults();
    });
  }

  // 2. Paste button
  if (btnPaste) {
    btnPaste.addEventListener("click", async (e) => {
      e.preventDefault();
      try {
        const text = await navigator.clipboard.readText();
        if (text) {
          sfUrlInput.value = text.trim();
          handleUrlSubmit();
        }
      } catch (err) {
        console.warn("Clipboard access denied or unsupported:", err);
        sfUrlInput.focus();
      }
    });
  }

  // 3. Form Submission
  if (sfForm) {
    sfForm.addEventListener("submit", (e) => {
      e.preventDefault();
      handleUrlSubmit();
    });
  }

  // 4. Platform pills click to test or focus
  const sampleLinks = {
    YouTube: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    TikTok: "https://www.tiktok.com/@tiktok/video/7106594312292453678",
    Instagram: "https://www.instagram.com/reel/C8qL9XlR1iB/",
    Facebook: "https://www.facebook.com/watch/?v=10153231379946729",
    Twitter: "https://twitter.com/Twitter/status/1580983151433355264",
    Vimeo: "https://vimeo.com/76979871",
    Reddit: "https://www.reddit.com/r/NatureIsFuckingLit/comments/sample_video/"
  };

  document.querySelectorAll(".platform-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      const platform = pill.dataset.platform;
      if (sampleLinks[platform]) {
        sfUrlInput.value = sampleLinks[platform];
        handleUrlSubmit();
      } else {
        sfUrlInput.placeholder = `Paste ${platform} video link here...`;
        sfUrlInput.focus();
      }
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });

  // 5. Handle Extract Video Request
  async function handleUrlSubmit() {
    const url = sfUrlInput.value.trim();
    if (!url) {
      showError("Please paste a valid video URL first.");
      sfUrlInput.focus();
      return;
    }

    // Reset UI state
    showLoading();

    try {
      const response = await fetch("/api/extract", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: url })
      });

      const data = await response.json();

      if (response.status === 401) {
        location.href = "/login?next=/";
        return;
      }

      if (!response.ok || !data.success) {
        throw new Error(data.error || "Failed to extract video information.");
      }

      currentVideoData = data;
      renderResultCard(data);
    } catch (err) {
      showError(err.message || "An unexpected error occurred while processing the video.");
    }
  }

  // 6. Render Result Card
  function renderResultCard(data) {
    loadingBox.style.display = "none";
    errorBox.style.display = "none";
    mediaResultCard.style.display = "flex";
    resultSection.style.display = "block";

    // Set Thumbnail
    mediaThumbImg.src = data.thumbnail || "/static/img/video.svg";
    mediaThumbImg.alt = data.title;

    // Duration
    if (data.duration) {
      mediaDuration.textContent = data.duration;
      mediaDuration.style.display = "inline-block";
    } else {
      mediaDuration.style.display = "none";
    }

    // Platform tag
    mediaPlatform.textContent = data.platform || "Video";

    // Title
    mediaTitle.textContent = data.title || "Untitled Video";

    // Populate format options in dropdown
    qualitySelect.innerHTML = "";
    if (data.options && data.options.length > 0) {
      data.options.forEach((opt, idx) => {
        const optionEl = document.createElement("option");
        optionEl.value = idx;
        const sizeInfo = opt.size ? ` (${opt.size})` : "";
        optionEl.textContent = `${opt.quality}${sizeInfo}`;
        qualitySelect.appendChild(optionEl);
      });
    } else {
      const defaultOption = document.createElement("option");
      defaultOption.value = 0;
      defaultOption.textContent = "MP4 Standard Quality";
      qualitySelect.appendChild(defaultOption);
    }

    // Scroll smoothly to results
    resultSection.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // 7. Download Button Trigger
  if (btnCardDownload) {
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.style.cssText = "display:none;margin:12px 0 0;color:#506075;font-size:14px;line-height:1.5";
    btnCardDownload.parentNode.insertAdjacentElement("afterend", status);
    btnCardDownload.addEventListener("click", async () => {
      if (!currentVideoData || btnCardDownload.disabled) return;
      if (!window.GN_USER) { location.href = "/login?next=/"; return; }
      const opt = (currentVideoData.options || [])[Number(qualitySelect.value)] || {};
      const params = new URLSearchParams({url: currentVideoData.url, format_id: opt.format_id || "best", is_audio: String(!!opt.is_audio), title: currentVideoData.title || "video"});
      const original = btnCardDownload.innerHTML;
      btnCardDownload.disabled = true;
      btnCardDownload.textContent = "Preparing...";
      status.style.display = "block";
      status.style.color = "#506075";
      status.textContent = "Preparing your file. This can take a minute; please keep this page open.";
      try {
        const response = await fetch("/api/download?" + params.toString(), {credentials: "same-origin"});
        const type = response.headers.get("content-type") || "";
        if (response.redirected || response.status === 401 || response.status === 403) throw new Error("Please log in again and retry.");
        if (!response.ok || type.includes("application/json") || type.includes("text/html")) {
          let msg = "Download failed. Please try again.";
          try { const error = await response.json(); msg = error.detail || error.error || msg; } catch (_) {}
          throw new Error(msg);
        }
        status.textContent = "File ready. Saving to your device...";
        btnCardDownload.textContent = "Saving...";
        const blob = await response.blob();
        if (!blob.size) throw new Error("The downloaded file was empty. Please try again.");
        const disposition = response.headers.get("content-disposition") || "";
        const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
        let name = (currentVideoData.title || "video").replace(/[\\/:*?"<>|]/g, "").slice(0, 100) + (opt.is_audio ? ".mp3" : ".mp4");
        if (match) { try { name = decodeURIComponent(match[1]); } catch (_) {} }
        const objectUrl = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = objectUrl; a.download = name; document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
        status.style.color = "#08783e";
        status.textContent = "Download started. Check your browser downloads.";
      } catch (err) {
        status.style.color = "#b42318";
        status.textContent = err.message || "Download failed. Please try again.";
      } finally {
        btnCardDownload.disabled = false;
        btnCardDownload.innerHTML = original;
      }
    });
  }

  // 8. Helper UI states
  function showLoading() {
    resultSection.style.display = "block";
    loadingBox.style.display = "block";
    errorBox.style.display = "none";
    mediaResultCard.style.display = "none";
  }

  function showError(msg) {
    resultSection.style.display = "block";
    loadingBox.style.display = "none";
    errorBox.style.display = "flex";
    errorBox.textContent = `⚠️ ${msg}`;
    mediaResultCard.style.display = "none";
  }

  function hideResults() {
    resultSection.style.display = "none";
    loadingBox.style.display = "none";
    errorBox.style.display = "none";
    mediaResultCard.style.display = "none";
    currentVideoData = null;
  }

  // 9. FAQ Accordion Toggle
  const faqItems = document.querySelectorAll(".faq-item");
  faqItems.forEach((item) => {
    const questionBtn = item.querySelector(".faq-question");
    if (questionBtn) {
      questionBtn.addEventListener("click", () => {
        const isActive = item.classList.contains("active");
        faqItems.forEach((f) => f.classList.remove("active"));
        if (!isActive) {
          item.classList.add("active");
        }
      });
    }
  });
});

// 10. Engine status check (yt-dlp + aria2c + supported sites)
(async function checkEngine() {
  const setStatus = (id, ok, text) => {
    const dot = document.getElementById('dot_' + id);
    const label = document.getElementById('status_' + id);
    if (dot) dot.className = 'dot ' + (ok ? '' : 'offline');
    if (label) label.textContent = text;
  };
  try {
    const res = await fetch('/api/health');
    const data = await res.json();
    setStatus('ytdlp', !!data.ytdlp_version, data.ytdlp_version ? `yt-dlp: ${data.ytdlp_version}` : 'yt-dlp: unavailable');
    setStatus('aria2', !!data.aria2c_version, data.aria2c_version ? `aria2c: ${data.aria2c_version}` : 'aria2c: unavailable');
    const sites = data.supported_sites || data.extractors || 0;
    const sitesLabel = sites > 0 ? `${Number(sites).toLocaleString()}+` : '1,800+';
    setStatus('sites', sites > 0, `Supported sites: ${sitesLabel}`);
    const heroCount = document.getElementById('site_count');
    if (heroCount && sites > 0) heroCount.textContent = sitesLabel;
  } catch (e) {
    setStatus('ytdlp', false, 'yt-dlp: unknown');
    setStatus('aria2', false, 'aria2c: unknown');
    setStatus('sites', true, 'Supported sites: 1,800+');
  }
})();
