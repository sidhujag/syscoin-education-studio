/**
 * Server-only configuration. Set both origins to canonical HTTPS origins
 * without paths or trailing slashes. Give this function and FastAPI the
 * same dedicated STUDIO_GATEWAY_KEY, never a Google or OpenAI credential.
 * Generate at least 32 random bytes, encoded as unpadded URL-safe base64
 * (43+ characters, e.g. Python secrets.token_urlsafe(32)). Rotate together.
 */
const reads = new Set(["session", "snapshot", "settings", "messages"]);
const writes = new Set(["nonce", "login", "logout", "save-key", "reveal-key", "control", "message"]);
const cookieNames = new Set(["__Host-studio", "__Host-nonce"]);
const maxBytes = 12 * 1024;

function httpsOrigin(value) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.origin !== value) throw new Error("Invalid origin");
  return url.origin;
}

function cookies(input) {
  const chosen = new Map();
  for (const part of (input || "").split(";")) {
    const cookie = part.trim();
    const separator = cookie.indexOf("=");
    const name = cookie.slice(0, separator);
    if (separator < 1 || !cookieNames.has(name)) continue;
    if (chosen.has(name)) throw new Error("Ambiguous cookie");
    chosen.set(name, cookie);
  }
  return [...chosen.values()].join("; ");
}

async function bodyBytes(req) {
  // Handle Node streams as well as bodies already parsed by the runtime.
  if (req[Symbol.asyncIterator] && !req.readableEnded) {
    const chunks = [];
    let bytes = 0;
    // Leave the socket open long enough to deliver a 413 on chunked bodies.
    const stream = req.iterator ? req.iterator({ destroyOnReturn: false }) : req;
    for await (const part of stream) {
      const chunk = Buffer.from(part);
      bytes += chunk.length;
      if (bytes > maxBytes) {
        req.resume?.();
        return null;
      }
      chunks.push(chunk);
    }
    return Buffer.concat(chunks, bytes);
  }
  const body = req.body;
  const bytes = Buffer.from(typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body));
  return bytes.length <= maxBytes ? bytes : null;
}

export default async function studio(req, res) {
  res.setHeader("Cache-Control", "private, no-store");
  res.setHeader("CDN-Cache-Control", "no-store");
  res.setHeader("Vercel-CDN-Cache-Control", "no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  function fail(status, error) {
    res.statusCode = status;
    res.end(JSON.stringify({ error }));
  }

  let portal, backend;
  const key = process.env.STUDIO_GATEWAY_KEY;
  try {
    portal = httpsOrigin(process.env.STUDIO_PORTAL_ORIGIN);
    backend = httpsOrigin(process.env.STUDIO_BACKEND_ORIGIN);
    if (backend === portal || !/^[A-Za-z0-9_-]{43,}$/.test(key || "")) throw new Error("Invalid settings");
  } catch {
    return fail(503, "Studio is not configured.");
  }

  const post = req.method === "POST";
  const headers = req.headers;
  if (headers["x-studio-request"] !== "1" || ((post || headers.origin !== undefined) && headers.origin !== portal)) {
    return fail(403, "Use the Studio portal.");
  }
  let query;
  try {
    query = new URL(req.url, portal).searchParams;
  } catch {
    return fail(400, "Invalid query.");
  }
  const op = query.get("op");
  if (!reads.has(op) && !writes.has(op)) return fail(404, "Unknown Studio operation.");
  const method = writes.has(op) ? "POST" : "GET";
  if (req.method !== method) {
    res.setHeader("Allow", method);
    return fail(405, "Invalid request method.");
  }
  const target = new URL("/v1/" + op, backend);
  if (op === "messages") {
    const member = query.get("member");
    if (!member || !/^[a-z0-9_-]{1,100}$/.test(member)) return fail(400, "Choose a Studio member.");
    target.searchParams.set("member", member);
    const before = query.get("before");
    if (before !== null) {
      if (!/^[1-9][0-9]{0,17}$/.test(before)) return fail(400, "Invalid message cursor.");
      target.searchParams.set("before", before);
    }
  }
  // Exactly one op plus each validated field once. Reject duplicates and unknown keys.
  if (query.size !== 1 + target.searchParams.size) return fail(400, "Invalid query.");

  const outgoing = new Headers({
    "Accept": "application/json",
    "X-Studio-Request": "1",
    "X-Studio-Gateway": key,
  });
  let body;
  try {
    const selected = cookies(headers.cookie);
    if (selected) outgoing.set("Cookie", selected);
    if (post) {
      if (!/^application\/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?$/i.test(headers["content-type"] || "") ||
          (headers["content-encoding"] && headers["content-encoding"] !== "identity")) {
        return fail(415, "Send a JSON request.");
      }
      if (Number(headers["content-length"]) > maxBytes) return fail(413, "Request too large.");
      body = await bodyBytes(req);
      if (!body) return fail(413, "Request too large.");
      const value = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(body));
      if (!value || typeof value !== "object" || Array.isArray(value)) return fail(400, "Send a JSON object.");
      outgoing.set("Origin", headers.origin);
      outgoing.set("Content-Type", "application/json");
    }
  } catch {
    return fail(400, "Invalid Studio request.");
  }

  try {
    const reply = await fetch(target, {
      method, headers: outgoing, body, redirect: "error", cache: "no-store", signal: AbortSignal.timeout(15000),
    });
    if (reply.redirected || reply.status >= 500 || (reply.status >= 300 && reply.status < 400) ||
        !/^application\/json(?:;|$)/i.test(reply.headers.get("content-type") || "")) {
      return fail(502, "Studio is unavailable.");
    }
    const data = await reply.json();
    // Preserve separate cookie fields. Expires dates can contain commas.
    const updates = reply.headers.getSetCookie().filter(line => cookieNames.has(line.split("=", 1)[0]));
    if (updates.length) res.setHeader("Set-Cookie", updates);
    res.statusCode = reply.status;
    res.end(JSON.stringify(data));
  } catch {
    // Never log headers, bodies or upstream exception text. Never replay a POST.
    return fail(502, "Could not confirm the Studio response.");
  }
}
