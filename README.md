---
title: Televisor Server
emoji: 📺
colorFrom: red
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
---

# Televisor Server 📺

Servidor de listas M3U y resolución HLS, desplegado en Vercel.

Producción: `https://televisor-server.vercel.app`.

## Auditoría reproducible

Requiere Python 3, curl y ffprobe. Comprueba cada manifiesto, descarga un
fragmento completo, identifica resolución y pistas de audio, vuelve a consultar
la señal para comprobar su avance y valida el PNG de cada canal.

```sh
python3 scripts/audit-streams.py \
  --url 'https://televisor-server.vercel.app/lista.m3u?key=TU_API_KEY' \
  --output /tmp/televisor-audit --workers 6 --timeout 10
```

Produce un informe HTML y datos JSON. Los tiempos pertenecen al punto de
medición; el tiempo de respuesta HTTP no equivale al tiempo hasta la primera
imagen. Una muestra de video activa no garantiza disponibilidad futura ni la
identidad de un canal de eventos. Las entradas sin fuente verificada se
conservan identificadas y no se sustituyen por otra programación.

## Rutas disponibles

Todas las rutas requieren autenticación con `?key=TU_API_KEY` o header `X-API-Key`.

| Ruta | Descripción |
|---|---|
| `/lista.m3u` | Lista completa de canales |
| `/deportes.m3u` | Solo canales deportivos |
| `/peru.m3u` | Solo canales peruanos |
| `/eventos.m3u` | Eventos en vivo de pirlotv.la divididos por partido (auto-actualizado) |
| `/live.m3u8?slug=espn` | Stream directo con auto-renovación |
| `/health` | Health check |

## Cómo usar en reproductores

### En VLC
```text
Media → Abrir emisión de red → https://TU-ESPACIO.hf.space/eventos.m3u?key=televisor2024
```

### En Smart TV (TiViMate, IPTV Smarters)
```text
URL M3U: https://TU-ESPACIO.hf.space/lista.m3u?key=televisor2024
```
