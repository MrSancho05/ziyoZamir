# 📊 Jonli Dashboard: Cloudflare tunnel va avtomatik URL sinxronizatsiyasi

The dashboard (Telegram Mini App) is served by the bot process itself: aiohttp on `0.0.0.0:8080`
(`WEBAPP_HOST` / `WEBAPP_PORT`). Telegram only opens **https** Mini Apps, so a Cloudflare tunnel
publishes the local port.

## Why `net::ERR_NAME_NOT_RESOLVED` happened

A *quick tunnel* (`cloudflared tunnel --url http://127.0.0.1:8080`) gets a **new random**
`https://<words>.trycloudflare.com` hostname every time `ziyo_tunnel` restarts (reboot, crash,
cloudflared update). Telegram kept opening the old hostname, which no longer resolves.

The fix has three layers:

1. **The bot reads the URL at runtime.** `app/config.py:get_active_webapp_url()` is called by every
   📊 button. It reads `data/webapp_url.txt`, then `WEBAPP_URL` in `.env`, then the startup value.
   A background watcher re-applies the chat Menu buttons (`setChatMenuButton`) whenever the URL
   changes, with no restart needed.
2. **`scripts/sync_tunnel_url.sh`** finds the current tunnel URL in `journalctl -u ziyo_tunnel` and
   checks `<url>/healthz`. If the URL changed, it:
   - updates `.env` and `data/webapp_url.txt` atomically;
   - calls Telegram `setChatMenuButton` (the token is never printed);
   - restarts `ziyo_bot`, which at startup resets the bot-wide Menu button to the command list and sets the
     Dashboard button only in Boss and Admin chats.
3. **The dashboard page handles network failures.** Requests time out after 15 s. An offline banner
   with **Qayta urinish** keeps the last data on screen. The page is served with
   `Cache-Control: no-store`.

## Endpoints

| Path | Auth | Purpose |
|---|---|---|
| `GET /healthz` | none | `{"status": "ok", "service": "ziyo_dashboard"}`, used by the tunnel check |
| `GET /`, `GET /dashboard` | none (static page, no data) | `dashboard.html`, sent with `no-store` |
| `GET /api/*` | Telegram `initData` (HMAC) | data |

## Install the 2-minute timer (Oracle Linux)

**Automatic:** the unit files live in `deploy/systemd/`. Every deploy (`.github/workflows/deploy.yml`, on push to
`main`) copies them to `/etc/systemd/system/` only when they changed, then runs `systemctl enable --now
ziyo_tunnel_sync.timer`. It skips the install if the `ziyo_tunnel` service does not exist. The first sync runs
90 seconds after the timer starts.

**Manual** (the same units, if you are not using the workflow):

```bash
sudo chmod +x /home/opc/ziyoZamir/scripts/sync_tunnel_url.sh
```

`/etc/systemd/system/ziyo_tunnel_sync.service`:

```ini
[Unit]
Description=Ziyo Zamir: sync Cloudflare quick-tunnel URL to the bot
After=network-online.target ziyo_tunnel.service
Wants=network-online.target

[Service]
Type=oneshot
Environment=APP_DIR=/home/opc/ziyoZamir
Environment=PORT=8080
ExecStart=/home/opc/ziyoZamir/scripts/sync_tunnel_url.sh
TimeoutStartSec=180
```

`/etc/systemd/system/ziyo_tunnel_sync.timer`:

```ini
[Unit]
Description=Run ziyo_tunnel_sync every 2 minutes

[Timer]
OnBootSec=60
OnUnitActiveSec=2min
AccuracySec=15s
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
```

```bash
sudo systemctl enable --now ziyo_tunnel_sync.timer
```

```bash
systemctl list-timers ziyo_tunnel_sync.timer
```

```bash
journalctl -u ziyo_tunnel_sync -n 50 --no-pager
```

Manual run and checks:

```bash
sudo /home/opc/ziyoZamir/scripts/sync_tunnel_url.sh --dry-run
```

```bash
sudo /home/opc/ziyoZamir/scripts/sync_tunnel_url.sh --force
```

```bash
curl -s http://127.0.0.1:8080/healthz
```

The script is idempotent: when the URL has not changed, it only checks health and exits without
restarting anything. It runs as root (the service has no `User=`), so it can read `.env`, use
`journalctl` and restart services.

## Recommended: switch to a Named Tunnel (permanent URL)

A quick tunnel is only for testing; Cloudflare gives no uptime guarantee for it. A **named tunnel**
on your own domain keeps the same hostname forever, so the sync timer becomes unnecessary.

```bash
cloudflared tunnel login
```

```bash
cloudflared tunnel create ziyo-dashboard
```

```bash
cloudflared tunnel route dns ziyo-dashboard dash.example.uz
```

`/etc/cloudflared/config.yml`:

```yaml
tunnel: ziyo-dashboard
credentials-file: /root/.cloudflared/<TUNNEL-ID>.json
ingress:
  - hostname: dash.example.uz
    service: http://127.0.0.1:8080
  - service: http_status:404
```

Then:

- Point `ziyo_tunnel.service` at `cloudflared tunnel run ziyo-dashboard`.
- Set `WEBAPP_URL=https://dash.example.uz/dashboard` in `.env`.
- Delete `data/webapp_url.txt`.
- Disable the timer:

```bash
sudo systemctl disable --now ziyo_tunnel_sync.timer
```

Also set the same domain in BotFather → *Bot Settings → Configure Mini App*, if you use a Main Mini App.
