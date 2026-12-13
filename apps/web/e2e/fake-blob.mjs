// A stand-in for the Vercel Blob API, for the end-to-end test only. Files are
// kept in memory and served from /files/<pathname>.
//
// Two listeners share them. The web app's head() and del() and the AI
// service's slide uploads use plain HTTP on :4010 (VERCEL_BLOB_API_URL). The
// browser streams its upload, which Chrome allows only over HTTP/2, so it uses
// HTTPS on :4011 (NEXT_PUBLIC_VERCEL_BLOB_API_URL, fixed at build time), with
// a self-signed certificate made by openssl on each start.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createSecureServer } from "node:http2";
import { tmpdir } from "node:os";
import { join } from "node:path";

const PORT = 4010;
const TLS_PORT = 4011;
const ORIGIN = `http://127.0.0.1:${PORT}`;
const files = new Map(); // pathname -> { body, contentType, uploadedAt }

const fileUrl = (pathname) => `${ORIGIN}/files/${pathname}`;
const pathOf = (urlOrPathname) =>
  urlOrPathname.startsWith(`${ORIGIN}/files/`) ? urlOrPathname.slice(`${ORIGIN}/files/`.length) : urlOrPathname;

function describe(pathname) {
  const f = files.get(pathname);
  return {
    url: fileUrl(pathname),
    downloadUrl: `${fileUrl(pathname)}?download=1`,
    pathname,
    size: f.body.length,
    contentType: f.contentType,
    contentDisposition: `inline; filename="${pathname.split("/").pop()}"`,
    cacheControl: "public, max-age=2592000",
    uploadedAt: f.uploadedAt,
    etag: `"${f.body.length}"`,
  };
}

function handle(req, res) {
  const cors = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, PUT, POST, OPTIONS",
    // A wildcard doesn't cover Authorization, so echo what the browser asks for.
    "Access-Control-Allow-Headers": req.headers["access-control-request-headers"] ?? "*",
  };
  const json = (status, body) => {
    res.writeHead(status, { "Content-Type": "application/json", ...cors });
    res.end(JSON.stringify(body));
  };
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    const url = new URL(req.url ?? "/", ORIGIN);
    const body = Buffer.concat(chunks);
    if (req.method === "OPTIONS") {
      res.writeHead(204, cors);
      return res.end();
    }
    if (url.pathname === "/health") return json(200, { ok: true });
    if (req.method === "PUT" && url.pathname === "/api/blob/") {
      const pathname = url.searchParams.get("pathname");
      const contentType = req.headers["x-content-type"] ?? "application/octet-stream";
      files.set(pathname, { body, contentType, uploadedAt: new Date().toISOString() });
      return json(200, describe(pathname));
    }
    if (req.method === "GET" && url.pathname === "/api/blob") {
      const pathname = pathOf(url.searchParams.get("url") ?? "");
      if (!files.has(pathname)) return json(404, { error: { code: "not_found", message: "not found" } });
      return json(200, describe(pathname));
    }
    if (req.method === "POST" && url.pathname === "/api/blob/delete") {
      for (const u of JSON.parse(body.toString()).urls ?? []) files.delete(pathOf(u));
      return json(200, {});
    }
    if (req.method === "GET" && url.pathname.startsWith("/files/")) {
      const f = files.get(decodeURIComponent(url.pathname.slice("/files/".length)));
      if (!f) return json(404, { error: { code: "not_found", message: "not found" } });
      res.writeHead(200, { "Content-Type": f.contentType, ...cors });
      return res.end(f.body);
    }
    return json(404, { error: { code: "unknown_error", message: `fake blob: no route for ${req.method} ${url.pathname}` } });
  });
}

const dir = mkdtempSync(join(tmpdir(), "fake-blob-"));
execFileSync("openssl", [
  "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
  "-keyout", join(dir, "key.pem"), "-out", join(dir, "cert.pem"),
], { stdio: "ignore" });
const tls = { key: readFileSync(join(dir, "key.pem")), cert: readFileSync(join(dir, "cert.pem")) };

createSecureServer({ ...tls, allowHTTP1: true }, handle).listen(TLS_PORT, "127.0.0.1");
createServer(handle).listen(PORT, "127.0.0.1", () => console.log(`fake blob on ${PORT} and ${TLS_PORT}`));
