/**
 * GrabNova relay - a free Cloudflare Worker that borrows Cloudflare's address
 * for YouTube, because Vercel's datacenter IPs are refused ("Sign in to confirm
 * you're not a bot") and nothing on the Vercel side can change that.
 *
 * Cloudflare Workers: free plan, no card, 100k requests/day.
 *
 * Routes
 *   GET /info?u=<youtube url>    -> JSON { ok, title, thumbnail, duration, formats[] }
 *   GET /stream?u=<url>[&name=]  -> bytes proxied with Range passthrough
 *   GET /health                  -> { ok: true }
 *
 * The googlevideo stream URLs YouTube hands out are bound to the address that
 * asked for them, so the same Worker must also serve the bytes - that is what
 * /stream is for.
 */

const UA =
  "com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12; en_US) gzip";

const CLIENT = {
  clientName: "ANDROID_VR",
  clientVersion: "1.65.10",
  androidSdkVersion: 32,
  osName: "Android",
  osVersion: "12",
  deviceMake: "Oculus",
  deviceModel: "Quest 3",
  userAgent: UA,
  hl: "en",
  gl: "US",
  utcOffsetMinutes: 0,
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "GET,HEAD,OPTIONS",
};

function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...CORS },
  });
}

function videoId(input) {
  try {
    const u = new URL(input);
    if (u.hostname.endsWith("youtu.be")) return u.pathname.slice(1, 12);
    const v = u.searchParams.get("v");
    if (v) return v;
    const parts = u.pathname.split("/");
    const at = parts.findIndex((p) => p === "shorts" || p === "embed" || p === "live");
    if (at >= 0) return parts[at + 1];
  } catch (_) {
    if (/^[\w-]{11}$/.test(input)) return input;
  }
  return null;
}

async function player(vid) {
  const res = await fetch(
    "https://www.youtube.com/youtubei/v1/player?key=AIzaSyA8eiZmM1FaDVjRy-df2KTyQ_vz_yYM39w",
    {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "user-agent": UA,
        "x-youtube-client-name": "28",
        "x-youtube-client-version": "1.65.10",
        origin: "https://www.youtube.com",
      },
      body: JSON.stringify({
        context: { client: CLIENT },
        videoId: vid,
        contentCheckOk: true,
        racyCheckOk: true,
      }),
    }
  );
  return res.json();
}

function label(f) {
  const size = f.contentLength
    ? `${(Number(f.contentLength) / 1048576).toFixed(1)} MB`
    : "";
  const kind = f.qualityLabel || (f.audioQuality ? "audio" : f.quality || "");
  return [kind, f.mimeType?.split(";")[0]?.split("/")[1], size]
    .filter(Boolean)
    .join(" · ");
}

function collect(formats, playability) {
  const out = [];
  const push = (f, withAudio) => {
    if (!f || !f.url) return;
    out.push({
      format_id: "relay:" + btoa(f.url).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_"),
      url: f.url,
      label: label(f),
      ext: f.mimeType?.includes("mp4")
        ? "mp4"
        : f.mimeType?.includes("webm")
        ? "webm"
        : f.mimeType?.includes("mpeg")
        ? "mp3"
        : "bin",
      height: f.height || 0,
      has_audio: withAudio,
      filesize: f.contentLength ? Number(f.contentLength) : null,
      mime: f.mimeType || "",
    });
  };

  const adaptive = playability?.adaptiveFormats || [];
  const progressive = (playability?.formats || []).filter((f) => f.url);

  // Progressive (video + audio in one file) first - smallest surprise for users.
  progressive.forEach((f) => push(f, true));
  // Then the best video-only rungs, then audio-only.
  adaptive
    .filter((f) => f.mimeType?.startsWith("video/"))
    .sort((a, b) => (b.height || 0) - (a.height || 0))
    .slice(0, 12)
    .forEach((f) => push(f, false));
  adaptive
    .filter((f) => f.mimeType?.startsWith("audio/"))
    .filter((f) => f.mimeType?.includes("mp4") || f.mimeType?.includes("mpeg"))
    .slice(0, 2)
    .forEach((f) => push(f, true));

  const seen = new Set();
  return out.filter((f) => (seen.has(f.format_id) ? false : seen.add(f.format_id)));
}

async function info(request) {
  const u = new URL(request.url);
  const vid = videoId(u.searchParams.get("u") || "");
  if (!vid) return json({ ok: false, error: "no youtube video id in ?u=" }, 400);

  const data = await player(vid);
  const status = data?.playabilityStatus?.status;
  if (status !== "OK") {
    return json({
      ok: false,
      error: `${status}: ${data?.playabilityStatus?.reason || "unknown"}`,
      bot_check: status === "LOGIN_REQUIRED",
    });
  }

  const details = data.videoDetails || {};
  const formats = collect(data.streamingData, data.streamingData);
  if (!formats.length) return json({ ok: false, error: "no formats returned" });

  return json({
    ok: true,
    id: vid,
    title: details.title || "video",
    uploader: details.author || "",
    duration: Number(details.lengthSeconds || 0),
    thumbnail:
      details.thumbnail?.thumbnails?.slice(-1)?.[0]?.url ||
      `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
    formats,
  });
}

async function stream(request) {
  const u = new URL(request.url);
  const target = u.searchParams.get("u");
  if (!target) return new Response("missing ?u=", { status: 400, headers: CORS });

  const headers = new Headers({ "user-agent": UA, referer: "https://www.youtube.com/" });
  const range = request.headers.get("range");
  if (range) headers.set("range", range);

  const upstream = await fetch(target, { headers, redirect: "follow" });
  const out = new Headers(CORS);
  for (const key of ["content-type", "content-length", "content-range", "accept-ranges"]) {
    const value = upstream.headers.get(key);
    if (value) out.set(key, value);
  }
  const name = u.searchParams.get("name");
  if (name) out.set("content-disposition", `attachment; filename="${name}"`);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") return new Response(null, { headers: CORS });
    const { pathname } = new URL(request.url);
    try {
      if (pathname === "/health") return json({ ok: true });
      if (pathname === "/info") return await info(request);
      if (pathname === "/stream") return await stream(request);
      return json({ ok: false, error: "use /info?u= or /stream?u=" , routes: ["/health", "/info", "/stream"] }, 404);
    } catch (err) {
      return json({ ok: false, error: String(err && err.message ? err.message : err) }, 500);
    }
  },
};
