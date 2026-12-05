// api/live.js — Live stream resolver for auto-renovating sports and regional channels

import { checkAuth, fetchLiveStreamM3U8, getBaseUrl } from "./_core.js";
import { proxySegment } from "./segment.js";

export default async function handler(req, res) {
  if (!checkAuth(req)) {
    return res.status(401).send("401 Unauthorized — pasa ?key=TU_API_KEY\n");
  }

  const url = new URL(req.url, "http://localhost");
  if (url.searchParams.has("url")) return proxySegment(req, res);
  const slug = url.searchParams.get("slug");
  const stream = url.searchParams.get("stream");
  const target = stream || slug;

  if (!target) {
    return res.status(400).send("Falta ?slug=canal o ?stream=H94\n");
  }

  const forwarded = req.headers["x-forwarded-for"] || "";
  const clientIp = forwarded.split(",")[0].trim() || req.socket?.remoteAddress || "127.0.0.1";

  try {
    const m3u8Content = await fetchLiveStreamM3U8(
      target,
      clientIp,
      null, // Direct high-speed CDN delivery to Smart TVs (no Vercel bandwidth proxying)
      process.env.API_KEY || "televisor2024",
    );
    res.setHeader("Content-Type", "application/vnd.apple.mpegurl; charset=utf-8");
    res.setHeader("Access-Control-Allow-Origin", "*");
    // Media playlists must follow the live edge. CDN and function-level stale
    // windows accumulate and can outlive the upstream's segment retention.
    res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0");
    res.setHeader("CDN-Cache-Control", "no-store");
    res.setHeader("Vercel-CDN-Cache-Control", "no-store");
    res.setHeader("Pragma", "no-cache");
    res.setHeader("Expires", "0");
    res.status(200).send(m3u8Content);
  } catch (err) {
    res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate");
    res.status(502).send(`Error resolviendo stream ${target}: ${err.message}\n`);
  }
}
