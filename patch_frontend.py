from pathlib import Path
p=Path('static/js/main.js')
s=p.read_text()
start=s.index('  // 7. Download Button Trigger')
end=s.index('  // 8. Helper UI states',start)
new='''  // 7. Download Button Trigger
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
        const match = disposition.match(/filename\\*=UTF-8''([^;]+)/i);
        let name = (currentVideoData.title || "video").replace(/[\\\\/:*?"<>|]/g, "").slice(0, 100) + (opt.is_audio ? ".mp3" : ".mp4");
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

'''
p.write_text(s[:start]+new+s[end:])
t=Path('templates/index.html'); h=t.read_text(); h=h.replace('/static/js/main.js"','/static/js/main.js?v=download2"'); t.write_text(h)
print('Download UI patched')
