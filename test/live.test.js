import test from "node:test";
import assert from "node:assert/strict";
import {
  CHANNELS,
  generateM3U,
  resolveHlsStream,
  resolveHlsStreamWithFallback,
  resolveStreamTPM3U8,
} from "../api/_core.js";

function mediaPlaylist(sequence, count = 8) {
  return [
    "#EXTM3U",
    "#EXT-X-VERSION:3",
    `#EXT-X-MEDIA-SEQUENCE:${sequence}`,
    "#EXT-X-TARGETDURATION:3",
    ...Array.from({ length: count }, (_, index) => [
      "#EXTINF:2.9,",
      `segment-${sequence + index}.ts`,
    ]).flat(),
  ].join("\n");
}

test("direct HLS preserves upstream sequence and reuses the variant URL", async () => {
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let now = 1000;
  let sequence = 100;
  const calls = [];
  Date.now = () => now;
  globalThis.fetch = async (url) => {
    calls.push(url);
    if (url === "https://origin.example/master.m3u8") {
      return new Response("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000\nvariant.m3u8");
    }
    assert.equal(url, "https://origin.example/variant.m3u8");
    return new Response(mediaPlaylist(sequence));
  };

  try {
    const first = await resolveHlsStream("https://origin.example/master.m3u8", "test-direct-sequence");
    assert.match(first, /#EXT-X-MEDIA-SEQUENCE:101\n/);
    assert.match(first, /https:\/\/origin\.example\/segment-106\.ts/);
    assert.doesNotMatch(first, /segment-107\.ts/);
    assert.doesNotMatch(first, /#EXT-X-START/);
    assert.equal(calls.length, 2);

    now = 3000;
    sequence = 108;
    const second = await resolveHlsStream("https://origin.example/master.m3u8", "test-direct-sequence");
    assert.match(second, /#EXT-X-MEDIA-SEQUENCE:109\n/);
    assert.equal(calls.length, 3);
    assert.equal(calls[2], "https://origin.example/variant.m3u8");
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
  }
});

test("expired variant falls back to a fresh master playlist", async () => {
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let now = 1000;
  let variantFails = false;
  const calls = [];
  Date.now = () => now;
  globalThis.fetch = async (url) => {
    calls.push(url);
    if (url === "https://origin.example/fallback.m3u8") {
      return new Response("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000\nfallback-variant.m3u8");
    }
    assert.equal(url, "https://origin.example/fallback-variant.m3u8");
    if (variantFails) {
      variantFails = false;
      return new Response("Not found", { status: 404 });
    }
    return new Response(mediaPlaylist(200, 4));
  };

  try {
    await resolveHlsStream("https://origin.example/fallback.m3u8", "test-direct-fallback");
    now = 3000;
    variantFails = true;
    const refreshed = await resolveHlsStream("https://origin.example/fallback.m3u8", "test-direct-fallback");
    assert.match(refreshed, /#EXT-X-MEDIA-SEQUENCE:200\n/);
    assert.deepEqual(calls.slice(-3), [
      "https://origin.example/fallback-variant.m3u8",
      "https://origin.example/fallback.m3u8",
      "https://origin.example/fallback-variant.m3u8",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
  }
});

test("direct HLS uses its next source when the primary fails", async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url) => {
    calls.push(url);
    if (url === "https://primary.example/master.m3u8") {
      return { ok: false, status: 503, url, text: async () => "Unavailable" };
    }
    if (url === "https://backup.example/master.m3u8") {
      return new Response("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=3000000\nvideo/1080.m3u8");
    }
    assert.equal(url, "https://backup.example/video/1080.m3u8");
    return new Response(mediaPlaylist(300, 4));
  };

  try {
    const result = await resolveHlsStreamWithFallback([
      "https://primary.example/master.m3u8",
      "https://backup.example/master.m3u8",
    ], "test-source-fallback");
    assert.deepEqual(calls, [
      "https://primary.example/master.m3u8",
      "https://backup.example/master.m3u8",
      "https://backup.example/video/1080.m3u8",
    ]);
    assert.match(result, /#EXT-X-MEDIA-SEQUENCE:300/);
    assert.match(result, /https:\/\/backup\.example\/video\/segment-302\.ts/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("StreamTP rewrites IP-bound fragments through the same-origin proxy", async () => {
  const originalFetch = globalThis.fetch;
  const streamId = "disney-proxy-test";
  globalThis.fetch = async (url) => {
    if (url === `https://streamtp-golden1.click/global1.php?stream=${streamId}`) {
      return new Response('const playbackURL = "https://origin.example/master.m3u8";');
    }
    if (url === "https://origin.example/master.m3u8") {
      return new Response("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000000\nmedia.m3u8");
    }
    assert.equal(url, "https://origin.example/media.m3u8");
    return new Response(mediaPlaylist(400, 2));
  };

  try {
    const raw = await resolveStreamTPM3U8(streamId);
    assert.match(raw, /https:\/\/origin\.example\/segment-401\.ts/);

    const proxied = await resolveStreamTPM3U8(
      streamId,
      "https://televisor.example",
      "secret-key",
    );
    const segmentUrl = proxied
      .split("\n")
      .find((line) => line.startsWith("https://televisor.example/segment.ts?"));
    assert.ok(segmentUrl);
    const parsed = new URL(segmentUrl);
    assert.equal(parsed.searchParams.get("url"), "https://origin.example/segment-400.ts");
    assert.equal(parsed.searchParams.get("ref"), "https://streamtp-golden1.click/");
    assert.equal(parsed.searchParams.get("slug"), streamId);
    assert.equal(parsed.searchParams.get("key"), "secret-key");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("the main playlist gives every channel a same-origin PNG logo", () => {
  const m3u = generateM3U(null, "https://televisor.example", "key");
  const logoLines = m3u.split("\n").filter((line) => line.startsWith("#EXTINF"));
  assert.equal(logoLines.length, CHANNELS.length);
  for (const channel of CHANNELS) {
    const logoVersion = channel.logoVersion ? `?v=${encodeURIComponent(channel.logoVersion)}` : "";
    assert.ok(logoLines.some((line) => line.includes(
      `tvg-chno="${channel.chno}" tvg-logo="https://televisor.example/logos/${channel.chno}.png${logoVersion}"`,
    )));
  }
});

test("dropping an unfinished last fragment does not renumber retained fragments", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(mediaPlaylist(810, 4));
  try {
    const result = await resolveHlsStream("https://sequence.example/live.m3u8", "sequence-tail-regression");
    assert.match(result, /#EXT-X-MEDIA-SEQUENCE:810\n/);
    assert.match(result, /segment-810\.ts/);
    assert.doesNotMatch(result, /segment-813\.ts/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("HLS resource keys and discontinuities survive rewriting", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response([
    "#EXTM3U", "#EXT-X-TARGETDURATION:3", "#EXT-X-MEDIA-SEQUENCE:32",
    '#EXT-X-KEY:METHOD=AES-128,URI="../key.bin"',
    '#EXT-X-MAP:URI="init.mp4"', "#EXT-X-DISCONTINUITY-SEQUENCE:2",
    "#EXT-X-START:TIME-OFFSET=-4.0", "#EXT-X-DISCONTINUITY", "#EXTINF:3,", "seg32.ts",
  ].join("\n"));
  try {
    const result = await resolveHlsStream("https://tags.example/live/index.m3u8", "stateful-tags-regression");
    assert.match(result, /URI="https:\/\/tags.example\/key.bin"/);
    assert.match(result, /URI="https:\/\/tags.example\/live\/init.mp4"/);
    assert.match(result, /#EXT-X-DISCONTINUITY-SEQUENCE:2/);
    assert.match(result, /#EXT-X-DISCONTINUITY\n#EXTINF/);
    assert.doesNotMatch(result, /#EXT-X-START:/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("an upstream outage fails rather than returning an expired live window", async () => {
  const originalFetch = globalThis.fetch;
  const originalNow = Date.now;
  let now = 1000;
  Date.now = () => now;
  globalThis.fetch = async () => new Response(mediaPlaylist(900));
  try {
    await resolveHlsStream("https://outage.example/live.m3u8", "stale-outage-regression");
    now = 5000;
    globalThis.fetch = async () => new Response("offline", { status: 503 });
    await assert.rejects(resolveHlsStream("https://outage.example/live.m3u8", "stale-outage-regression"), /HTTP 503/);
  } finally {
    globalThis.fetch = originalFetch;
    Date.now = originalNow;
  }
});

test("every channel has a unique dial number", () => {
  assert.equal(new Set(CHANNELS.map((channel) => channel.chno)).size, CHANNELS.length);
});
