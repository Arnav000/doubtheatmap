// A stand-in for Cloudinary's API, for the end-to-end test only. The app
// reaches it through CLOUDINARY_API_PREFIX: the browser's signed upload and
// the server's Admin API check. Every upload is a 2-page PDF. Slide images
// (res.cloudinary.com) are served by the test itself, with page.route.
//
// HTTPS, because the Cloudinary SDK calls its API with Node's https module
// only. The certificate is self-signed, made by openssl on each start into a
// temp folder, and trusted only by the test's own processes.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { createServer } from "node:https";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "fake-cloudinary-"));
execFileSync("openssl", [
  "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
  "-keyout", join(dir, "key.pem"), "-out", join(dir, "cert.pem"),
], { stdio: "ignore" });
const tls = { key: readFileSync(join(dir, "key.pem")), cert: readFileSync(join(dir, "cert.pem")) };

const PORT = Number(process.env.FAKE_CLOUDINARY_PORT ?? 4010);
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "*",
};

createServer(tls, (req, res) => {
  const json = (status, body) => {
    res.writeHead(status, { "Content-Type": "application/json", ...CORS });
    res.end(JSON.stringify(body));
  };
  req.resume(); // the upload body is not needed
  req.on("end", () => {
    const url = new URL(req.url ?? "/", "http://fake");
    if (req.method === "OPTIONS") return json(204, {});
    if (url.pathname === "/health") return json(200, { ok: true });
    if (req.method === "POST" && url.pathname.endsWith("/image/upload")) return json(200, { ok: true });
    if (req.method === "GET" && url.pathname.includes("/resources/image/upload/")) {
      return json(200, { format: "pdf", bytes: 120_000, pages: 2 });
    }
    if (req.method === "POST" && url.pathname.endsWith("/image/destroy")) return json(200, { result: "ok" });
    return json(404, { error: { message: `fake cloudinary: no route for ${req.method} ${url.pathname}` } });
  });
}).listen(PORT, "127.0.0.1", () => console.log(`fake cloudinary on ${PORT}`));
