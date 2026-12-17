"""pytest: all test scripts in ONE process (each script also runs on its own: `python tests/X.py .`).

The scripts were written as separate processes, so two kinds of state leak between them under pytest:
• the asyncio event loop: `asyncio.run(...)` closes and unsets the loop, and the next script's
  `asyncio.get_event_loop()` then fails;
• module constants that a test patches for speed, e.g. `ai_agent.COOLDOWN = 0`.
Every test gets an open event loop and the constants restored afterwards."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 📊 Dashboard manzili: testlar haqiqiy data/webapp_url.txt yoki .env ga bog'liq bo'lmasin
_NO_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "__no_such_dir__", "missing")
os.environ.setdefault("ZIYO_WEBAPP_URL_FILE", _NO_FILE + ".txt")
os.environ.setdefault("ZIYO_ENV_FILE", _NO_FILE + ".env")


def _snapshot(module):
    return {k: v for k, v in vars(module).items()
            if k.isupper() and isinstance(v, (int, float, str, bool, tuple, frozenset))}


try:                                         # pristine defaults: taken BEFORE any setUpClass patches them
    from app.services import ai_agent as _AA
    _PRISTINE = _snapshot(_AA)
except Exception:                            # pragma: no cover
    _AA, _PRISTINE = None, {}


@pytest.fixture(autouse=True)
def _isolated_state():
    try:
        loop = asyncio.get_event_loop_policy().get_event_loop()
        if loop.is_closed():
            raise RuntimeError("closed")
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    yield
    for k, v in _PRISTINE.items():
        setattr(_AA, k, v)
