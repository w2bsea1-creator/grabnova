/**
 * GrabNova relay v3 - a free Cloudflare Worker that borrows Cloudflare's address
 * for YouTube, because Vercel's datacenter IPs are refused ("Sign in to confirm
 * you're not a bot") and nothing on the Vercel side can change that.
 *
 * Cloudflare Workers: free plan, no card, 100k requests/day.
 *
 * Routes
 *   GET /health
 *   GET /info?u=<youtube url>[&client=NAME][&debug=1]
 *   GET /stream?u=<media url>[&c=CLIENT][&name=]
 *   GET /vd                       - the visitor id this Worker plays as
 *   GET /grab?u=<youtube url or id>&itag=<n>[&c=CLIENT][&pot=][&vd=][&name=]
 *
 * Two things make this work:
 *   1. a ladder of innertube clients - YouTube refuses some clients from
 *      datacenter IPs and accepts others (IOS / ANDROID_VR usually pass)
 *   2. googlevideo URLs only answer the client that minted them, so every
 *      format id carries its client and /stream replays the same identity
 */

const CLIENTS = [
  {
    name: "TVHTML5_SIMPLY_EMBEDDED_PLAYER", ver: "2.0", id: "85", embed: true,
    ua: "Mozilla/5.0 (PlayStation; PlayStation 4/12.00) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Safari/605.1.15",
    extra: { clientScreen: "EMBED" },
  },
  {
    name: "WEB_EMBEDDED_PLAYER", ver: "1.20250310.01.00", id: "56", embed: true,
    ua: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    extra: { clientScreen: "EMBED" },
  },
  {
    name: "ANDROID_VR", ver: "1.65.10", id: "28",
    ua: "com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12; en_US) gzip",
    extra: { androidSdkVersion: 32, osName: "Android", osVersion: "12", deviceMake: "Oculus", deviceModel: "Quest 3" },
  },
  {
    name: "IOS", ver: "20.10.4", id: "5",
    ua: "com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)",
    extra: { deviceMake: "Apple", deviceModel: "iPhone16,2", osName: "iPhone", osVersion: "18.3.2.22D82" },
  },
  {
    name: "MWEB", ver: "2.20250310.01.00", id: "2",
    ua: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1,gzip(gfe)",
    extra: {},
  },
  {
    name: "WEB", ver: "2.20250310.01.00", id: "1",
    ua: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    extra: {}, visitor: true,
  },
  {
    name: "TVHTML5", ver: "7.20250312.16.00", id: "7",
    ua: "Mozilla/5.0 (ChromiumStylePlatform) Cobalt/25.lts.1.0-grabnova (unlike Gecko) v8/8.8.278 JavaScript/1.0",
    extra: { clientScreen: "TV" },
  },
];

const VERSION = "13";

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

async function visitorData() {
  // A visitor id is what a PO token is bound to, so both sides have to use the
  // same string: the provider when minting, this Worker when playing.
  const web = CLIENTS.find((c) => c.name === "WEB");
  try {
    const res = await fetch(
      "https://www.youtube.com/youtubei/v1/visitor_id?key=AIzaSyA8eiZmM1FaDVjRy-df2KTyQ_vz_yYM39w&prettyPrint=false",
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "user-agent": web.ua,
          "x-youtube-client-name": web.id,
          "x-youtube-client-version": web.ver,
          origin: "https://www.youtube.com",
        },
        body: JSON.stringify({
          context: { client: { clientName: "WEB", clientVersion: web.ver, hl: "en", gl: "US" } },
        }),
      }
    );
    const data = await res.json();
    const vd = data?.visitorData || data?.responseContext?.visitorData || data?.responseContext?.mainAppWebResponseContext?.visitorData;
    if (vd) return vd;
  } catch (_) { /* fall through */ }
  try {
    const res = await fetch("https://www.youtube.com/sw.js_data", {
      headers: { "user-agent": web.ua },
    });
    const text = (await res.text()).replace(/^\)\]\}'/, "");
    try {
      const body = JSON.parse(text);
      const vd = body?.[0]?.[2]?.[0]?.[13];
      if (vd) return vd;
    } catch (_) { /* not json, scan it */ }
    const hit = text.match(/Cgt[A-Za-z0-9_%=-]{20,}/);
    if (hit) return hit[0];
  } catch (_) { /* fall through */ }
  return null;
}

async function player(vid, client, visitor, pot) {
  const context = {
    client: {
      clientName: client.name,
      clientVersion: client.ver,
      hl: "en",
      gl: "US",
      utcOffsetMinutes: 0,
      userAgent: client.ua,
      ...client.extra,
    },
  };
  if (client.embed) context.thirdParty = { embedUrl: "https://www.youtube.com/" };
  if (visitor) context.client.visitorData = visitor;

  const res = await fetch(
    "https://www.youtube.com/youtubei/v1/player?key=AIzaSyA8eiZmM1FaDVjRy-df2KTyQ_vz_yYM39w&prettyPrint=false",
    {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "user-agent": client.ua,
        "x-youtube-client-name": client.id,
        "x-youtube-client-version": client.ver,
        origin: "https://www.youtube.com",
        "accept-language": "en-US,en;q=0.9",
      },
      body: JSON.stringify({
        context, videoId: vid, contentCheckOk: true, racyCheckOk: true,
        // A PO token is what lifts the "sign in to confirm you're not a bot"
        // refusal and the ~1 MB per-URL cap that comes with it.
        ...(pot ? { serviceIntegrityDimensions: { poToken: pot } } : {}),
      }),
    }
  );
  return { status: res.status, data: await res.json() };
}

/**
 * A token belongs in two places: serviceIntegrityDimensions of the player
 * request, and a `pot` parameter on the googlevideo URL itself. Without the
 * second one the media server answers the first ~1 MB and then 403.
 */
function withPot(url, pot) {
  if (!pot) return url;
  try {
    const u = new URL(url);
    if (!u.searchParams.get("pot")) u.searchParams.set("pot", pot);
    return u.toString();
  } catch (_) {
    return url;
  }
}

/**
 * Which audio track is the original one?
 *
 * Two markers exist and clients pick either one:
 *   - audioTrack.displayName says "Hindi original" (what yt-dlp reads)
 *   - the stream URL carries xtags=acont=original:lang=hi-IN (what the IOS
 *     client sends - it omits audioTrack entirely)
 *
 * YouTube marks the track matching the requester's language as the default, so
 * with hl=en an English dub "wins" unless the original marker is honoured.
 * Audio-description tracks are the worst option of all.
 */
function audioTrack(f) {
  const track = f.audioTrack || {};
  let name = (track.displayName || "").toLowerCase();
  let lang = (track.id || "").split(".")[0] || "";
  let tag = "";
  try {
    const xt = (new URL(f.url || "").searchParams.get("xtags") || "").toLowerCase();
    tag = xt;
    if (xt.includes("acont=original")) name = name || "original";
    if (xt.includes("acont=dubbed")) name = name || "dubbed";
    if (xt.includes("acont=descriptive")) name = name || "descriptive";
    const m = xt.match(/lang=([a-z]{2,3}(?:-[a-z0-9]+)?)/);
    if (!lang && m) lang = m[1];
  } catch (_) { /* not a url, keep what we have */ }
  return { name, lang, tag, isDefault: !!track.audioIsDefault };
}

function audioScore(f) {
  const t = audioTrack(f);
  if (t.name.includes("descriptive") || t.tag.includes("acont=descriptive")) return -2;
  if (t.name.includes("original") || t.tag.includes("acont=original")) return 3;
  if (t.isDefault) return 1;
  return 0;
}

function pickAudio(rungs) {
  return rungs.slice().sort((a, b) =>
    audioScore(b) - audioScore(a)
    || (Number(b.bitrate) || 0) - (Number(a.bitrate) || 0))[0] || null;
}

function label(f) {
  const size = f.contentLength ? `${(Number(f.contentLength) / 1048576).toFixed(1)} MB` : "";
  let track = "";
  if ((f.mimeType || "").startsWith("audio/")) {
    const t = audioTrack(f);
    const original = t.name.includes("original") || t.tag.includes("acont=original");
    track = [original ? "original" : (t.name || ""), t.lang].filter(Boolean).join(" · ");
  }
  return [f.qualityLabel || (f.audioQuality ? "audio" : f.quality || ""),
    f.mimeType?.split(";")[0]?.split("/")[1], track, size].filter(Boolean).join(" · ");
}

function encodeId(clientName, url) {
  return "relay:" + btoa(`${clientName}|${url}`)
    .replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function collect(sd, clientName) {
  if (!sd) return [];
  const out = [];
  const push = (f, withAudio) => {
    if (!f || !f.url) return;
    out.push({
      // googlevideo only answers the client that minted the URL
      format_id: encodeId(clientName, f.url),
      itag: f.itag,
      label: label(f),
      ext: f.mimeType?.includes("mp4") ? "mp4" : f.mimeType?.includes("webm") ? "webm"
        : f.mimeType?.includes("mpeg") ? "mp3" : "bin",
      height: f.height || 0,
      has_audio: withAudio,
      filesize: f.contentLength ? Number(f.contentLength) : null,
    });
  };
  (sd.formats || []).filter((f) => f.url).forEach((f) => push(f, true));
  (sd.adaptiveFormats || []).filter((f) => f.mimeType?.startsWith("video/"))
    .sort((a, b) => (b.height || 0) - (a.height || 0)).slice(0, 12).forEach((f) => push(f, false));
  // YouTube now ships auto-dubbed audio tracks next to the original one. Taking
  // the first two audio formats is how a video ends up speaking a language
  // nobody asked for, so the original/default track always comes first.
  const audioRungs = (sd.adaptiveFormats || [])
    .filter((f) => f.mimeType?.startsWith("audio/"))
    .filter((f) => f.mimeType?.includes("mp4") || f.mimeType?.includes("mpeg"))
    .filter((f) => audioScore(f) > -2)
    .sort((a, b) => audioScore(b) - audioScore(a)
      || (Number(b.bitrate) || 0) - (Number(a.bitrate) || 0))
    .slice(0, 2);
  audioRungs.forEach((f) => push(f, true));
  const seen = new Set();
  return out.filter((f) => (seen.has(f.format_id) ? false : seen.add(f.format_id)));
}

async function visitor(request) {
  const vd = await visitorData();
  return json({ ok: !!vd, visitor: vd || "", version: VERSION });
}

async function info(request) {
  const u = new URL(request.url);
  const vid = videoId(u.searchParams.get("u") || "");
  if (!vid) return json({ ok: false, error: "no youtube video id in ?u=" }, 400);

  const only = (u.searchParams.get("client") || "").toUpperCase();
  const debug = u.searchParams.get("debug") === "1";
  const visitor = await visitorData();
  const attempts = [];

  for (const client of CLIENTS) {
    if (only && client.name !== only) continue;
    try {
      const { status, data } = await player(vid, client, client.visitor ? visitor : null);
      const ps = data?.playabilityStatus || {};
      const formats = collect(data?.streamingData, client.name);
      attempts.push({ client: client.name, http: status, playability: ps.status, reason: ps.reason || "", formats: formats.length });
      if (ps.status === "OK" && formats.length) {
        const d = data.videoDetails || {};
        return json({
          ok: true, client: client.name, id: vid,
          title: d.title || "video", uploader: d.author || "",
          duration: Number(d.lengthSeconds || 0),
          thumbnail: d.thumbnail?.thumbnails?.slice(-1)?.[0]?.url || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
          formats,
          ...(debug ? { attempts } : {}),
        });
      }
    } catch (err) {
      attempts.push({ client: client.name, error: String(err && err.message ? err.message : err) });
    }
  }

  return json({
    ok: false,
    error: "no client accepted this video",
    attempts,
    visitor: visitor ? "got" : "none",
  }, 200);
}

async function stream(request) {
  const u = new URL(request.url);
  const target = u.searchParams.get("u");
  if (!target) return new Response("missing ?u=", { status: 400, headers: CORS });

  // Replay the identity that minted this URL, otherwise googlevideo answers 403.
  const wantClient = (u.searchParams.get("c") || "").toUpperCase();
  const client = CLIENTS.find((c) => c.name === wantClient) || CLIENTS[2];

  const headers = new Headers({
    "user-agent": client.ua,
    "x-youtube-client-name": client.id,
    "x-youtube-client-version": client.ver,
    origin: "https://www.youtube.com",
    referer: "https://www.youtube.com/",
    "accept-language": "en-US,en;q=0.9",
  });
  const range = request.headers.get("range");
  if (range) headers.set("range", range);

  const upstream = await fetch(target, { headers, redirect: "follow" });
  const out = new Headers(CORS);
  for (const k of ["content-type", "content-length", "content-range", "accept-ranges"]) {
    const v = upstream.headers.get(k);
    if (v) out.set(k, v);
  }
  const name = u.searchParams.get("name");
  if (name) out.set("content-disposition", `attachment; filename="${name}"`);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}


/**
 * /grab mints the stream and pulls it in the SAME invocation.
 *
 * A googlevideo URL only answers from the address that minted it, and a Worker's
 * egress address can differ between two separate requests (that is why /info +
 * /stream intermittently answers 403 half way through a file). Minting and
 * fetching back to back keeps them together, and every refusal just means "mint
 * again and retry".
 */
async function grab(request) {
  const u = new URL(request.url);
  const vid = videoId(u.searchParams.get("u") || "");
  if (!vid) return json({ ok: false, error: "no youtube video id in ?u=" }, 400);

  const wantItag = Number(u.searchParams.get("itag") || 0) || 0;
  const wantKind = (u.searchParams.get("kind") || "video").toLowerCase() === "audio" ? "audio" : "video";
  const wantHeight = Number(u.searchParams.get("h") || 0) || 0;
  const wantClient = (u.searchParams.get("c") || "").toUpperCase();
  const name = u.searchParams.get("name") || "";
  const pot = u.searchParams.get("pot") || "";
  const vd = u.searchParams.get("vd") || "";
  const range = request.headers.get("range");
  const attempts = [];

  // With a PO token, the clients that actually accept one come first: their
  // stream URLs are not capped at ~1 MB the way the token-less ones are.
  const POT_CLIENTS = ["TVHTML5", "MWEB", "WEB", "WEB_EMBEDDED_PLAYER"];
  // Only the clients above understand serviceIntegrityDimensions; handing the
  // token to IOS/ANDROID_VR makes them answer "invalid po token" and loses the
  // one client that does serve the first megabyte.
  const acceptsPot = new Set(POT_CLIENTS);
  // Order that actually serves: the token-aware clients first, then the phone
  // clients that ignore tokens, and the embedded player last because it answers
  // "This video is unavailable" for anything with embedding disabled.
  const SERVE_ORDER = ["TVHTML5", "MWEB", "WEB", "IOS", "ANDROID_VR",
                       "TVHTML5_SIMPLY_EMBEDDED_PLAYER", "WEB_EMBEDDED_PLAYER"];
  const base = pot
    ? SERVE_ORDER.map((n) => CLIENTS.find((c) => c.name === n)).filter(Boolean)
    : CLIENTS;
  const order = wantClient
    ? [CLIENTS.find((c) => c.name === wantClient), ...base.filter((c) => c.name !== wantClient)].filter(Boolean)
    : base;

  for (let round = 0; round < 3; round++) {
    for (const client of order) {
      let data;
      try {
        const visitor = vd && pot ? vd : (client.visitor ? await visitorData() : null);
        const res = await player(vid, client, visitor, acceptsPot.has(client.name) ? pot : "");
        data = res.data;
      } catch (err) {
        attempts.push({ client: client.name, error: String(err && err.message ? err.message : err) });
        continue;
      }
      const ps = data?.playabilityStatus || {};
      if (ps.status !== "OK") {
        // One client saying "unavailable" says nothing about the others - keep going.
        attempts.push({ client: client.name, playability: ps.status, reason: ps.reason || "" });
        continue;
      }
      const sd = data.streamingData || {};
      const raw = [...(sd.formats || []), ...(sd.adaptiveFormats || [])].filter((f) => f.url);
      let pick = null;
      if (wantItag) {
        const sameItag = raw.filter((f) => Number(f.itag) === wantItag);
        // One itag can carry several language variants (140 is both the original
        // and every dub), so the first match is not necessarily the right one.
        pick = sameItag.length
          ? (sameItag.every((f) => (f.mimeType || "").startsWith("audio/"))
              ? pickAudio(sameItag)
              : sameItag[0])
          : null;
        if (!pick) {
          // A different client may not carry that itag at all: take the closest
          // equivalent (same kind, nearest height) instead of giving up.
          const kind = wantKind; // "audio" | "video"
          const pool = raw.filter((f) => (f.mimeType || "").startsWith(kind + "/"));
          pick = kind === "audio" ? pickAudio(pool) : (pool.sort((a, b) => {
            const da = Math.abs((a.height || 0) - wantHeight);
            const db = Math.abs((b.height || 0) - wantHeight);
            return da - db || (Number(b.contentLength) || 0) - (Number(a.contentLength) || 0);
          })[0] || null);
          // A 360p stream is not a substitute for the 1080p the page promised, so
          // a rung that is far off the requested height loses to the next client.
          if (kind === "video" && wantHeight && pick
              && (pick.height || 0) < wantHeight * 0.6) {
            attempts.push({ client: client.name, missing_itag: wantItag,
                            took: pick.itag, too_low: pick.height || 0 });
            continue;
          }
          attempts.push({ client: client.name, missing_itag: wantItag, took: pick?.itag ?? null });
          if (!pick) continue;
        }
      } else if (wantKind === "audio") {
        const audioOnly = raw.filter((f) => (f.mimeType || "").startsWith("audio/"));
        pick = pickAudio(audioOnly);
        if (!pick) {
          attempts.push({ client: client.name, error: "no audio stream" });
          continue;
        }
      } else {
        const videoOnly = raw.filter((f) => (f.mimeType || "").startsWith("video/") && !f.audioQuality);
        videoOnly.sort((a, b) => {
          const da = Math.abs((a.height || 0) - wantHeight);
          const db = Math.abs((b.height || 0) - wantHeight);
          return da - db || (Number(b.contentLength) || 0) - (Number(a.contentLength) || 0);
        });
        pick = videoOnly[0]
          || raw.filter((f) => (f.mimeType || "").startsWith("video/"))
            .sort((a, b) => (b.height || 0) - (a.height || 0))[0]
          || null;
        if (!pick) {
          attempts.push({ client: client.name, error: "no video stream" });
          continue;
        }
      }

      const headers = new Headers({
        "user-agent": client.ua,
        "x-youtube-client-name": client.id,
        "x-youtube-client-version": client.ver,
        origin: "https://www.youtube.com",
        referer: "https://www.youtube.com/",
        "accept-language": "en-US,en;q=0.9",
      });
      if (range) headers.set("range", range);

      const media = acceptsPot.has(client.name) ? withPot(pick.url, pot) : pick.url;
      let upstream;
      try {
        upstream = await fetch(media, { headers, redirect: "follow" });
      } catch (err) {
        attempts.push({ client: client.name, itag: pick.itag, error: String(err && err.message ? err.message : err) });
        continue;
      }
      if (upstream.status === 200 || upstream.status === 206) {
        const out = new Headers(CORS);
        out.set("content-type", (pick.mimeType || "application/octet-stream").split(";")[0]);
        out.set("x-grabnova-client", client.name);
        out.set("x-grabnova-itag", String(pick.itag || ""));
        if (pick.height) out.set("x-grabnova-height", String(pick.height));
        if (wantItag && Number(pick.itag) !== wantItag) out.set("x-grabnova-substitute", String(wantItag));
        if ((pick.mimeType || "").startsWith("audio/")) {
          const t = audioTrack(pick);
          out.set("x-grabnova-audio",
            [t.name || "plain", t.lang].filter(Boolean).join(":"));
        }
        out.set("x-grabnova-pot-url",
          /[?&]pot=/.test(media) ? (pot ? "token" : "upstream") : "none");
        for (const k of ["content-length", "content-range", "accept-ranges"]) {
          const v = upstream.headers.get(k);
          if (v) out.set(k, v);
        }
        if (name) out.set("content-disposition", `attachment; filename="${name}"`);
        return new Response(upstream.body, { status: upstream.status, headers: out });
      }
      attempts.push({ client: client.name, itag: pick.itag, http: upstream.status });
      try { await upstream.body?.cancel(); } catch (_) { /* ignore */ }
    }
  }

  return json({ ok: false, error: "no stream served", pot: pot ? "yes" : "no",
                vd: vd ? "yes" : "no", attempts }, 502);
}

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") return new Response(null, { headers: CORS });
    const { pathname } = new URL(request.url);
    try {
      if (pathname === "/health")
        return json({ ok: true, version: VERSION, routes: ["/health", "/vd", "/info", "/stream", "/grab"] });
      if (pathname === "/vd") return await visitor(request);
      if (pathname === "/info") return await info(request);
      if (pathname === "/stream") return await stream(request);
      if (pathname === "/grab") return await grab(request);
      return json({ ok: false, error: "use /info?u=, /stream?u= or /grab?u=",
                    version: VERSION, routes: ["/health", "/vd", "/info", "/stream", "/grab"] }, 404);
    } catch (err) {
      return json({ ok: false, error: String(err && err.message ? err.message : err) }, 500);
    }
  },
};
