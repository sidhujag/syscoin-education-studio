// Offline Node request fixtures. The upstream is a mocked fetch, never a network connection.
const { test, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const { Readable } = require("node:stream");
const { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { execFileSync } = require("node:child_process");
const { tmpdir } = require("node:os");
const path = require("node:path");

const portal = "https://studio.example.invalid";
const backend = "https://backend.example.invalid";
const key = "example_only_" + "x".repeat(32);
const session = "__Host-studio=synthetic; Path=/; HttpOnly; Secure; SameSite=Strict";
const deletion = '__Host-nonce=""; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=/; HttpOnly; Secure; SameSite=Strict';

beforeEach(() => {
  process.env.STUDIO_BACKEND_ORIGIN = backend;
  process.env.STUDIO_PORTAL_ORIGIN = portal;
  process.env.STUDIO_GATEWAY_KEY = key;
});

async function setup(t, upstream = () => Response.json({ ok: true })) {
  const { default: studio } = await import("../portal/api/studio.mjs");
  const sent = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    sent.push({ ...options, url: String(url), headers: new Headers(options.headers) });
    return upstream();
  });
  async function call(op, method = "GET", { headers = {}, body = {}, chunks } = {}) {
    const req = chunks ? Readable.from(chunks) : { body };
    req.url = "/api/studio?op=" + op;
    req.method = method;
    req.headers = {
      "x-studio-request": "1",
      ...(method === "POST" ? { origin: portal, "content-type": "application/json" } : {}),
      ...headers,
    };
    const res = {
      headers: {},
      setHeader(name, value) { this.headers[name.toLowerCase()] = value; },
      end(text) { this.data = JSON.parse(text); },
    };
    await studio(req, res);
    assert.match(res.headers["cache-control"], /no-store/);
    assert.equal(res.headers["vercel-cdn-cache-control"], "no-store");
    assert.equal(res.headers["content-type"], "application/json; charset=utf-8");
    return res;
  }
  return { call, sent };
}

test("Portal forwards only the selected Studio operations, method and member", async t => {
  const { call, sent } = await setup(t);
  for (const op of ["session", "snapshot", "settings", "messages&member=keiko_2-a",
    "nonce", "login", "logout", "save-key", "reveal-key", "control", "message"]) {
    const method = sent.length < 4 ? "GET" : "POST";
    const res = await call(op, method, { headers: {
      "x-studio-gateway": "client", authorization: "example", "x-forwarded-host": "other.invalid",
      cookie: "other=irrelevant; __Host-studio=synthetic; preference=foo; __Host-nonce=demo",
    } });
    assert.equal(res.statusCode, 200);
    const request = sent.at(-1);
    assert.equal(request.method, method);
    assert.equal(request.url, backend + "/v1/" + op.replace("&member=", "?member="));
    assert.equal(request.redirect, "error");
    assert.equal(request.cache, "no-store");
    assert.equal(request.headers.get("x-studio-gateway"), key);
    assert.equal(request.headers.get("x-studio-request"), "1");
    assert.equal(request.headers.get("cookie"), "__Host-studio=synthetic; __Host-nonce=demo");
    assert.equal(request.headers.get("authorization"), null);
    assert.equal(request.headers.get("x-forwarded-host"), null);
    assert.equal(request.headers.get("origin"), method === "POST" ? portal : null);
    if (method === "POST") assert.equal(request.body.toString(), "{}");
    else assert.equal(request.body, undefined);
  }
  assert.equal(sent.length, 11);
});

test("Login preserves independent session and nonce headers including an expiry date", async t => {
  const { call, sent } = await setup(t, () => {
    const reply = Response.json({ role: "viewer" });
    for (const line of [session, "other=ignored; Secure", deletion, "__Host-studio-extra=ignored"]) {
      reply.headers.append("Set-Cookie", line);
    }
    reply.headers.set("Cache-Control", "public");
    reply.headers.set("X-Studio-Gateway", key);
    return reply;
  });
  const result = await call("login", "POST", {
    headers: { "content-type": "application/json; charset=utf-8", cookie: "__Host-nonce=demo" },
    chunks: [Buffer.from('{"credential":'), Buffer.from('"example"}')],
  });
  assert.deepEqual(result.headers["set-cookie"], [session, deletion]);
  assert.equal(result.headers["x-studio-gateway"], undefined);
  assert.deepEqual(result.data, { role: "viewer" });
  assert.deepEqual(JSON.parse(sent[0].body), { credential: "example" });
  assert.equal(sent[0].headers.get("cookie"), "__Host-nonce=demo");
});

test("Only supported operations, query fields and member IDs reach FastAPI", async t => {
  const { call, sent } = await setup(t);
  for (const op of ["", "unknown", "session/extra", "toString", "session&op=snapshot",
    "messages", "messages&member=abc&member=xyz", "messages&member=bad%2Fid",
    "messages&member=" + "a".repeat(101), "snapshot&member=abc", "snapshot&url=example"]) {
    assert.ok([400, 404].includes((await call(op)).statusCode));
  }
  for (const [op, method] of [["settings", "POST"], ["logout", "GET"], ["message", "PUT"],
    ["control", "HEAD"], ["messages&member=one", "OPTIONS"]]) {
    assert.equal((await call(op, method)).statusCode, 405);
  }
  assert.equal(sent.length, 0);
});

test("GET messages forwards one optional before cursor without rounding the ID", async t => {
  const { call, sent } = await setup(t);
  for (const before of ["1", "999999999999999999"]) {
    assert.equal((await call("messages&before=" + before + "&member=keiko")).statusCode, 200);
    assert.equal(sent.at(-1).url, backend + "/v1/messages?member=keiko&before=" + before);
  }
  assert.equal(sent.length, 2);
});

test("Invalid cursors, duplicate fields and unsupported queries stay at the gateway", async t => {
  const { call, sent } = await setup(t);
  for (const before of ["", "0", "01", "-1", "%2B1", "1.2", "1e3", "1%0A", "9".repeat(19)]) {
    assert.equal((await call("messages&member=keiko&before=" + before)).statusCode, 400);
  }
  for (const op of ["messages&before=1", "messages&member=keiko&other=1",
    "messages&member=keiko&before=1&before=1", "messages&member=keiko&before=1&op=messages",
    "messages&member=keiko&before=1&member=romi", "messages&member=keiko&before=1&other=2",
    "session&before=1", "settings&before=1", "snapshot&before=1"]) {
    assert.equal((await call(op)).statusCode, 400);
  }
  assert.equal((await call("message&before=1", "POST")).statusCode, 400);
  assert.equal((await call("messages&member=keiko&before=1", "POST")).statusCode, 405);
  assert.equal(sent.length, 0);
});

test("All requests need the portal marker and writes require the exact HTTPS origin", async t => {
  const { call, sent } = await setup(t);
  for (const value of [undefined, "0", "1, 1"]) {
    const options = { headers: { "x-studio-request": value } };
    assert.equal((await call("session", "GET", options)).statusCode, 403);
    assert.equal((await call("logout", "POST", options)).statusCode, 403);
  }
  for (const origin of [undefined, "null", "http://studio.example.invalid", portal + "/", portal + ".other"]) {
    assert.equal((await call("control", "POST", { headers: { origin } })).statusCode, 403);
  }
  assert.equal((await call("session", "GET", { headers: { origin: "https://other.invalid" } })).statusCode, 403);
  const cookie = "__Host-studio=one; __Host-studio=two";
  assert.equal((await call("session", "GET", { headers: { cookie } })).statusCode, 400);
  assert.equal(sent.length, 0);
});

test("The 12 KiB limit applies to declared, parsed, and streamed UTF-8 JSON bytes", async t => {
  const { call, sent } = await setup(t);
  const exact = JSON.stringify({ a: "é".repeat((12288 - 8) / 2) });
  assert.equal(Buffer.byteLength(exact), 12288);
  for (const content of [undefined, "text/plain", "application/jsonp", "application/json; charset=utf-16"]) {
    assert.equal((await call("message", "POST", { headers: { "content-type": content } })).statusCode, 415);
  }
  for (const body of ["", "[1]", "null", "{", Buffer.from([0xff])]) {
    assert.equal((await call("message", "POST", { body })).statusCode, 400);
  }
  for (const options of [{ body: { a: "é".repeat(6141) } }, { headers: { "content-length": "12289" } },
    { chunks: [Buffer.from(exact), Buffer.from(" ")] }]) {
    assert.equal((await call("message", "POST", options)).statusCode, 413);
  }
  assert.equal(sent.length, 0);
  assert.equal((await call("message", "POST", { chunks: [Buffer.from(exact)] })).statusCode, 200);
  assert.equal(sent[0].body.length, 12288);
});

test("Invalid origin or gateway configuration fails closed without contacting the backend", async t => {
  const { call, sent } = await setup(t);
  for (const name of ["STUDIO_PORTAL_ORIGIN", "STUDIO_BACKEND_ORIGIN", "STUDIO_GATEWAY_KEY"]) {
    const original = process.env[name];
    for (const invalid of name === "STUDIO_GATEWAY_KEY" ? ["", "x".repeat(42), key + "="] :
      ["", "http://plain.invalid", backend + "/", backend + "/path", "https://user@other.invalid", backend + "?q"]) {
      process.env[name] = invalid;
      assert.equal((await call("session")).statusCode, 503);
    }
    process.env[name] = original;
  }
  assert.equal(sent.length, 0);
});

test("Application statuses survive but redirects and failed transports never replay writes or leak details", async t => {
  let upstream;
  const { call, sent } = await setup(t, () => upstream());
  for (const status of [401, 403, 409, 428, 429]) {
    upstream = () => Response.json({ error: "Try again." }, { status });
    const response = await call("control", "POST");
    assert.equal(response.statusCode, status);
    assert.deepEqual(response.data, { error: "Try again." });
  }
  for (const make of [() => Response.redirect("https://other.invalid"), () => new Response(key),
    () => Response.json({ detail: key }, { status: 500 }), () => { throw Error(key); }]) {
    upstream = make;
    const response = await call("save-key", "POST");
    assert.equal(response.statusCode, 502);
    assert.ok(!JSON.stringify(response).includes(key));
    assert.equal(response.headers.location, undefined);
  }
  assert.equal(sent.length, 9);
});

test("Static portal publishes only the six assets and restricts Google resources to sign-in", t => {
  const read = name => JSON.parse(readFileSync(path.join(__dirname, "../portal", name), "utf8"));
  const config = read("vercel.json");
  assert.equal(config.outputDirectory, "public");
  assert.equal(config.buildCommand, "npm run build");
  const cwd = mkdtempSync(path.join(tmpdir(), "studio-portal-build-"));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const assets = ["app.js", "index.html", "signin.html", "signin.js", "style.css", "syscoin.svg"];
  for (const file of [...assets, ".env", "studio.mjs", "other.js", "app.js.map", "vercel.json"]) {
    writeFileSync(path.join(cwd, file), "fixture");
  }
  execFileSync("/bin/sh", ["-c", read("package.json").scripts.build], { cwd, env: { PATH: "/usr/bin:/bin" } });
  assert.deepEqual(readdirSync(path.join(cwd, config.outputDirectory)).sort(), assets);
  for (const route of ["/", "/index.html", "/signin.html", "/api/studio"]) {
    const headers = config.headers.filter(rule => new RegExp("^" + rule.source + "$").test(route))
      .flatMap(rule => rule.headers);
    const policies = headers.filter(h => h.key === "Content-Security-Policy");
    assert.equal(policies.length, 1);
    const policy = policies[0].value;
    assert.ok(!policy.includes("unsafe-inline") && !policy.includes("unsafe-eval"));
    assert.match(policy, /frame-ancestors 'none'/);
    assert.equal(policy.includes("accounts.google.com"), route === "/signin.html");
    if (route === "/signin.html") {
      assert.ok(policy.includes("style-src 'self' https://accounts.google.com/gsi/style;"));
      assert.ok(policy.includes("https://accounts.google.com/gsi/client"));
      assert.ok(headers.some(h => h.key === "Cross-Origin-Opener-Policy" && h.value === "same-origin-allow-popups"));
    }
  }
});
