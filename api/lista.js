import { checkAuth, getBaseUrl, generateM3U } from "./_core.js";

export default function handler(req, res) {
  if (!checkAuth(req)) {
    return res.status(401).send("401 Unauthorized — pasa ?key=TU_API_KEY\n");
  }

  const url = new URL(req.url, "http://localhost");
  const forceDirect = url.searchParams.get("direct") === "1";
  const baseUrl = getBaseUrl(req);
  const apiKey = process.env.API_KEY || "televisor2024";
  const m3u = generateM3U(null, baseUrl, apiKey, forceDirect);

  res.setHeader("Content-Type", "application/x-mpegurl; charset=utf-8");
  // The catalog changes on deployment, not at the live segment cadence. CDN
  // caching avoids a function cold start when the TV refreshes its channel list.
  res.setHeader("Cache-Control", "private, max-age=0, must-revalidate");
  res.setHeader("Vercel-CDN-Cache-Control", "public, s-maxage=60");
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.status(200).send(m3u);
}
