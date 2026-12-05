#!/usr/bin/env python3
"""Audit the actual M3U, its live windows, media and packaged logos.

Only requests URLs supplied by the playlist/manifest. Does not bypass DRM.
Writes JSON evidence and a standalone HTML report; timings are measurements
from this machine and are not the player's time to first displayed frame.
"""
import argparse
import collections
import concurrent.futures
import datetime
import html
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 TelevisorAudit/1.0"
HOST_LIMITS = collections.defaultdict(lambda: threading.BoundedSemaphore(3))


def request(url, timeout=10, limit=2 * 1024 * 1024):
    with HOST_LIMITS[urllib.parse.urlsplit(url).netloc]:
        with tempfile.TemporaryDirectory(prefix="televisor-audit-") as directory:
            body = os.path.join(directory, "body")
            headers = os.path.join(directory, "headers")
            result = subprocess.run([
                "curl", "-L", "-sS", "--connect-timeout", str(min(4, timeout)),
                "--max-time", str(timeout), "--max-filesize", str(limit),
                "-A", UA, "-D", headers, "-o", body, "-w", "%{json}", url,
            ], text=True, capture_output=True, timeout=timeout + 2)
            if result.returncode:
                raise ValueError(result.stderr.strip()[:220])
            with open(body, "rb") as file:
                data = file.read(limit + 1)
            metadata = json.loads(result.stdout)
            if metadata["http_code"] >= 400:
                detail = data[:160].decode(errors="replace").strip()
                raise ValueError(f'HTTP {metadata["http_code"]}: {detail}')
            with open(headers) as file:
                header_text = file.read()
            return {"url": metadata["url_effective"], "http": metadata["http_code"],
                    "first_ms": round(metadata["time_starttransfer"] * 1000, 1),
                    "total_ms": round(metadata["time_total"] * 1000, 1), "data": data,
                    "headers": dict(re.findall(r"^([^:\n]+): ([^\n]+)$", header_text, re.M))}


def text_request(url, timeout=10):
    response = request(url, timeout)
    text = response["data"].decode("utf-8-sig", errors="replace").strip()
    if not text.startswith("#EXTM3U"):
        raise ValueError("Response is not an M3U playlist")
    return response, text


def parse_catalog(text):
    channels, current = [], None
    for line in text.splitlines():
        if line.startswith("#EXTINF:"):
            current = {"name": line.split(",", 1)[1],
                       "attributes": dict(re.findall(r'([\w-]+)="([^"]*)"', line))}
        elif current and line.strip() and not line.startswith("#"):
            current["url"] = line.strip()
            channels.append(current)
            current = None
    return channels


def media_playlist(url, timeout):
    elapsed = 0
    for _ in range(4):
        response, text = text_request(url, timeout)
        elapsed += response["total_ms"]
        if "#EXT-X-STREAM-INF:" not in text:
            return response, text, elapsed
        variants = []
        pending = None
        for line in text.splitlines():
            if line.startswith("#EXT-X-STREAM-INF:"):
                resolution = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
                bandwidth = re.search(r"(?:^|[:,])BANDWIDTH=(\d+)", line)
                pending = (int(resolution[2]) if resolution else 0,
                           int(bandwidth[1]) if bandwidth else 0)
            elif pending and line.strip() and not line.startswith("#"):
                variants.append((*pending, urllib.parse.urljoin(response["url"], line.strip())))
                pending = None
        if not variants:
            raise ValueError("Master playlist has no variants")
        preferred = [v for v in variants if v[0] <= 1080] or variants
        url = max(preferred)[2]
    raise ValueError("Too many nested master playlists")


def parse_media(text, base):
    segments, duration = [], None
    for line in text.splitlines():
        if line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",")[0])
        elif duration is not None and line.strip() and not line.startswith("#"):
            segments.append({"duration": duration, "url": urllib.parse.urljoin(base, line.strip())})
            duration = None
    match = re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text)
    return segments, int(match[1]) if match else 0


def probe(data):
    with tempfile.NamedTemporaryFile(suffix=".ts") as file:
        file.write(data)
        file.flush()
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                               "stream=codec_type,codec_name,width,height,start_time,duration,r_frame_rate:stream_tags=language",
                               "-of", "json", file.name], capture_output=True, text=True, timeout=10)
        details = json.loads(proc.stdout or "{}")
        streams = details.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        if not video or not video.get("height"):
            raise ValueError("Downloaded fragment has no identifiable video")
        return {"video": video, "audio": audio,
                "probe_warnings": proc.stderr.strip()[:500]}


def audit_channel(channel, timeout):
    row = dict(channel)
    start = time.monotonic()
    try:
        response, text, elapsed = media_playlist(channel["url"], timeout)
        segments, sequence = parse_media(text, response["url"])
        row.update({"manifest_ms": elapsed, "manifest_url": response["url"],
                    "manifest_http": response["http"], "sequence": sequence,
                    "segments": len(segments), "sampled_at": time.time()})
        if not segments:
            raise ValueError("Live playlist is empty")
        row["last_segment"] = segments[-1]["url"]
        if "#EXT-X-ENDLIST" in text:
            row["ended"] = True
        if re.search(r"#EXT-X-KEY:.*METHOD=(?!NONE)", text):
            row.update({"status": "Sin verificar", "error": "Encrypted media requires an authorized player"})
            return row
        # The newest Astra fragment may be an open 188-byte placeholder.
        segment = segments[-2] if len(segments) > 1 else segments[-1]
        media = request(segment["url"], timeout, 16 * 1024 * 1024)
        row.update({"segment_bytes": len(media["data"]), "segment_ms": media["total_ms"],
                    "segment_duration": segment["duration"],
                    "download_ratio": round(media["total_ms"] / max(1, segment["duration"] * 1000), 3)})
        if len(media["data"]) <= 188:
            raise ValueError("Empty or 188-byte media placeholder")
        row.update(probe(media["data"]))
        row["status"] = "Con buffer" if row["download_ratio"] >= 0.8 else "Activo"
    except Exception as error:
        row.update({"status": "Caído", "error": str(error)[:350]})
    row["audit_ms"] = round((time.monotonic() - start) * 1000, 1)
    return row


def audit_continuity(row, timeout):
    try:
        # A repeated playlist inside one segment duration is normal. Wait for a
        # complete publication interval before deciding that a signal is stuck.
        delay = row["sampled_at"] + row.get("segment_duration", 8) + 1 - time.time()
        if delay > 0:
            time.sleep(delay)
        response, text, _ = media_playlist(row["url"], timeout)
        segments, sequence = parse_media(text, response["url"])
        advanced = bool(segments) and (sequence > row["sequence"] or segments[-1]["url"] != row["last_segment"])
        row.update({"continuity": "Avanza" if advanced else "Sin avance observado",
                    "second_sequence": sequence})
        if not advanced:
            row["status"] = "Con buffer"
        if "#EXT-X-ENDLIST" in text:
            row.update({"continuity": "Señal finalizada", "status": "Con buffer"})
    except Exception as error:
        row.update({"continuity": "Falló segunda consulta", "continuity_error": str(error)[:200], "status": "Con buffer"})
    return row


def audit_logo(channel, timeout):
    try:
        response = request(channel["attributes"].get("tvg-logo", ""), timeout, 2 * 1024 * 1024)
        return {"ok": response["data"].startswith(b"\x89PNG\r\n\x1a\n"),
                "http": response["http"], "ms": response["total_ms"]}
    except Exception as error:
        return {"ok": False, "error": str(error)[:150]}


def html_report(report):
    esc = html.escape
    rows = []
    for row in report["channels"]:
        v = row.get("video", {})
        resolution = f'{v.get("width", "?")}×{v.get("height", "?")}' if v else "—"
        language = ", ".join(a.get("tags", {}).get("language", "sin etiqueta") for a in row.get("audio", [])) or "—"
        values = [row["attributes"].get("tvg-chno", ""), row["name"], row["status"],
                  str(row.get("manifest_ms", "—")), str(row.get("segment_ms", "—")),
                  f'{row["segment_bytes"] / 1024:.1f}' if "segment_bytes" in row else "—",
                  resolution, language, row.get("continuity", "—"), row.get("error", row.get("continuity_error", ""))]
        rows.append("<tr>" + "".join(f"<td>{esc(value)}</td>" for value in values) + "</tr>")
    return '<!doctype html><meta charset="utf-8"><title>Auditoría IPTV</title><style>body{font:14px system-ui;margin:24px;color:#18212b}table{border-collapse:collapse;width:100%}th,td{padding:9px;border:1px solid #ddd;text-align:left}th{position:sticky;top:0;background:#e8eef5}tr:nth-child(even){background:#f6f8fa}</style>' + \
        f'<h1>Auditoría IPTV — {esc(report["created_at"])}</h1><p>{len(report["channels"])} canales. {esc(json.dumps(report["summary"],ensure_ascii=False))}</p>' + \
        f'<p>Manifiestos en menos de un segundo: {report.get("manifest_under_1s", 0)}. Video verificado de 720p o superior: {report.get("hd_or_better", 0)}. Video de menos de 720p: {report.get("below_720p", 0)}. Logos válidos: {report["logos_ok"]}.</p>' + \
        '<p>Mediciones puntuales desde la máquina de auditoría. Respuesta del manifiesto y descarga de un fragmento; no equivalen al tiempo hasta la primera imagen en el televisor. “Activo” requiere video identificable; continuidad se comprueba con una segunda consulta. No garantiza ausencia futura de cortes ni la identidad del canal.</p>' + \
        '<table><thead><tr>' + ''.join(f'<th>{x}</th>' for x in ['Dial','Canal','Estado','Manifiesto ms','Fragmento ms','Fragmento KB','Resolución','Audio','Continuidad','Error']) + '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table>'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=10)
    args = parser.parse_args()
    response, text = text_request(args.url, args.timeout)
    channels = parse_catalog(text)
    if not channels:
        raise SystemExit("No channels found")
    rows = [None] * len(channels)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(audit_channel, c, args.timeout): i for i, c in enumerate(channels)}
        for future in concurrent.futures.as_completed(futures):
            i = futures[future]
            rows[i] = future.result()
            row = rows[i]
            print(f'{i + 1}/{len(channels)} {row["attributes"].get("tvg-chno")} {row["status"]} {row["name"]}: {row.get("error", str(row.get("manifest_ms")) + " ms")}', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(audit_continuity, r, args.timeout) for r in rows if "video" in r]
        for future in concurrent.futures.as_completed(futures):
            future.result()
        logos = list(pool.map(lambda c: audit_logo(c, args.timeout), channels))
    for row, logo in zip(rows, logos):
        row["logo"] = logo
    counts = collections.Counter(c["attributes"].get("tvg-chno") for c in channels)
    report = {"created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "playlist_ms": response["total_ms"], "playlist_http": response["http"],
              "duplicates": [n for n, c in counts.items() if c > 1],
              "summary": dict(collections.Counter(r["status"] for r in rows)),
              "logos_ok": sum(l["ok"] for l in logos),
              "manifest_under_1s": sum(r.get("manifest_ms", float("inf")) < 1000 for r in rows),
              "hd_or_better": sum(r.get("video", {}).get("height", 0) >= 720 for r in rows),
              "below_720p": sum(0 < r.get("video", {}).get("height", 0) < 720 for r in rows),
              "channels": rows}
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output + ".json", "w") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    with open(args.output + ".html", "w") as file:
        file.write(html_report(report))
    print(json.dumps({k: v for k, v in report.items() if k != "channels"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
