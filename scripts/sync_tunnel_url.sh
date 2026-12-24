#!/usr/bin/env bash
# 📊 Ziyo Zamir — Cloudflare quick-tunnel URL sinxronizatsiyasi (Oracle Linux, systemd).
#
# Quick tunnel (`cloudflared tunnel --url http://127.0.0.1:8080`) har qayta ishga tushganda YANGI
# https://<random>.trycloudflare.com manzil beradi. Eski manzil Telegram'da qolib ketsa, Dashboard
# «net::ERR_NAME_NOT_RESOLVED» bilan ochilmaydi. Bu skript (idempotent — necha marta ishlasa ham xavfsiz):
#   1. lokal dashboard serverini tekshiradi:  http://127.0.0.1:8080/healthz
#   2. ziyo_tunnel faol bo'lmasa — qayta ishga tushiradi
#   3. journalctl -u ziyo_tunnel dan eng oxirgi https://…trycloudflare.com manzilni oladi
#   4. <url>/healthz 200 qaytarishini tekshiradi (DNS tarqalishini kutadi)
#   5. manzil O'ZGARGAN bo'lsa:
#        • .env dagi WEBAPP_URL=<url>/dashboard ni atomar yangilaydi (boshqa qatorlarga tegmaydi)
#        • data/webapp_url.txt ni yozadi (bot uni qayta ishga tushmasdan ham o'qiydi)
#        • Telegram UMUMIY Menu tugmasini oddiy buyruqlar menyusiga qaytaradi (Dashboard — faqat Boss/Admin da);
#          BOT_TOKEN hech qachon chiqarilmaydi
#        • ziyo_bot ni qayta ishga tushiradi (Boss/Admin uchun shaxsiy Menu tugmalari ham yangilanadi)
#
# Foydalanish:  sudo /home/opc/ziyoZamir/scripts/sync_tunnel_url.sh [--force] [--dry-run]
# O'zgaruvchilar: APP_DIR, PORT, BOT_SERVICE, TUNNEL_SERVICE, HEALTH_TRIES.
set -Eeuo pipefail
umask 077

APP_DIR="${APP_DIR:-/home/opc/ziyoZamir}"
PORT="${PORT:-8080}"
BOT_SERVICE="${BOT_SERVICE:-ziyo_bot}"
TUNNEL_SERVICE="${TUNNEL_SERVICE:-ziyo_tunnel}"
HEALTH_TRIES="${HEALTH_TRIES:-12}"
ENV_FILE="$APP_DIR/.env"
URL_FILE="$APP_DIR/data/webapp_url.txt"
FORCE=0
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Noma'lum parametr: $arg" >&2; exit 2 ;;
  esac
done

log() { printf '%s [sync_tunnel] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { log "XATO: $*"; exit 1; }

SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then SUDO="sudo -n"; fi

http_code() {  # $1 = URL -> HTTP status kodi ("000" — ulanib bo'lmadi)
  curl -s -o /dev/null -w '%{http_code}' --max-time 8 "$1" 2>/dev/null || printf '000'
}

# ---- 1. lokal dashboard ----
LOCAL_CODE="$(http_code "http://127.0.0.1:${PORT}/healthz")"
if [ "$LOCAL_CODE" != "200" ]; then
  log "Lokal dashboard javob bermadi (http://127.0.0.1:${PORT}/healthz -> ${LOCAL_CODE}); ${BOT_SERVICE} qayta ishga tushiriladi"
  if [ "$DRY_RUN" -eq 0 ]; then
    $SUDO systemctl restart "$BOT_SERVICE" || die "${BOT_SERVICE} ni qayta ishga tushirib bo'lmadi"
    sleep 6
    LOCAL_CODE="$(http_code "http://127.0.0.1:${PORT}/healthz")"
    [ "$LOCAL_CODE" = "200" ] || log "Ogohlantirish: lokal healthz hali ham ${LOCAL_CODE}"
  fi
fi

# ---- 2. tunnel xizmati ----
TUNNEL_RESTARTED=0
if ! systemctl is-active --quiet "$TUNNEL_SERVICE"; then
  log "${TUNNEL_SERVICE} faol emas — qayta ishga tushiriladi"
  if [ "$DRY_RUN" -eq 0 ]; then
    $SUDO systemctl restart "$TUNNEL_SERVICE" || die "${TUNNEL_SERVICE} ni ishga tushirib bo'lmadi"
    TUNNEL_RESTARTED=1
  fi
fi

# ---- 3. joriy tunnel manzili (journalctl) ----
find_url() {
  $SUDO journalctl -u "$TUNNEL_SERVICE" --no-pager -o cat -n 400 2>/dev/null \
    | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -n 1 || true
}
URL=""
for _ in $(seq 1 15); do
  URL="$(find_url)"
  [ -n "$URL" ] && break
  sleep 2
done
[ -n "$URL" ] || die "journalctl -u ${TUNNEL_SERVICE} da trycloudflare.com manzili topilmadi"
case "$URL" in https://*.trycloudflare.com) ;; *) die "Kutilmagan manzil formati: $URL" ;; esac

# ---- 4. tashqi healthz ----
PUBLIC_CODE="000"
for i in $(seq 1 "$HEALTH_TRIES"); do
  PUBLIC_CODE="$(http_code "${URL}/healthz")"
  [ "$PUBLIC_CODE" = "200" ] && break
  sleep 5
done
if [ "$PUBLIC_CODE" != "200" ]; then
  if [ "$TUNNEL_RESTARTED" -eq 0 ] && [ "$DRY_RUN" -eq 0 ]; then
    log "${URL}/healthz -> ${PUBLIC_CODE}; tunnel qayta ishga tushiriladi (keyingi ishga tushishda yangi manzil olinadi)"
    $SUDO systemctl restart "$TUNNEL_SERVICE" || true
  fi
  die "${URL}/healthz 200 qaytarmadi (${PUBLIC_CODE}); hech narsa o'zgartirilmadi"
fi
log "Tunnel ishlayapti: ${URL} (healthz 200)"

NEW_WEBAPP_URL="${URL}/dashboard"
CURRENT=""
[ -f "$URL_FILE" ] && CURRENT="$(head -n 1 "$URL_FILE" | tr -d '[:space:]')"
if [ -z "$CURRENT" ] && [ -f "$ENV_FILE" ]; then
  CURRENT="$(grep -E '^[[:space:]]*WEBAPP_URL=' "$ENV_FILE" | tail -n 1 | cut -d= -f2- | tr -d '[:space:]"'"'" || true)"
fi
if [ "$CURRENT" = "$NEW_WEBAPP_URL" ] && [ "$FORCE" -eq 0 ]; then
  log "Manzil o'zgarmagan — hech narsa qilinmaydi"
  exit 0
fi
log "Manzil yangilanadi: ${CURRENT:-none} -> ${NEW_WEBAPP_URL}"
if [ "$DRY_RUN" -eq 1 ]; then log "--dry-run: o'zgartirishlar qo'llanmadi"; exit 0; fi

# ---- 5a. .env (atomar: vaqtinchalik fayl + mv, ruxsatlar saqlanadi) ----
[ -f "$ENV_FILE" ] || die ".env topilmadi: $ENV_FILE"
TMP_ENV="$(mktemp "${ENV_FILE}.XXXXXX")"
trap 'rm -f "$TMP_ENV" "${TMP_URL:-}"' EXIT
if grep -qE '^[[:space:]]*WEBAPP_URL=' "$ENV_FILE"; then
  awk -v url="$NEW_WEBAPP_URL" '
    /^[[:space:]]*WEBAPP_URL=/ { if (!done) { print "WEBAPP_URL=" url; done = 1 }; next }
    { print }' "$ENV_FILE" > "$TMP_ENV"
else
  cat "$ENV_FILE" > "$TMP_ENV"
  [ -z "$(tail -c 1 "$ENV_FILE")" ] || printf '\n' >> "$TMP_ENV"
  printf 'WEBAPP_URL=%s\n' "$NEW_WEBAPP_URL" >> "$TMP_ENV"
fi
chmod --reference="$ENV_FILE" "$TMP_ENV" 2>/dev/null || chmod 600 "$TMP_ENV"
chown --reference="$ENV_FILE" "$TMP_ENV" 2>/dev/null || true
mv -f "$TMP_ENV" "$ENV_FILE"

# ---- 5b. data/webapp_url.txt (atomar) ----
mkdir -p "$(dirname "$URL_FILE")"
TMP_URL="$(mktemp "${URL_FILE}.XXXXXX")"
printf '%s\n' "$NEW_WEBAPP_URL" > "$TMP_URL"
chmod 644 "$TMP_URL"
chown --reference="$(dirname "$URL_FILE")" "$TMP_URL" 2>/dev/null || true
mv -f "$TMP_URL" "$URL_FILE"
log ".env va data/webapp_url.txt yangilandi"

# ---- 5c. Umumiy (chat_id siz) Menu tugmasi = buyruqlar: bu yerda Dashboard qo'yilsa, uni Ishchi va Skladchi ham
#      ko'rardi. Boss/Admin tugmasini bot o'zi har chatga alohida qo'yadi. Token faqat curl ning stdin konfiguratsiyasida
BOT_TOKEN_VALUE="$(grep -E '^[[:space:]]*BOT_TOKEN=' "$ENV_FILE" | tail -n 1 | cut -d= -f2- | tr -d '[:space:]"'"'" || true)"
if [ -n "$BOT_TOKEN_VALUE" ]; then
  BODY='{"menu_button":{"type":"commands"}}'
  # URL (token bilan) protsesslar ro'yxatida (ps) ko'rinmasligi uchun `--config -` orqali beriladi; javob chiqarilmaydi
  RESP="$(printf 'url = "https://api.telegram.org/bot%s/setChatMenuButton"\n' "$BOT_TOKEN_VALUE" \
          | curl -s --max-time 15 --config - -H 'Content-Type: application/json' -d "$BODY" 2>/dev/null || true)"
  if printf '%s' "$RESP" | grep -q '"ok":true'; then
    log "Umumiy Menu tugmasi: buyruqlar (Dashboard faqat Boss/Admin da)"
  else
    log "Ogohlantirish: setChatMenuButton muvaffaqiyatsiz (bot qayta ishga tushganda baribir yangilanadi)"
  fi
else
  log "Ogohlantirish: .env da BOT_TOKEN topilmadi — setChatMenuButton o'tkazib yuborildi"
fi
unset BOT_TOKEN_VALUE RESP BODY

# ---- 5d. bot qayta ishga tushadi (Boss/Admin shaxsiy Menu tugmalari yangi manzil bilan) ----
$SUDO systemctl restart "$BOT_SERVICE" || die "${BOT_SERVICE} ni qayta ishga tushirib bo'lmadi"
sleep 4
if systemctl is-active --quiet "$BOT_SERVICE"; then
  log "${BOT_SERVICE} qayta ishga tushdi — Dashboard: ${NEW_WEBAPP_URL}"
else
  die "${BOT_SERVICE} faol emas — journalctl -u ${BOT_SERVICE} ni tekshiring"
fi
