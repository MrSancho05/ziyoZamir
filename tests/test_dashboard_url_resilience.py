"""v38 Part 1: the dashboard must survive Cloudflare quick-tunnel URL changes.

• get_active_webapp_url(): data/webapp_url.txt > .env WEBAPP_URL > settings; https only, clean «/dashboard».
• every 📊 button reads the URL dynamically; the menu-button watcher re-applies it when it changes.
• /healthz (no auth) -> 200 JSON; / and /dashboard -> Cache-Control: no-store; bind errors are logged and raised.
• scripts/sync_tunnel_url.sh: `bash -n`, and a full run against stubbed systemctl / journalctl / curl:
  .env + data/webapp_url.txt updated atomically, BOT_TOKEN never printed nor passed on the command line,
  idempotent second run.
• dashboard.html: fetch timeouts, «Qayta urinish» banner, initData fallback (no false lock screen).

Run: python tests/test_dashboard_url_resilience.py .   (or pytest)"""
import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = sys.argv[1] if len(sys.argv) > 1 and __import__("os").path.isdir(sys.argv[1] + "/app") else "."
sys.path.insert(0, REPO)
ROOT = Path(REPO).resolve()

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app import config as C  # noqa: E402
from app.core.permissions import Role  # noqa: E402
from app.keyboards import webapp as W  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import web_server as WS  # noqa: E402
from app.services import webapp_menu as WM  # noqa: E402

logging.disable(logging.CRITICAL)
SCRIPT = ROOT / "scripts" / "sync_tunnel_url.sh"


def run(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


class UrlFiles:
    """Points get_active_webapp_url() at temporary files (never the real .env / data/)."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.url_file, self.env_file = d / "data" / "webapp_url.txt", d / ".env"
        self._old = {k: os.environ.get(k) for k in ("ZIYO_WEBAPP_URL_FILE", "ZIYO_ENV_FILE")}
        os.environ["ZIYO_WEBAPP_URL_FILE"], os.environ["ZIYO_ENV_FILE"] = str(self.url_file), str(self.env_file)
        C._URL_CACHE.clear()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        st = path.stat().st_mtime_ns + 1_000_000_000            # guaranteed mtime change for the cache
        os.utime(path, ns=(st, st))

    def close(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        C._URL_CACHE.clear()
        self.tmp.cleanup()


# ============================== 1) runtime URL loader ==============================
class ActiveUrl(unittest.TestCase):
    def setUp(self):
        self.f = UrlFiles()
        self._saved = W._WEBAPP_URL

    def tearDown(self):
        W._WEBAPP_URL = self._saved
        self.f.close()

    def test_normalize(self):
        n = C.normalize_webapp_url
        self.assertEqual(n("https://abc-def.trycloudflare.com"), "https://abc-def.trycloudflare.com/dashboard")
        self.assertEqual(n("https://abc.trycloudflare.com/"), "https://abc.trycloudflare.com/dashboard")
        self.assertEqual(n("https://abc.trycloudflare.com//dashboard/"), "https://abc.trycloudflare.com/dashboard")
        self.assertEqual(n(" 'https://abc.trycloudflare.com/dashboard' "), "https://abc.trycloudflare.com/dashboard")
        self.assertEqual(n("https://x.uz/app//dashboard?x=1#y"), "https://x.uz/app/dashboard")
        for bad in ("", None, "http://abc.trycloudflare.com/dashboard", "abc.trycloudflare.com", "https://",
                    "ftp://x/dashboard"):
            self.assertEqual(n(bad), "", bad)

    def test_priority_file_then_env_then_settings(self):
        g = C.get_active_webapp_url
        self.assertEqual(g("https://settings.example.uz"), "https://settings.example.uz/dashboard")
        self.assertEqual(g(""), "")
        self.f.write(self.f.env_file, "BOT_TOKEN=123:abc\nexport WEBAPP_URL=https://env-one.trycloudflare.com/dashboard\n")
        self.assertEqual(g("https://settings.example.uz"), "https://env-one.trycloudflare.com/dashboard")
        self.f.write(self.f.url_file, "https://file-one.trycloudflare.com/dashboard\n")
        self.assertEqual(g("https://settings.example.uz"), "https://file-one.trycloudflare.com/dashboard")
        # 🔄 the tunnel changed: picked up without a restart
        self.f.write(self.f.url_file, "https://file-two.trycloudflare.com\n")
        self.assertEqual(g("https://settings.example.uz"), "https://file-two.trycloudflare.com/dashboard")
        # invalid file content -> falls back to .env
        self.f.write(self.f.url_file, "http://insecure.example/dashboard\n")
        self.assertEqual(g("https://settings.example.uz"), "https://env-one.trycloudflare.com/dashboard")
        self.f.url_file.unlink()
        self.f.write(self.f.env_file, "WEBAPP_URL=\n")
        self.assertEqual(g("https://settings.example.uz"), "https://settings.example.uz/dashboard")

    def test_every_button_reads_dynamically(self):
        t = get_texts("uz")
        W.set_webapp_url("")
        self.assertFalse(W.webapp_enabled())
        self.assertEqual(W.dashboard_rows(t), [])
        self.f.write(self.f.url_file, "https://first.trycloudflare.com/dashboard")
        self.assertTrue(W.webapp_enabled())
        self.assertEqual(W.dashboard_rows(t)[0][0].web_app.url, "https://first.trycloudflare.com/dashboard?lang=uz")
        self.f.write(self.f.url_file, "https://second.trycloudflare.com/")
        self.assertEqual(W.dashboard_url("ru"), "https://second.trycloudflare.com/dashboard?lang=ru")
        self.assertEqual(W.dashboard_rows(t)[0][0].web_app.url, "https://second.trycloudflare.com/dashboard?lang=uz")
        btn = WM.menu_button_for(Role.BOSS, "uz")
        self.assertEqual(btn.web_app.url, "https://second.trycloudflare.com/dashboard?lang=uz")
        self.assertEqual(WM.menu_button_for(Role.WORKER, "uz").type, "commands")

    def test_missing_url_graceful_message(self):
        W.set_webapp_url("")
        from app.handlers import fallback

        class Msg:
            def __init__(self):
                self.answers = []
                self.chat = SimpleNamespace(id=1)

            async def answer(self, text, **kw):
                self.answers.append(text)
        m, t = Msg(), get_texts("uz")
        self.assertFalse(run(fallback.launch_dashboard(m, t, SimpleNamespace(role=Role.BOSS))))
        self.assertEqual(m.answers, [t["ai_dash_off"]])

    def test_launch_dashboard_uses_current_url(self):
        """Regression: launch_dashboard imported a removed MENU_TEXT and crashed on every «Dashboard» text."""
        W.set_webapp_url("")
        self.f.write(self.f.url_file, "https://now.trycloudflare.com")
        from app.handlers import fallback
        menus, answers = [], []

        class Bot:
            async def set_chat_menu_button(self, chat_id=None, menu_button=None):
                menus.append((chat_id, menu_button.web_app.url))

        class Msg:
            bot, chat = Bot(), SimpleNamespace(id=5)

            async def answer(self, text, reply_markup=None, **kw):
                answers.append((text, reply_markup))
        t = get_texts("uz")
        self.assertTrue(run(fallback.launch_dashboard(Msg(), t, SimpleNamespace(role=Role.BOSS))))
        self.assertEqual(menus, [(5, "https://now.trycloudflare.com/dashboard?lang=uz")])
        kb = answers[0][1]
        self.assertEqual(kb.inline_keyboard[0][0].web_app.url, "https://now.trycloudflare.com/dashboard?lang=uz")

    def test_watcher_resets_menu_buttons_when_url_changes(self):
        W.set_webapp_url("")
        self.f.write(self.f.url_file, "https://one.trycloudflare.com")
        calls = []

        class Bot:
            async def set_chat_menu_button(self, chat_id=None, menu_button=None):
                calls.append((chat_id, getattr(getattr(menu_button, "web_app", None), "url", None)))

        boss = SimpleNamespace(id=7, role=Role.BOSS, lang="uz", is_active=True)
        repo = SimpleNamespace(list_active=lambda: asyncio.sleep(0, result=[boss]))

        async def scenario():
            task = asyncio.create_task(WM.watch_webapp_url(Bot(), repo, interval=0.05))
            await asyncio.sleep(0.2)
            self.f.write(self.f.url_file, "https://two.trycloudflare.com")
            await asyncio.sleep(0.3)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        run(scenario())
        self.assertEqual({u for c, u in calls if c is None}, {None})     # umumiy tugma hech qachon Dashboard emas
        urls = [u for c, u in calls if c is not None]
        self.assertEqual(urls[0], "https://one.trycloudflare.com/dashboard?lang=uz")
        self.assertIn("https://two.trycloudflare.com/dashboard?lang=uz", urls)
        self.assertEqual(len(urls), 2, urls)          # only on start and on change — no spam


# ============================== 2) web server ==============================
def _app(authorize=None, debts=None):
    async def deny(_request):
        return "unauthorized"
    svc = SimpleNamespace(debts=debts)
    return WS.create_app(svc, authorize or deny)


class Server(unittest.TestCase):
    def _get(self, app, path, **kw):
        async def go():
            client = TestClient(TestServer(app))
            await client.start_server()
            try:
                res = await client.get(path, **kw)
                return res.status, dict(res.headers), await res.read()
            finally:
                await client.close()
        return run(go())

    def test_healthz_is_public_json(self):
        status, headers, body = self._get(_app(), "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok", "service": "ziyo_dashboard"})
        self.assertIn("no-store", headers.get("Cache-Control", ""))

    def test_dashboard_page_no_store(self):
        for path in ("/", "/dashboard"):
            status, headers, body = self._get(_app(), path)
            self.assertEqual(status, 200, path)
            self.assertIn("no-store", headers.get("Cache-Control", ""), path)
            self.assertIn(b"<html", body.lower())

    def test_api_still_requires_auth(self):
        for path in ("/api/dashboard", "/api/store_report?store=all&tf=m", "/api/options"):
            status, _h, _b = self._get(_app(), path)
            self.assertEqual(status, 401, path)

    def test_bind_failure_is_logged_and_raised(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        logging.disable(logging.NOTSET)
        try:
            srv = WS.WebServer(_app(), "127.0.0.1", port)
            with self.assertLogs(WS.logger, level="ERROR") as cm:
                with self.assertRaises(OSError):
                    run(srv.start())
            self.assertIn(str(port), "\n".join(cm.output))
            self.assertIsNone(srv._runner)
        finally:
            logging.disable(logging.CRITICAL)
            sock.close()

    def test_server_binds_and_serves_healthz(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        async def go():
            srv = WS.WebServer(_app(), "127.0.0.1", port)
            await srv.start()
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(b"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                await writer.drain()
                data = await reader.read()
                writer.close()
                return data
            finally:
                await srv.stop()
        data = run(go())
        self.assertIn(b"200", data.split(b"\r\n", 1)[0])
        self.assertIn(b"ziyo_dashboard", data)

    def test_defaults_bind_all_interfaces_8080(self):
        import dataclasses
        fields = {f.name: f.default for f in dataclasses.fields(C.Settings)}
        self.assertEqual(fields["webapp_host"], "0.0.0.0")
        self.assertEqual(fields["webapp_port"], 8080)


# ============================== 3) tunnel sync script ==============================
STUBS = {
    "systemctl": """#!/usr/bin/env bash
echo "systemctl $*" >> "$STUB_LOG"
if [ "$1" = "is-active" ]; then [ -f "$STUB_DIR/tunnel_down" ] && [ "${@: -1}" = "ziyo_tunnel" ] && exit 3; exit 0; fi
if [ "$1" = "restart" ] && [ "$2" = "ziyo_tunnel" ]; then rm -f "$STUB_DIR/tunnel_down"; fi
exit 0
""",
    "journalctl": """#!/usr/bin/env bash
echo "journalctl $*" >> "$STUB_LOG"
echo "INF Requesting new quick Tunnel on trycloudflare.com..."
echo "INF |  https://old-tunnel.trycloudflare.com  |"
cat "$STUB_DIR/tunnel_line" 2>/dev/null
""",
    "curl": """#!/usr/bin/env bash
echo "curl $*" >> "$STUB_LOG"
for a in "$@"; do
  if [ "$a" = "--config" ]; then cat > "$STUB_DIR/curl_config"; echo '{"ok":true,"result":true}'; exit 0; fi
done
printf '200'
""",
}


class TunnelScript(unittest.TestCase):
    def test_bash_syntax_and_executable(self):
        self.assertTrue(SCRIPT.exists())
        self.assertTrue(os.access(SCRIPT, os.X_OK), "scripts/sync_tunnel_url.sh must be executable")
        r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def _env(self, tmp):
        stub = Path(tmp) / "bin"
        stub.mkdir()
        for name, body in STUBS.items():
            p = stub / name
            p.write_text(body)
            p.chmod(0o755)
        sudo = stub / "sudo"                     # non-root CI: «sudo -n cmd» -> cmd
        sudo.write_text('#!/usr/bin/env bash\n[ "$1" = "-n" ] && shift\nexec "$@"\n')
        sudo.chmod(0o755)
        env = dict(os.environ, PATH=f"{stub}:{os.environ['PATH']}", APP_DIR=str(Path(tmp) / "app"),
                   STUB_LOG=str(Path(tmp) / "calls.log"), STUB_DIR=tmp, HEALTH_TRIES="1")
        return env

    def _run(self, env):
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=120)

    def test_full_run_updates_env_atomically_and_never_leaks_token(self):
        secret = "987654:SECRET-token-value"
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            (app / "data").mkdir(parents=True)
            env_file = app / ".env"
            env_file.write_text(f"BOT_TOKEN={secret}\nWEBAPP_URL=https://old-tunnel.trycloudflare.com/dashboard\n"
                                "GEMINI_API_KEY=keep-me\n# comment\n")
            env_file.chmod(0o600)
            (Path(tmp) / "tunnel_line").write_text("INF |  https://new-tunnel-42.trycloudflare.com  |\n")
            (Path(tmp) / "tunnel_down").write_text("1")
            env = self._env(tmp)

            r = self._run(env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = r.stdout + r.stderr
            calls = (Path(tmp) / "calls.log").read_text()
            self.assertNotIn(secret, out)
            self.assertNotIn(secret, calls)                         # never in argv (ps) either
            self.assertIn(secret, (Path(tmp) / "curl_config").read_text())   # only via curl --config stdin
            text = env_file.read_text()
            self.assertIn("WEBAPP_URL=https://new-tunnel-42.trycloudflare.com/dashboard\n", text)
            self.assertEqual(text.count("WEBAPP_URL="), 1)
            self.assertIn(f"BOT_TOKEN={secret}\n", text)
            self.assertIn("GEMINI_API_KEY=keep-me\n", text)
            self.assertIn("# comment\n", text)
            self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual((app / "data" / "webapp_url.txt").read_text().strip(),
                             "https://new-tunnel-42.trycloudflare.com/dashboard")
            self.assertIn('{"menu_button":{"type":"commands"}}', calls)     # umumiy tugma — Dashboard emas
            self.assertNotIn("web_app", calls)
            self.assertIn("systemctl restart ziyo_tunnel", calls)       # was inactive
            self.assertIn("systemctl restart ziyo_bot", calls)
            self.assertIn("https://new-tunnel-42.trycloudflare.com/healthz", calls)
            self.assertIn("http://127.0.0.1:8080/healthz", calls)
            self.assertEqual(list((app).glob(".env.*")), [])            # no temp files left
            self.assertEqual(list((app / "data").glob("webapp_url.txt.*")), [])
            # the bot picks the new file up immediately
            old = os.environ.get("ZIYO_WEBAPP_URL_FILE")
            os.environ["ZIYO_WEBAPP_URL_FILE"] = str(app / "data" / "webapp_url.txt")
            C._URL_CACHE.clear()
            try:
                self.assertEqual(C.get_active_webapp_url(""), "https://new-tunnel-42.trycloudflare.com/dashboard")
            finally:
                if old is None:
                    os.environ.pop("ZIYO_WEBAPP_URL_FILE", None)
                else:
                    os.environ["ZIYO_WEBAPP_URL_FILE"] = old
                C._URL_CACHE.clear()

            # ---- idempotent: same URL -> nothing restarted ----
            (Path(tmp) / "calls.log").write_text("")
            r2 = self._run(env)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            calls2 = (Path(tmp) / "calls.log").read_text()
            self.assertNotIn("restart", calls2)
            self.assertNotIn("--config", calls2)
            self.assertEqual(env_file.read_text(), text)

    def test_appends_webapp_url_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            (app / ".env").write_text("BOT_TOKEN=1:x")                  # no trailing newline
            (Path(tmp) / "tunnel_line").write_text("https://fresh-one.trycloudflare.com\n")
            r = self._run(self._env(tmp))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual((app / ".env").read_text(),
                             "BOT_TOKEN=1:x\nWEBAPP_URL=https://fresh-one.trycloudflare.com/dashboard\n")


class TimerUnits(unittest.TestCase):
    """deploy/systemd units: every 2 minutes, run the script; installed idempotently by the deploy workflow."""

    def test_units_and_deploy_install(self):
        svc = (ROOT / "deploy" / "systemd" / "ziyo_tunnel_sync.service").read_text()
        tmr = (ROOT / "deploy" / "systemd" / "ziyo_tunnel_sync.timer").read_text()
        self.assertIn("Type=oneshot", svc)
        self.assertIn("ExecStart=/home/opc/ziyoZamir/scripts/sync_tunnel_url.sh", svc)
        self.assertIn("Environment=PORT=8080", svc)
        self.assertIn("OnUnitActiveSec=2min", tmr)
        self.assertIn("WantedBy=timers.target", tmr)
        wf = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
        self.assertIn("systemctl enable --now ziyo_tunnel_sync.timer", wf)
        self.assertIn('sudo cmp -s "deploy/systemd/$u"', wf)
        self.assertIn("systemctl cat ziyo_tunnel", wf)
        try:
            import yaml
        except ImportError:
            return
        jobs = yaml.safe_load(wf)["jobs"]
        self.assertEqual(jobs["deploy"]["needs"], "verify")


# ============================== 4) dashboard.html resilience ==============================
class Page(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "app" / "webapp" / "dashboard.html").read_text(encoding="utf-8")

    def test_fetch_timeouts_everywhere(self):
        self.assertIn("function fetchT(", self.html)
        self.assertIn("AbortController", self.html)
        self.assertNotRegex(self.html, r'(?<!T)fetch\("api/')            # every API call has a timeout
        self.assertIn('fetchT("api/store_report?', self.html)

    def test_retry_banner(self):
        self.assertIn('id="netbar"', self.html)
        self.assertIn('id="netRetry"', self.html)
        self.assertIn("Qayta urinish", self.html)
        self.assertIn("Повторить", self.html)
        self.assertIn('addEventListener("online"', self.html)

    def test_initdata_fallback_no_false_lock(self):
        self.assertIn("tgWebAppData", self.html)                       # SDK not loaded -> URL hash
        self.assertIn('sessionStorage.setItem("zz_init"', self.html)
        self.assertIn("inTelegram()", self.html)
        self.assertIn("waitInit(", self.html)
        self.assertNotIn('tg ? tg.initData : ""', self.html)
        # 401 inside Telegram shows the retry banner, never the «Faqat Telegram orqali» lock screen
        self.assertNotIn('res.status === 401) { gate(', self.html)

    def test_script_is_valid_js(self):
        import re
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = "\n".join(re.findall(r"<script>(.*?)</script>", self.html, re.S))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
        try:
            r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
