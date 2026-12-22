/**
 * GrabNova relay - Node edition.
 *
 * The Cloudflare Worker version (../cloudflare-worker/worker.js) exists because
 * Vercel's addresses are refused by YouTube. Cloudflare's addresses are refused
 * too, only less often, and never for 1440p/2160p. A relay on an address that
 * looks like a normal visitor - your own free VPS, a Raspberry Pi, or this
 * machine - is the only cookie-free way to get the tall rungs, because YouTube
 * gates datacenter ranges no matter which client or PO token is used.
 *
 * This file is a 100-line adapter: it serves the SAME worker.js through node:http,
 * so there is exactly one implementation of the innertube client ladder to keep
 * correct. Node 18+ already has fetch/Request/Response/Headers/btoa.
 *
 *   node relay-node/server.mjs            # listens on 0.0.0.0:8080
 *   PORT=9000 node relay-node/server.mjs
 *
 * Then point the app at it:
 *
 *   GN_RELAY_URL   = https://relay.example.com     (primary)
 *   GN_RELAY_URL_2 = https://muddy-mode-6631...    (the Worker, as backup)
 */
import http from "node:http";
import worker from "../cloudflare-worker/worker.js";

const PORT = Number(process.env.PORT || 8080);
const HOST = process.env.HOST || "0.0.0.0";

function toHeaders(raw) {
  const headers = new Headers();
  for (const [key, value] of Object.entries(raw)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) value.forEach((v) => headers.append(key, v));
    else headers.set(key, String(value));
  }
  return headers;
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => resolve(chunks.length ? Buffer.concat(chunks) : undefined));
    req.on("error", reject);
  });
}

const server = http.createServer(async (req, res) => {
  const host = req.headers.host || `localhost:${PORT}`;
  const scheme = (req.headers["x-forwarded-proto"] || "http").toString().split(",")[0];
  const url = `${scheme}://${host}${req.url || "/"}`;

  let request;
  try {
    const body = req.method === "GET" || req.method === "HEAD" ? undefined : await readBody(req);
    request = new Request(url, {
      method: req.method,
      headers: toHeaders(req.headers),
      body,
      duplex: body ? "half" : undefined,
    });
  } catch (err) {
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ ok: false, error: `bad request: ${err?.message || err}` }));
    return;
  }

  let response;
  try {
    response = await worker.fetch(request);
  } catch (err) {
    res.writeHead(500, { "content-type": "application/json" });
    res.end(JSON.stringify({ ok: false, error: `relay crash: ${err?.message || err}` }));
    return;
  }

  const out = {};
  response.headers.forEach((value, key) => { out[key] = value; });
  res.writeHead(response.status, out);

  if (!response.body) {
    res.end();
    return;
  }
  const reader = response.body.getReader();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // Backpressure: a 900 MB 2160p stream must not be buffered in memory.
      if (!res.write(Buffer.from(value))) {
        await new Promise((resolve) => res.once("drain", resolve));
      }
    }
  } catch (_) {
    /* client went away mid-stream - nothing to clean up */
  } finally {
    res.end();
  }
});

server.listen(PORT, HOST, () => {
  console.log(`grabnova relay listening on http://${HOST}:${PORT}`);
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    console.log(`${signal} - closing`);
    server.close(() => process.exit(0));
  });
}
