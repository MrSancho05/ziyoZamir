"""🤖 AI yordamchi (ovoz va matn): Google Gemini + botning o'z funksiyalari (tool calling).

Modellar: asosiy (standart `gemini-3.5-flash`) va zaxira (standart `gemini-3.5-flash-lite`). Asosiy model 429 /
503 / 404 qaytarsa — xuddi shu so'rov (suhbat tarixi va vositalar bilan) zaxira modelda darhol qayta yuboriladi.
«Band» xabari faqat IKKALA model ham 429 qaytarsa.

Kim foydalanadi: FAQAT Admin — faol roli ADMIN bo'lganda. 🎭 Rolni sinash bilan boshqa rolga o'tgan admin,
Boss, Sklad nazoratchisi, Usta va Ishchi uchun Gemini umuman chaqirilmaydi (0 token).
- Admin: o'qish va tahlil + barcha yozish / tahrirlash / o'chirish — FAQAT qoralama orqali: «✅ Tasdiqlash»
  bosilgandan keyin `app/handlers/ai_confirm.py` botning yozish funksiyalarini chaqiradi.
- Til almashtirish (`change_language`) — tasdiqlashsiz, darhol.
- Qoralama yasovchi vositalarni 🗂 menyu (Admin va Sklad) ham ishlatadi: `run_tool(..., trusted=True)` — Gemini siz.
Bir xabarda bir nechta amal (zanjir): 6 tagacha vosita bosqichi. Faqat zavod ishi (boshqa mavzular — 1 jumla
bilan rad). Tejash: max_output_tokens=450, 4 ta xabarlik xotira (10 daqiqa), 1–2 belgili xabarlarga API yo'q.
Python 3.9+ bilan mos (google-genai>=1.0.0)."""
from __future__ import annotations

import asyncio
import html
from app.services import product_clean as PQ
from app.services import name_match as NM
from app.services.product_query import is_staple_query, normalize_query, spoken_alias, staple_code
from app.services.textfix import esc as _esc
from app.utils.formatting import format_uzs
import json
import logging
import re
import time
from contextvars import ContextVar
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Sequence, Tuple

from app.core.permissions import Permission, Role, has_permission
from app.locales.texts import get_texts
from app.services import kromka
from app.services.categories import label as cat_label
from app.services.categories import suggest as suggest_category
from app.services.drafts import DRAFT_TTL, DRAFTS, Draft, DraftStore  # noqa: F401  (Draft — tashqi importlar uchun)
from app.services.resolve import is_system_adjustment
from app.services.i18n_names import script_conflict
from app.services.i18n_names import (exact_any, fuzzy_any, localize_product_name,
                                     localize_unit, pn, pu)
from app.services.search import exact_match, normalize, search_products
from app.services import money_input
from app.services import voice_guide
from app.services import purchase_card as PC
from app.services.debt_months import localize_pay_desc

logger = logging.getLogger(__name__)

MAX_ROUNDS = 6               # bitta xabarda zanjir vosita bosqichlari
COOLDOWN = 1.0               # soniya: bitta foydalanuvchi so'rovlari orasida (xato bo'lsa darhol qayta urinish)
HISTORY_TURNS = 4            # suhbat xotirasi: oxirgi 4 ta xabar (2 savol + 2 javob)
HISTORY_TTL = 600.0          # 10 daqiqa jim turilsa xotira o'chadi
MAX_DRAFTS_PER_ASK = 6
MAX_OUTPUT_TOKENS = 2048          # uzun ro'yxatlar baribir sahifalanadi (modelga 10 tadan ko'p berilmaydi)
TEMPERATURE = 0.2            # faqat 1.x / 2.x modellarga: Gemini 3+ da temperature eskirgan (e'tiborsiz)
RETRY_DELAYS = (5, 12, 25, 45, 60)
SNAP_TTL = 30.0                      # ⚡ o'qish vositalari natijasi (soniya); yozuvdan keyin cache_bus tozalaydi   # ikkala model ham band: ko'rinmas navbat (soniya)
MISSING_SKIP = 600.0         # 404 (model yo'q / yopilgan): asosiy model shuncha soniya chetlab o'tiladi
PRIMARY_SKIP = 60.0          # asosiy model 429 bersa — shuncha soniya to'g'ridan-to'g'ri zaxiraga
FALLBACK_CODES = (429, 503, 404, 504)
TIMEOUT_TEXT = 10.0                  # soniya: bitta Gemini chaqiruvi (matn); o'tsa — zaxira model
TIMEOUT_MEDIA = 35.0                 # ovoz / rasm
MAX_ANSWER = 3800
MAX_RANGE_DAYS = 366
PICK_HITS = 10                       # 👆 noaniq mahsulot: tugmalar soni
MAX_PRODUCT_HITS = 5                 # 🔎 mahsulot qidiruvi: eng mos 3–5 ta (uzun ro'yxat to'kilmaydi)

# 🤖 USE_AI: Admin, Boss, Sklad nazoratchisi va Usta — har biri FAQAT o'z tugmalaridagi amallarni (permissions.py)
AI_ROLES = (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER)


LANG_NAMES_SHORT = {"uz": "O'zbekcha (Lotin)", "cyrl": "Ўзбекча (Кирилл)", "ru": "Русский"}


# shu AI so'rovi boshlangan payt (time.monotonic): katalog bir so'rovda bir marta o'qiladi
_TURN_START: ContextVar[Optional[float]] = ContextVar("ai_turn_start", default=None)


def _transport_errors() -> tuple:
    """Tarmoq uzilishi sinflari: google-genai 1.x — `httpx`, 3.x — `httpx2` (ikkalasi ham bo'lmasligi mumkin)."""
    out = []
    for mod in ("httpx", "httpx2"):
        try:
            out.append(__import__(mod).TransportError)
        except (ImportError, AttributeError):
            pass
    return tuple(out)


class AgentBusy(Exception):
    """Ikkala model ham limitda (429)."""


class AgentTimeout(AgentBusy):
    """Ikkala model ham javob bermadi (vaqt tugadi) — navbatga qo'yilmaydi, foydalanuvchi uzoq kutmaydi."""


class AgentCooldown(Exception):
    pass


class AgentDenied(Exception):
    """Bu rol uchun AI yordamchi yopiq."""


def ai_allowed(role: Optional[Role]) -> bool:
    """AI faqat USE_AI ruxsati bor faol rolda (Admin, Boss, Sklad, Usta). Ishchi — 0 token."""
    return has_permission(role, Permission.USE_AI)


def is_trivial(text: str) -> bool:
    """«+», «-», «.», «?», «ok», faqat emoji — Gemini chaqirilmaydi."""
    s = re.sub(r"\s+", "", str(text or ""))
    return len(s) <= 2 or not re.search(r"\w", s)


def _r(x: Any) -> Any:
    try:
        v = round(float(x or 0), 2)
    except (TypeError, ValueError):
        return x
    return int(v) if v == int(v) else v


def _n(x: Any) -> str:
    from app.utils.formatting import format_qty
    return format_qty(x or 0, " ", 2)


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).replace("\xa0", "").replace(" ", "").replace(",", ".").replace("−", "-")
    try:
        return float(re.sub(r"[^\d.\-+]", "", s))
    except ValueError:
        return None


def _money(value: Any) -> Optional[int]:
    """Summa -> butun son (money_input): «450» -> 450, «450 ming» -> 450 000. Taxminiy ko'paytirish yo'q."""
    p = money_input.normalize_ai_amount(value)
    if p.status == money_input.OK:
        return int(p.amount)
    v = _num(value)
    return None if v is None else int(round(v))


# 💵 qaysi vositaning qaysi parametrlari pul (qidirish uchun «hozirgi summa» — pul emas)
_MONEY_PARAMS = {
    "draft_inflow": ("price_per_unit", "price_per_box"), "draft_edit_entry": ("price_per_unit", "amount"),
    "draft_set_price": ("price_per_unit",), "draft_shop_expense": ("amount",), "draft_other_expense": ("amount",),
    "draft_store_purchase": ("amount",), "draft_store_payment": ("amount",),
    "draft_worker": ("salary",), "draft_worker_salary": ("new_salary",),
}


class BadDate(ValueError):
    """Sana aytilgan, lekin tushunilmadi — hech qachon jimgina «bugun» deb olinmaydi."""


def _parse_day(value: Any, default: Optional[date], today: Optional[date] = None) -> Optional[date]:
    """Bo'sh -> `default`. ISO, «20.12.2026», «20-dekabrga», «kecha», «o'tgan juma» -> sana. Boshqasi — BadDate."""
    s = str(value or "").strip()
    if not s:
        return default
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    from app.utils.date_text import parse_day
    from app.utils.dates import today_tashkent
    day = parse_day(s, today or today_tashkent(), entry=True)
    if day is None:
        raise BadDate(s)
    return day


def _yes(value: Any) -> bool:
    return str(value or "").strip().lower() in ("yes", "ha", "да", "true", "1", "y")


def _kind(value: Any) -> str:
    s = str(value or "").strip().lower()
    if s.startswith(("pur", "xarid", "qarz", "покуп", "долг", "credit")):
        return "purchase"
    if s.startswith(("pay", "to'lov", "tolov", "оплат", "плат")):
        return "payment"
    return ""


def _ru(iso: str) -> str:
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return str(iso)


def _clean(value: Any, limit: int = 120) -> str:
    s = re.sub(r"\s+", " ", str(value or "")).strip().lstrip("=+@").strip()
    return s[:limit]


def _key_eq(a: str, b: str) -> bool:
    """Do'kon nomlari yozuvdan qat'i nazar bir xilmi («Мобах» == «mobax»)."""
    from app.services.store_resolver import store_key
    return store_key(a) == store_key(b)


def _neg(lang: str, name: str, stock: Any, unit: str, qty: Any) -> str:
    """❌ Qoldiq manfiy bo'lib qolishi — foydalanuvchi tilida (karta yaratilmaydi)."""
    return get_texts(lang)["neg_stock_block"].format(product=localize_product_name(name, lang), stock=_n(max(stock, 0)),
                                                     unit=localize_unit(unit, lang), qty=_n(qty))


_OTHER_KEYWORDS = (
    ("Озиқ-овқат", ("oziq", "ovqat", "tushlik", "nonushta", "bozorlik", "oshxona", "озиқ", "овқат", "тушлик",
                    "продукт", "питани", "обед", "еда ", "завтрак")),
    ("Топливо / Бензин", ("benzin", "yoqilg", "yoqilgi", "propan", "metan", "dizel", "solyarka", "бензин", "топлив",
                          "газ для", "заправ")),
    ("Транспорт / Грузы", ("transport", "yuk", "taksi", "dostavka", "yetkaz", "kira", "fura", "damas", "транспорт",
                           "доставк", "груз", "такси")),
    ("Ремонт", ("tamir", "ta'mir", "remont", "sozla", "ремонт", "почин", "запчаст", "ehtiyot qism")),
    ("Офис / Помещение", ("svet", "elektr", "tok", "gaz", "suv", "ijara", "arenda", "ofis", "internet", "telefon",
                          "kommunal", "свет", "электр", "вода", "аренд", "офис", "интернет", "коммун")),
)


def _guess_other_category(text: str) -> str:
    """Matndan 🧾 Boshqa xarajat kategoriyasi («Benzinga 150 ming» -> Топливо / Бензин). Topilmasa — Прочее."""
    low = str(text or "").lower().replace("‘", "'").replace("’", "'").replace("ʻ", "'")
    for cat, words in _OTHER_KEYWORDS:
        if any(w in low for w in words):
            return cat
    return "Прочее"


def _plain(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


def to_telegram_html(text: str) -> str:
    """Modelning markdown javobi -> xavfsiz Telegram HTML (faqat <b>, <i>, <code>)."""
    s = _esc(str(text or "").strip(), quote=False)
    s = re.sub(r"^\s{0,3}#{1,6}\s*(.+)$", r"<b>\1</b>", s, flags=re.M)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s, flags=re.S)
    s = re.sub(r"__(.+?)__", r"<b>\1</b>", s, flags=re.S)
    s = re.sub(r"^(\s*)[*\-]\s+", r"\1• ", s, flags=re.M)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", s)
    s = s.replace("```", "")
    if len(s) > MAX_ANSWER:
        s = s[:MAX_ANSWER].rsplit("\n", 1)[0] + "\n…"
    return s


# ---------------- vositalar ----------------
@dataclass
class Ctx:
    user_id: int
    role: Optional[Role]
    lang: str
    name: str = ""
    drafts: List[Draft] = field(default_factory=list)
    new_lang: Optional[str] = None
    files: List[Tuple[bytes, str]] = field(default_factory=list)     # 📄 PDF / CSV (BufferedInputFile)
    list: Any = None                                                # ai_lists.ListResult (Batafsil / sahifalar)
    list_paged: bool = False
    dashboard: bool = False                                         # 📊 Jonli Dashboard tugmasi
    analytic: bool = False
    trusted: bool = False                                           # 🗂 menyu (Gemini siz) — «menu» manbasi
    master_name: str = ""                                           # 🧰 Usta: Справочник «Мастера» dagi ismi
    picks: List[Dict[str, Any]] = field(default_factory=lambda: [])  # 👆 1 bosishli tanlov (masalan, oluvchi usta)
    said_day: str = ""                                              # 📅 matnda aniq aytilgan YAGONA sana (ISO)
    said_cash: bool = False                                         # 💵 matnda «naqdga», «to'langan», «qarzga emas»
    text: str = ""                                                  # yozilgan buyruq matni (ovozda — bo'sh)
    only_today: bool = False                                        # «bugungi ...» — eski yozuvga o'tilmaydi
    find_day: str = ""                                              # find_entries ga berilgan aniq sana (ISO)
    notice: str = ""                                                # javob o'rniga aynan shu matn chiqadi
    report: Optional[Dict[str, str]] = None                         # 📊 to'lov hisoboti filtri
    guide: bool = False                                             # 🎤 ovozli buyruqlar qo'llanmasi ochilsin
    card: str = ""                                                  # 📦 mahsulot kartasi (kanonik nom)


@dataclass
class Tool:
    name: str
    description: str
    params: Dict[str, Dict[str, str]]          # nom -> {"type": "string"|"number", "description": ...}
    required: Sequence[str]
    allow: Callable[[Optional[Role]], bool]
    run: Callable[..., Awaitable[Any]]
    write: bool = False


_TODAY_WORD = re.compile(r"\b(?:bugun|бугун|сегодня)\w*", re.IGNORECASE)
_PAST_WORD = re.compile(r"\b(?:kecha|кеча|вчера)\w*", re.IGNORECASE)
_CHANGE_WORD = re.compile(r"o['‘’`ʻ]?chir|ўчир|удал|убер|tuzat|o['‘’`ʻ]?zgartir|тузат|ўзгартир|измени|исправ", re.IGNORECASE)


def says_today(text: str) -> bool:
    return bool(_TODAY_WORD.search(text or "")) and not _PAST_WORD.search(text or "")


def _falsy(v: Any) -> bool:
    """notify_boss=false / "no" / 0 -> True (jim)."""
    if v is None or v == "":
        return False
    if isinstance(v, bool):
        return not v
    return str(v).strip().lower() in ("false", "no", "0", "off", "yo'q", "нет")


_BOSS = (r"(boss|bos|rahbar\w*|direktor\w*|xo['‘’`ʻ]?jayin\w*|boshliq\w*|shef\w*|босс\w*|раҳбар\w*|рахбар\w*|"
         r"директор\w*|хўжайин\w*|хожайин\w*|бошлиқ\w*|шеф\w*|руковод\w*|начальн\w*)")
_NEG = (r"(yuborma\w*|yuborilmasin|yubormaylik|tashlama\w*|jo['‘’`ʻ]?natma\w*|bildirma\w*|xabar\s*berma\w*|"
        r"aytma\w*|юборма\w*|юборилмасин|ташлама\w*|жўнатма\w*|билдирма\w*|хабар\s*берма\w*)")
_QUIET_RE = re.compile(
    _BOSS + r"\w*\s*(ga|ka|qa|га|ка|қа)?\s*(ham\s*|ҳам\s*)?" + _NEG + "|" + _NEG + r"\s+\S*\s*" + _BOSS +
    r"|не\s+(отправля|присыла|сообща|уведомля|пиш|говор)\w*\s+(\S+\s+)?" + _BOSS +
    r"|без\s+(уведомлени\w*\s+)?" + _BOSS + r"|" + _BOSS + r"\w*\s+не\s+(отправля|сообща|уведомля)\w*",
    re.IGNORECASE)


_QUIET_PLAIN = re.compile(
    r"(xabar\w*\s*(yuborma\w*|yuborilmasin|jo['‘’`ʻ]?natma\w*|berma\w*|qilma\w*)|xabarsiz|"
    r"хабар\w*\s*(юборма\w*|юборилмасин|жўнатма\w*|берма\w*|қилма\w*)|хабарсиз|"
    r"без\s+уведомлени\w*|не\s+уведомля\w*)", re.IGNORECASE)


def wants_quiet(text: str) -> bool:
    """«buni bossga yuborma», «bossga jo'natma», «xabar yuborma», «не отправляй боссу» — 🔕 (matn va 🎙 transkript)."""
    s = str(text or "")
    return bool(_QUIET_RE.search(s) or _QUIET_PLAIN.search(s))


# ---------------- ⚡ qisqa (1–4 so'zli) ovozli buyruqlar: deterministik tahlil ----------------
_QTY = r"(?P<q>\d+(?:[.,]\d+)?)\s*(?:ta|tа|dona|шт\.?|та|дона|штук\w*)?"
_GA = r"(?:ga|ka|qa|га|ка|қа|у|ю)"
_MONEY_WORD = re.compile(r"^(?:mln|млн|million\w*|миллион\w*|ming|минг|тыс\w*|k|к|so'?m|сўм|сум\w*|uzs)$", re.I)
_SHORT_RULES: List[Tuple[re.Pattern, Callable[[Dict[str, str]], Optional[Tuple[str, Dict[str, Any]]]]]] = []


def _rule(pattern: str):
    def deco(fn):
        _SHORT_RULES.append((re.compile(pattern, re.I), fn))
        return fn
    return deco


def _norm_short(text: str) -> str:
    s = str(text or "").translate(str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"}))
    s = re.sub(r"(?<=\d)[.,](?=\d{3}(?!\d))", " ", s)              # «10.000» -> «10 000»; «2.5 mln» o'zgarmaydi
    s = re.sub(r"[!?…«»\"]+|(?<!\d)\.+|\.+(?!\d)", " ", s)
    return " ".join(s.split()).strip(" ,").lower()


_FILLERS = re.compile(
    r"(?<![\w'])(?:iltimos|iltimosku|anaqa|anaqangi|haligi|boyagi|xo'sh|mayli|ey|hey|"
    r"(?:yozib|qo'shib|qilib|kiritib|belgilab)\s+(?:qo'y\w*|ber\w*|yubor\w*)|yozib|"
    r"илтимос|анақа|ҳалиги|халиги|бояги|майли|(?:ёзиб|қўшиб|қилиб|киритиб|белгилаб)\s+(?:қўй\w*|бер\w*|юбор\w*)|"
    r"пожалуйста|запиши(?:те)?|внеси(?:те)?|отметь(?:те)?|это\s+самое|ну)(?![\w'])", re.I)


def strip_fillers(text: str) -> str:
    """«iltimos, anaqa petlya 10 ta keldi yozib qo'y» -> «petlya 10 ta keldi»."""
    s = str(text or "").translate(str.maketrans({"‘": "'", "’": "'", "`": "'", "ʻ": "'", "ʼ": "'"}))
    return " ".join(re.sub(r"\s+,|^\s*,", " ", _FILLERS.sub(" ", s)).split()).strip(" ,")


_UNIT = (r"(?P<u>ta|tа|dona|шт\.?|та|дона|штук\w*|kg|кг|kilo\w*|кило\w*|metr|метр\w*|m|м|list|лист\w*|litr|литр\w*|"
         r"juft|пар\w*|жуфт|rulon|рулон\w*|komplekt|комплект\w*)")
_ARRIVED = r"(?:keldi|kelgan|kirim|olindi|olingan|келди|келган|кирим|олинди|олинган|пришл[оаи]|приш[её]л|приход)"
_SUMMA = r"(?P<a>\d[\d ]*(?:[.,]\d+)?\s*(?:mln|млн|million|миллион|ming|минг|тыс\w*|k|к)?(?:\s+\d+\s*(?:ming|минг|тыс\w*))?" \
         r"\s*(?:so'?m|сўм|сум\w*|uzs)?)"


@_rule(r"^(?:tanqis\w*|kam qolgan\w*|танқис\w*|кам қолган\w*|дефицит\w*)(?: (?:tovar|mahsulot|товар|маҳсулот)\w*)?$")
def _r_low(m):
    return "low_stock_products", {}


@_rule(r"^(?:qarz(?:lar|larimiz|lar qancha)?|қарз(?:лар)?|долги|долг|do'konlar qarzi|дўконлар қарзи)$")
def _r_debts(m):
    return "get_supplier_debts", {}


@_rule(r"^(?:barcha do'konlar|барча дўконлар|все магазины|do'konlar|дўконлар) (kunlik|haftalik|oylik|mavsumiy|"
       r"yillik|кунлик|ҳафталик|ойлик|мавсумий|йиллик|за день|за неделю|за месяц|за сезон|за год)(?: (?:hisobot\w*|"
       r"xarajat\w*|ҳисобот\w*|харажат\w*|отч[её]т|расход\w*))?$")
def _r_all_stores_period(m):
    w = m.group(1)
    tf = next(v for k, v in (("kun", "d"), ("кун", "d"), ("день", "d"), ("haft", "w"), ("ҳафт", "w"), ("недел", "w"),
                             ("mavs", "s"), ("мавс", "s"), ("сезон", "s"), ("oy", "m"), ("ой", "m"), ("месяц", "m"),
                             ("yil", "y"), ("йил", "y"), ("год", "y")) if k in w)
    return "get_supplier_debts", {"store": "all", "period": tf}


@_rule(r"^(?:jonli )?(?:dashboard|dashbord|дашборд|дэшборд|grafik\w*|график\w*|панель)$")
def _r_dash(m):
    return "open_live_dashboard", {}


@_rule(r"^(?P<d>bugun |kecha |бугун |кеча |сегодня |вчера )?(?:hamma|barcha|ҳамма|барча|все)\s+(?:keldi|bor|ishda|"
       r"келди|бор|ишда|пришли|на месте)(?:\s*,?\s*(?:faqat\s+|фақат\s+|кроме\s+)?(?P<a>[^,]+?)\s+"
       r"(?:yo'q|kelmadi|йўқ|келмади|нет|не пришел|не пришла))?$")
def _r_att(m):
    args: Dict[str, Any] = {"everyone_present": "yes"}
    if m.group("a"):
        args["absent"] = m.group("a").strip().title()
    if (m.group("d") or "").strip() in ("kecha", "кеча", "вчера"):
        args["date"] = "kecha"
    return "draft_attendance", args


@_rule(r"^(?:oziq[- ]?ovqat\w*|ovqat\w*|bozorlik\w*|tushlik\w*|non|озиқ[- ]?овқат\w*|овқат\w*|бозорлик\w*|"
       r"питание|продукты|еда)\s+(?P<a>\d.*)$")
def _r_shop(m):
    return "draft_shop_expense", {"amount": m.group("a"), "mode": "add"}


@_rule(r"^(?P<c>benzin|yoqilg'i|svet|gaz|suv|internet|ijara|taksi|dostavka|ta'mir|бензин|ёқилғи|свет|газ|"
       r"интернет|ижара|аренда|такси|доставка|ремонт)\s+(?P<a>\d.*)$")
def _r_other(m):
    return "draft_other_expense", {"amount": m.group("a"), "description": m.group("c").capitalize()}


# 💳 «Hamma do'konlar qarzini yop» — do'kon nomi emas (`_r_close` dan OLDIN turishi shart)
_ALL_STORES = r"(?:hamma|barcha|ҳамма|барча)(?:si)?(?:\s+(?:do'?kon\w*|дўкон\w*))?"
_SETTLE_ALL = (rf"^(?:{_ALL_STORES}\s+(?:qarz\w*|қарз\w*)(?:\s+(?:yop\w*|ёп\w*)|\s+(?:nolga|0 ?ga|нолга)\s+(?:tushir\w*|тушир\w*))"
               r"|(?:hammasini|barchasini|ҳаммасини|барчасини)\s+(?:yop(?:ing|ib)?|ёп(?:инг|иб)?)"
               r"|(?:hamma|barcha|ҳамма|барча)\s+(?:do'?kon\w*|дўкон\w*)\s+(?:yop(?:ing|ib)?|ёп(?:инг|иб)?)"
               r"|(?:закрой\w*|закрыть|погаси\w*|обнули\w*)\s+(?:все\s+долги(?:\s+(?:всех\s+)?магазинов)?|долги\s+всех(?:\s+магазинов)?))$")


@_rule(_SETTLE_ALL)
def _r_settle_all(m):
    return "draft_settle_all_debts", {}


@_rule(r"^(?P<s>[^\d]+?)\s+(?:qarzi\s+|қарзи\s+|долг\s+)?(?:yopildi|yopilsin|yop|to'liq yopildi|ёпилди|ёпилсин|"
       r"закрыт\w*|закрой)$")
def _r_close(m):
    store = m.group("s").strip()
    if re.search(r"(yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sentabr|oktabr|noyabr|dekabr|январ|феврал|"
                 r"март|апрел|май|июн|июл|август|сентяб|октяб|нояб|декаб|oy\b|ой\b|dan tashqari|кроме)", store):
        return None                                 # oy bo'yicha yopish — model draft_close_debt(mode=month/except)
    return "draft_close_debt", {"store": store.title(), "mode": "all"}


@_rule(r"^(?P<s>[^\d]+?)" + _GA + r"?\s+(?P<a>\d.*?)\s*(?:to'landi|to'lov|tolandi|to'ladik|berildi|тўланди|"
       r"тўлов|оплачено|оплата|оплатили)$")
def _r_pay(m):
    return "draft_store_payment", {"store": _strip_case(m.group("s")).title(), "amount": m.group("a").strip()}


@_rule(r"^(?P<s>[^\d]+?)(?:dan|дан|у)\s+(?P<a>\d.*?)\s*(?:qarz\w*|nasiya\w*|қарз\w*|насия\w*|в долг)$")
def _r_credit(m):
    return "draft_store_purchase", {"store": m.group("s").strip().title(), "amount": m.group("a").strip()}


@_rule(r"^(?:kirim|кирим|приход)\s+(?P<p>[^\d]+?)\s+" + _QTY + r"$")
def _r_in_first(m):
    return "draft_inflow", {"product": m.group("p").strip(), "quantity": _num(m.group("q"))}


@_rule(r"^(?P<p>[^\d]+?)\s+" + _QTY + r"\s+(?:kirim|keldi|кирим|келди|приход|kelgan|келган|пришл[оаи]|приш[её]л)$")
def _r_in(m):
    return "draft_inflow", {"product": m.group("p").strip(), "quantity": _num(m.group("q"))}


@_rule(r"^(?P<p>[^\d]+?)\s+(?P<q>\d+(?:[.,]\d+)?)\s*" + _UNIT + r"?\s+" + _SUMMA
       + r"\s*(?:dan|дан|tadan|тадан|от|по)?(?:\s+" + _ARRIVED + r")$")
def _r_in_price(m):
    """«[Mahsulot] [soni] [narx] keldi»; do'kon bilan boshlansa — parse_short xaridga aylantiradi."""
    if not m.group("u") and re.match(r"000|\d{3}(?:\s|$)", m.group("a").strip()):
        return None                                 # «petlya 10 500 keldi»: 10 500 donami yoki 10 ta 500 danmi — model
    p = money_input.parse_uzs(m.group("a").strip())
    if p.status != money_input.OK:
        return None
    return "draft_inflow", {"product": m.group("p").strip(), "quantity": _num(m.group("q")),
                            "price_per_unit": p.amount, "_sum": m.group("a").strip(), "_unit": m.group("u") or ""}


@_rule(r"^(?P<w>[^\d]+?)(?:ning|нинг)?\s+(?:oyligi|oylik|maoshi|ойлиги|ойлик|маоши|оклад|зарплата)(?:ni|ни)?"
       r"(?:\s+" + _SUMMA + r"(?:\s*(?:qil\w*|bo'lsin|bo'ldi|қил\w*|бўлсин|бўлди|сделай))?)?$")
def _r_salary(m):
    who = m.group("w").strip()
    if re.search(r"^(?:hamma|barcha|ishchi|jami|bu|shu|o'tgan|ҳамма|барча|ишчи|жами|бу|шу|ўтган|все|всех|общ|этот)|"
                 r"(?:yanvar|fevral|mart|aprel|may|iyun|iyul|avgust|sent|okt|noyabr|dekabr|январ|феврал|март|апрел|"
                 r"май|июн|июл|август|сент|окт|нояб|декаб)", who):
        return None
    if m.group("a"):
        return "draft_worker_salary", {"worker": who.title(), "new_salary": m.group("a").strip()}
    return "payroll_summary", {"worker": who.title()}


@_rule(r"^(?P<p>[^\d]+?)\s+" + _QTY + r"\s+(?:chiqim|чиқим|расход|выдать|выдай|ketdi|ketgan|кетди|кетган|ушл[оаи]|уш[её]л)$")
def _r_out(m):
    return "draft_outflow", {"product": m.group("p").strip(), "quantity": _num(m.group("q"))}


@_rule(r"^(?P<r>[^\d\s]+)" + _GA + r"\s+" + _QTY + r"\s+(?P<p>[^\d]+)$")
def _r_out_to(m):
    p = m.group("p").strip()
    if _MONEY_WORD.match(p.split()[0]):          # «Akfaga 2 mln» — do'konga to'lov
        return "draft_store_payment", {"store": m.group("r").title(), "amount": f"{m.group('q')} {p}"}
    return "draft_outflow", {"recipient": m.group("r").title(), "product": p, "quantity": _num(m.group("q"))}


@_rule(r"^(?P<r>[^\d\s]+)" + _GA + r"\s+(?P<p>[^\d]+?)\s+" + _QTY + r"$")
def _r_out_to2(m):
    return "draft_outflow", {"recipient": m.group("r").title(), "product": m.group("p").strip(),
                             "quantity": _num(m.group("q"))}


@_rule(r"^(?P<p>[^\d]+?)\s+" + _QTY + r"\s+(?P<r>[^\d\s]+)" + _GA + r"$")
def _r_out_to3(m):
    return "draft_outflow", {"recipient": m.group("r").title(), "product": m.group("p").strip(),
                             "quantity": _num(m.group("q"))}


@_rule(r"^(?P<p>[^\d]+?)\s+(?:qoldi\w*|qoldig'i|qoldiq\w*|qancha qoldi|қолди\w*|қолдиғи|қолдиқ\w*|остаток|"
       r"сколько осталось)$")
def _r_stock(m):
    return "search_products", {"query": m.group("p").strip()}


def _strip_case(word: str) -> str:
    return re.sub(r"(?:ga|ka|qa|га|ка|қа)$", "", word.strip(), flags=re.I) or word.strip()


_MARK = re.compile(r"^(?P<w>[^\d]+?)\s+(?P<s>keldi|kelgan|kelmadi|kelmagan|келди|келган|келмади|келмаган|"
                   r"не приш[её]л|не пришла|приш[её]л|пришла)$", re.I)
# 📅 «... dam / dam olish (kuni) (e'lon qil / bekor qil)» — gap oxirida; keyin faqat «..., 4-yanvardan ish» bo'lishi mumkin
_OFF_WORD = r"(?<![\w'])(?:dam|дам|bayram|байрам|выходн\w*)"
_OFF = re.compile(_OFF_WORD + r"(?![\w'])(?:\s+(?:olish|олиш))?(?:\s+(?:kun\w*|кун\w*|дн\w*|день))?"
                  r"(?:\s+(?:e'lon\s+qil\w*|эълон\s+қил\w*|qil\w*|қил\w*|bo'ladi|бўлади|bering|belgila\w*|"
                  r"bekor\s+qil\w*|бекор\s+қил\w*|o'chir\w*|ўчир\w*|olib\s+tashla\w*|отмен\w+))?"
                  r"(?:\s*[,.;]\s*.*(?<![\w'])(?:ish|иш|работ|выход).*)?$", re.I)
_OFF_LEAD = re.compile(r"^(?:dam\s+olish\s+kun\w*|дам\s+олиш\s+кун\w*|выходные|выходной)\s*[:—–-]?\s+(?=\d|с\s)", re.I)
_OFF_ASK = re.compile(r"\?|ro'yxat|рўйхат|qaysi|қайси|qachon|қачон|ko'rsat|кўрсат|necha|bormi|борми|список|когда|"
                      r"покажи|какие", re.I)
_OFF_CANCEL = re.compile(r"bekor|бекор|o'chir|ўчир|olib\s+tashla|олиб\s+ташла|отмен|удал|убер", re.I)
_OFF_OTHER = re.compile(r"\b(?:ming|mln|uzs|so'm|сум|минг|млн)\b|berdim|oldim|keldi|kelmadi|келди|келмади", re.I)


def holiday_command(raw: str, today: date) -> Optional[Dict[str, str]]:
    """«31-dekabrdan 4-yanvargacha dam olish» -> draft_holidays argumentlari (oxirgi dam kuni bilan)."""
    from app.utils.date_text import parse_holiday_range
    s = " ".join(raw.replace("‘", "'").replace("’", "'").replace("ʻ", "'").split()).strip(" .!")
    if len(s.split()) > 12 or _OFF_ASK.search(s) or _OFF_OTHER.search(s) or not (_OFF.search(s) or _OFF_LEAD.search(s)):
        return None
    rng = parse_holiday_range(s, today)
    if rng is None:
        return None
    args = {"start_date": rng[0].isoformat(), "end_date": rng[1].isoformat()}
    if _OFF_CANCEL.search(s):
        args["action"] = "remove"
    return args


def asks_holidays(text: str) -> bool:
    """«Dam olish kunlari ro'yxati», «qachon dam?», «когда выходные» — ko'rish savoli."""
    s = str(text or "").lower().replace("‘", "'").replace("’", "'").replace("ʻ", "'")
    return (len(s.split()) <= 8 and bool(re.search(_OFF_WORD, s)) and bool(_OFF_ASK.search(s))
            and not _OFF_CANCEL.search(s) and not re.search(r"\d", s))


def _split_store(args: Dict[str, Any], stores: Sequence[str]) -> Tuple[str, Dict[str, Any]]:
    """«Mobaks petlya 10 ta 50 ming keldi»: boshidagi do'kon nomi ajratiladi; summa bilan — qarzga xarid."""
    from app.services.store_resolver import EXACT, resolve_store_name
    words = str(args["product"]).split()
    total, unit = args.pop("_sum", None), args.pop("_unit", "")
    for k in range(min(3, len(words) - 1), 0, -1):
        raw = " ".join(words[:k])
        for cand in (raw, re.sub(r"(?:dan|дан)$", "", raw)):
            m = resolve_store_name(cand, stores or None)
            if m.level != EXACT or not m.canonical:
                continue
            product = " ".join(words[k:])
            if total:
                qty = f"{args['quantity']:g}" + (f" {unit}" if unit else "")
                return "draft_store_purchase", {"store": m.canonical, "amount": total, "description": f"{product} {qty}"}
            return "draft_inflow", dict(args, product=product, supplier=m.canonical)
    return "draft_inflow", args


def parse_short(text: str, today: Optional[date] = None,
                stores: Sequence[str] = ()) -> Optional[Tuple[str, Dict[str, Any]]]:
    """⚡ 1–6 so'zli telegraf uslubidagi buyruq -> (vosita, argumentlar). Mos kelmasa — None (model o'zi hal qiladi).
    To'ldiruvchi so'zlar («iltimos», «yozib qo'y») e'tiborsiz; sana («20-dekabrda», «kecha») ajratib olinadi."""
    from app.utils.date_text import mentioned_day, strip_day
    from app.utils.dates import today_tashkent
    raw = strip_fillers(text)
    if not raw or len(raw.split()) > 14:
        return None
    today = today or today_tashkent()
    off = holiday_command(raw, today)                               # 📅 «28.12 - 31.12 dam»
    if off is not None:
        return "draft_holidays", off
    full = _rules(_norm_short(raw))
    if full is not None and full[0] == "draft_attendance":
        return full
    day = mentioned_day(raw, today)
    bare = PC.strip_cash(raw)
    for body in dict.fromkeys(x for x in ((strip_day(bare, today), strip_day(raw, today)) if day else (bare,)) if x):
        s = _norm_short(body)
        mark = _MARK.match(s) if day else None
        if mark is not None and not re.search(r"(?:dan|дан)$|^(?:hamma|barcha|ҳамма|барча|все)\b", mark["w"]):
            came = not re.search(r"^не |kelma|келма", mark["s"])
            return "draft_worker_mark", {"worker": mark["w"].strip().title(), "date": day.isoformat(),
                                         "status": "+" if came else "-"}
        res = _rules(s)
        if res is None:
            continue
        tool, args = res
        if tool == "draft_inflow":
            tool, args = _split_store(args, stores)
        if day is not None and tool in _SAID_DAY_TOOLS:
            args["date"] = day.isoformat()
        return tool, args
    if full is not None and full[0] == "draft_inflow":
        return _split_store(full[1], stores)
    return full


def _rules(s: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    if not s or len(s.split()) > 9:
        return None
    short = len(s.split()) <= 6
    for rx, fn in _SHORT_RULES:
        if not short and fn not in (_r_in, _r_in_price, _r_salary, _r_out):
            continue
        m = rx.match(s)
        if m:
            res = fn(m)
            if res is not None:
                return res
    return None


def format_hint(tool: str, args: Dict[str, Any]) -> str:
    body = ", ".join(f"{k}={v!r}" for k, v in args.items() if v not in (None, ""))
    return f"[HINT] {tool}({body})"


def _perm(*perms: Permission) -> Callable[[Optional[Role]], bool]:
    return lambda role: ai_allowed(role) and any(has_permission(role, p) for p in perms)


def sees_prices(role: Optional[Role]) -> bool:
    """💰 Narx / qiymat: Admin, Boss, Sklad. 🧰 Usta — faqat qoldiq (narxsiz), tugmalardagi kabi."""
    return has_permission(role, Permission.MANAGE_WAREHOUSE) or has_permission(role, Permission.VIEW_EXPENSES)


def _non_admin(*perms: Permission) -> Callable[[Optional[Role]], bool]:
    """🔎 Davomat / 🥗 xarajat tahlili: Admin uchun yo'q (faqat Boss va ruxsati bor rollar)."""
    return lambda role: ai_allowed(role) and role != Role.ADMIN and any(has_permission(role, p) for p in perms)


def _writer(*perms: Permission) -> Callable[[Optional[Role]], bool]:
    """Yozuvchi vosita: rol AI ga ruxsatli va berilgan ruxsatlardan kamida bittasi bor."""
    return lambda role: ai_allowed(role) and any(has_permission(role, p) for p in perms)


def _sees_holidays(role: Optional[Role]) -> bool:
    return (ai_allowed(role) and role not in (Role.MASTER, Role.WORKER)
            and any(has_permission(role, p) for p in (Permission.VIEW_ATTENDANCE, Permission.MARK_ATTENDANCE)))


# 🎙 Ovozli xabar: audio baytlari bilan birga BITTA ko'rsatma (alohida transkripsiya chaqiruvi yo'q)
VOICE_PROMPT = ("[🎙 VOICE MESSAGE] Listen to the attached audio directly (Uzbek latin / cyrillic or Russian) and act "
                "on it IMMEDIATELY with the right tool, exactly as if the user had typed it. Short 1-4 word commands "
                "are normal («Petlya 50 kirim», «Qarzlar», «Tanqislar»). Spoken amounts -> digits («uch yuz ming» = "
                "300000, «yarim million» = 500000, «3 mln 200» = 3200000). If the user says not to notify / send to "
                "the boss («bossga yuborma»), pass notify_boss=false. Do NOT repeat, quote or transcribe the message "
                "back to the user — just do it; only if it is truly unclear follow the UNCLEAR ONLY rule.")


# 📅 matnda BITTA aniq sana aytilgan bo'lsa — aynan shu sana ishlatiladigan yozuvlar (jimgina «bugun» bo'lmaydi)
_SAID_DAY_TOOLS = frozenset({"draft_inflow", "draft_outflow", "draft_store_purchase", "draft_store_payment",
                             "draft_other_expense", "draft_shop_expense", "draft_attendance", "draft_worker_mark"})


# 📦 mahsulot qoldig'i / harakati vositalari -> mahsulot nomi parametri. Faqat shular «topilmadi» desa
# «➕ ... ni omborga qo'shish» taklif qilinadi (ishchi, maosh, davomat, hisobot so'rovlarida — hech qachon)
_PRODUCT_TOOLS = {"search_products": "query", "draft_inflow": "product", "draft_outflow": "product",
                  "draft_stock_adjustment": "product", "draft_set_price": "product",
                  "draft_edit_product_details": "product", "product_info": "product"}
_NOT_PRODUCT_RE = re.compile(
    r"(oyli[kg]|maosh|ish\s*haq|davomat|yo.?qlama|ishchi|xodim|kelgan|kelmagan|kelmadi|ishdan|hisobot|"
    r"dam\s+(kun|ol)|bayram|qarz|ойли[кг]|маош|иш\s*ҳақ|давомат|йўқлама|ишчи|ходим|келган|келмаган|келмади|"
    r"ҳисобот|дам\s+(кун|ол)|байрам|қарз|зарплат|оклад|посещаем|рабоч|сотрудник|отч[её]т|выходн|праздник|долг)",
    re.IGNORECASE)


NEW_PRODUCT = "__new__"


def _new_name(name: Any) -> str:
    s = _clean(PQ.new_name(_clean(name, 80)), 60)
    if len(s) < 3 or not re.search(r"[A-Za-zА-Яа-яЎўҚқҒғҲҳ]{2}", s) or _NOT_PRODUCT_RE.search(s):
        return ""
    return s[:1].upper() + s[1:]


_NEW_UNITS = {"kram": "кг", "крам": "кг", "kilo": "кг", "kilogramm": "кг", "kilogram": "кг", "ta": "шт", "та": "шт", "dona": "шт", "дона": "шт", "шт": "шт", "kg": "кг", "кг": "кг",
              "pachka": "пачка", "пачка": "пачка", "metr": "м", "m": "м", "м": "м", "quti": "каробка",
              "korobka": "каробка", "коробка": "каробка", "litr": "литр", "литр": "литр", "rulon": "рулон",
              "рулон": "рулон", "komplekt": "компл", "комплект": "компл", "list": "лист", "лист": "лист",
              "juft": "пара", "пара": "пара"}


def _new_unit(unit: Any) -> str:
    u = str(unit or "").strip().lower().rstrip(".")
    return _NEW_UNITS.get(u, u or "шт")


def missing_product(text: str, calls: Sequence[Tuple[str, Dict[str, Any], Any]]) -> str:
    """Javobga «➕ ... ni omborga qo'shish» tugmasi kerakmi: barcha chaqirilgan vositalar mahsulot vositasi bo'lib,
    tovar katalogda topilmagan bo'lsa — uning nomi, aks holda bo'sh matn."""
    if not calls or any(name not in _PRODUCT_TOOLS for name, _a, _r in calls) or _NOT_PRODUCT_RE.search(text or ""):
        return ""
    for name, args, result in calls:
        if not isinstance(result, dict):
            continue
        if result.get("error") == "not_found" or (name == "search_products" and result.get("matches") == []):
            query = _clean(PQ.new_name(args.get(_PRODUCT_TOOLS[name]) or ""), 60)
            if query and not _NOT_PRODUCT_RE.search(query):
                return query
    return ""


def _brief_call(name: str, args: Dict[str, Any]) -> str:
    """Xotira uchun ixcham yozuv: draft_inflow(product=Петля Blum, quantity=50)."""
    parts = [f"{k}={' '.join(str(v).split())[:40]}" for k, v in (args or {}).items() if v not in (None, "", [], {})]
    return f"{name}({', '.join(parts)})"[:160]


@dataclass
class AgentReply:
    text: str
    drafts: List[Draft] = field(default_factory=list)
    new_lang: Optional[str] = None
    files: List[Tuple[bytes, str]] = field(default_factory=list)
    list: Any = None
    list_paged: bool = False
    dashboard: bool = False
    analytic: bool = False
    picks: List[Dict[str, Any]] = field(default_factory=lambda: [])     # 👆 oluvchi tanlash tugmalari
    unclear: bool = False                # 🤔 buyruq tushunilmadi — matn qisqa yo'riqnoma
    missing_product: str = ""            # 📦 ombor so'rovi, lekin katalogda yo'q tovar («➕ ... ni omborga qo'shish»)
    batch: Any = None                    # 📦 2+ mahsulot — bitta karta (move_batch.Batch)
    report: Optional[Dict[str, str]] = None      # 📊 to'lov hisoboti filtri (karta tugmalari bilan chiziladi)
    guide: bool = False                                             # 🎤 qo'llanma oynasi
    card: str = ""                                                  # 📦 mahsulot kartasi — handler bazadan chizadi


# 🛡 to'lov turi haqida da'vo (savol emas) — faqat quyidagi vositalar natijasiga tayanib aytilishi mumkin
_PAY_WORD = re.compile(r"naqd|нақд|налич|kartaga|картага|картой|qarzga|қарзга|в долг", re.I)
_PAY_FACT = re.compile(r"olin|олин|olgan|олган|qilin|қилин|xarid|харид|topilmadi|топилмади|куплен|не найден", re.I)
_GROUNDED = {"payment_report", "product_info", "get_supplier_debts", "search_supplier_debt_entries", "get_store_statement",
             "find_entries", "audit_who_entered", "audit_user_entries"}


def _claims_payment(answer: str) -> bool:
    return any(_PAY_WORD.search(x) and _PAY_FACT.search(x) and not x.rstrip().endswith("?")
               for x in re.split(r"(?<=[.!?])\s+|\n", re.sub(r"<[^>]+>", "", answer or "")))


_HEAVY = re.compile(r"hisobot|tahlil|maslahat|nega|nima\s+uchun|solishtir|foyda|ҳисобот|таҳлил|маслаҳат|нега|отч[её]т|анализ|"
                    r"совет|почему|сравн|прибыл", re.IGNORECASE)


def is_light(text: str) -> bool:
    """⚡ Qisqa, sonli buyruq («Mobaksdan 5 ta petlya 12000 dan»): yengil modelga — faqat maydonlarni ajratish kerak.
    Savol, tahlil, hisobot, uzun matn va OVOZ — asosiy modelda."""
    s = str(text or "")
    return bool(re.search(r"\d", s)) and len(s.split()) <= 20 and not _HEAVY.search(s)


def _paid_as(party: Any) -> str:
    """«Приход» qatorining bazadagi to'lov turi (model o'zicha taxmin qilmasin)."""
    from app.services.pay_report import payment_of
    from app.services.warehouse import party_debt_id
    if party_debt_id(party) is not None:
        return "qarzga"
    paid = payment_of(party)
    return {"naqd": "naqdga", "karta": "kartaga"}.get(paid[0], "") if paid else "belgilanmagan"


class AIAgent:
    def __init__(self, api_key: str, model: str, tz, warehouse=None, flows=None, shop=None, attendance=None,
                 pending=None, client: Any = None, fallback_model: Optional[str] = None, debts=None,
                 att_store=None, repo=None, fast_model: str = "") -> None:
        self.fast_model = fast_model                        # ⚡ qisqa matnli buyruqlar -> JSON (vosita chaqiruvi)
        self.repo = repo                                    # 👥 foydalanuvchilar (draft_manage_user)
        self.model = model                                  # asosiy model
        self.fallback_model = fallback_model if fallback_model and fallback_model != model else None
        self._tz = tz
        self._wh, self._flows, self._shop, self._att, self._pending = warehouse, flows, shop, attendance, pending
        self._snap: Dict[Any, Tuple[float, Any]] = {}
        try:
            from app.services import cache_bus
            cache_bus.register(self._snap.clear)
        except Exception:
            pass
        self.retry_delays: Sequence[float] = RETRY_DELAYS
        self.timeout_text, self.timeout_media = TIMEOUT_TEXT, TIMEOUT_MEDIA
        self._warm_tasks: set = set()
        self._debts, self._att_store = debts, att_store
        self._client = client
        if self._client is None and api_key:
            from google import genai                       # faqat kalit bo'lsa yuklanadi
            self._client = genai.Client(api_key=api_key)
        self._sem = asyncio.Semaphore(2)
        self._last: Dict[int, float] = {}
        self._history: Dict[int, Tuple[float, Deque[Any]]] = {}
        self._primary_down_until = 0.0
        self.drafts = DRAFTS
        self._tools: Dict[str, Tool] = {t.name: t for t in self._build_tools()}

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def today(self) -> date:
        return datetime.now(self._tz).date()

    def _parse_day(self, value: Any, default: Optional[date]) -> Optional[date]:
        return _parse_day(value, default, self.today())

    def forget(self, user_id: int) -> None:
        self._history.pop(user_id, None)

    def _build_tools(self) -> List[Tool]:
        S, N = "string", "number"
        period = {"start_date": {"type": S, "description": "Boshlanish sanasi, YYYY-MM-DD"},
                  "end_date": {"type": S, "description": "Tugash sanasi, YYYY-MM-DD (kiritilmasa — bugun)"}}
        product = {"type": S, "description": "Mahsulot nomi (taxminiy, kirill/lotin bo'lishi mumkin)"}
        day = {"type": S, "description": "Sana: YYYY-MM-DD yoki aytilganidek («20-dekabr», «20.12», «kecha», «o'tgan "
                                         "juma»). Sana aytilgan bo'lsa MAJBURIY; aytilmasa bo'sh (bugun)"}
        said = day
        pay = {"type": S, "description": "cash — naqdga / to'langan / qarzga emas; credit — qarzga; aytilmasa bo'sh"}
        kind = {"type": S, "description": "inflow (Приход) | outflow (Расход) | other (Прочие расходы) | shop (Магазин)"}
        read_stock = _perm(Permission.VIEW_DEFICIT)
        execs = lambda role: ai_allowed(role) and sees_prices(role)     # 💰 qiymat / narx / harakatlar (Usta — yo'q)
        audit = _perm(Permission.VIEW_EXPENSES, Permission.MANAGE_USERS)
        return [
            # ---- hamma AI rollari ----
            Tool("change_language", "Foydalanuvchi tilini darhol almashtirish (tasdiqlashsiz).",
                 {"language": {"type": S, "description": "uz (o'zbek lotin), cyrl (ўзбек кирилл) yoki ru"}},
                 ["language"], ai_allowed, self._t_lang),
            Tool("show_voice_guide", "🎤 Ovozli buyruqlar qo'llanmasini ochish: «Nima deya olaman?», «Ovozli "
                 "buyruqlar», «nima qila olaman», «что я могу сказать». Qo'llanma o'zi chiqadi — javob matni yozma.",
                 {}, [], ai_allowed, self._t_guide),
            # ---- o'qish ----
            Tool("my_outflows", "📋 Ustaning chiqimlari: oxirgi chiqim (Расход) yozuvlari — sana, "
                 "mahsulot, miqdor; recipient (usta ismi) bilan.",
                 {"recipient": {"type": S, "description": "Usta / oluvchi ismi"},
                  "limit": {"type": N, "description": "Nechta (standart 15)"}}, [],
                 lambda r: r != Role.MASTER and has_permission(r, Permission.MAKE_OUTFLOW), self._t_my_outflows),
            Tool("search_products", "Ombordagi mahsulotni nomi bo'yicha qidirish: qoldiq, birlik, kategoriya, "
                 "Мин. остаток, tanqisligi (ruxsat bo'lsa narx).", {"query": {"type": S, "description": "Nom"}},
                 ["query"], read_stock, self._t_search),
            Tool("product_info", "📦 BITTA mahsulot kartasi: qoldiq, OXIRGI narx (sana, do'kon), o'rtacha narx, min. "
                 "norma. «Petlya haqida ma'lumot», «Petlya oxirgi narxi qancha?», «информация о …», «последняя цена …» "
                 "— DOIM shu vosita. Kartani bot o'zi chiqaradi — hech narsa yozma.",
                 {"product": {"type": S, "description": "Mahsulot nomi"}}, ["product"],
                 lambda r: read_stock(r) and sees_prices(r), self._t_product_info),
            Tool("low_stock_products", "Tanqis mahsulotlar (qoldiq ≤ Мин. остаток).", {}, [], read_stock, self._t_low),
            Tool("products_in_category", "Kategoriya mahsulotlari va qoldiqlari; kategoriya bo'sh bo'lsa — "
                 "kategoriyalar ro'yxati.", {"category": {"type": S, "description": "Kategoriya"}}, [], read_stock,
                 self._t_category),
            Tool("stock_value", "Ombordagi jami tovar qiymati va kategoriyalar bo'yicha qiymat (so'm).", {}, [],
                 execs, self._t_value),
            Tool("unpriced_inflows", "«Приход» dagi narxi kiritilmagan kirimlar.", {}, [], execs, self._t_unpriced),
            Tool("new_products_log", "🆕 Davrda yangi qo'shilgan mahsulotlar (kim, qachon, kategoriya).", period,
                 ["start_date"], execs, self._t_new),
            Tool("warehouse_movements", "Davr bo'yicha kirim (Приход) va chiqim (Расход): soni, summasi, eng katta "
                 "mahsulotlar; bugungi qatorlar ham.", period, ["start_date"], execs, self._t_flows),
            Tool("shop_expenses", "🥗 Oziq-ovqat xarajati davr bo'yicha: jami, kunlar, summa kiritilmagan kunlar.",
                 period, ["start_date"], _non_admin(Permission.VIEW_ANALYTICS, Permission.MARK_EXPENSES), self._t_shop),
            Tool("other_expenses", "🧾 Boshqa xarajatlar (Прочие расходы) davr bo'yicha: jami, kategoriyalar.",
                 period, ["start_date"], _non_admin(Permission.VIEW_ANALYTICS, Permission.MANAGE_WAREHOUSE),
                 self._t_other),
            Tool("period_report", "📅 ISTALGAN DAVR uchun yig'ma raqamlar: kirim, chiqim, xarajat (oziq-ovqat + "
                 "boshqa), qarz (davrda olingan / to'langan + HOZIRGI aktiv to'lanmagan qarz) va qoldiq (ombor "
                 "qiymati). period — foydalanuvchi aytganidek: «bugun», «kecha», «03.12.2026», «shu hafta», «o'tgan "
                 "hafta», «shu oy», «noyabr oyi», «kuzgi mavsum», «4-chorak», «2026 yil», «15.11.2026 dan 04.12.2026 "
                 "gacha». history=yes FAQAT foydalanuvchi aniq «qachon qancha to'langan / to'lovlar tarixi» deb "
                 "so'rasa; aks holda to'lovlar ro'yxati ko'rsatilmaydi.",
                 {"period": {"type": S, "description": "Davr — foydalanuvchi so'zlari bilan"},
                  "start_date": {"type": S, "description": "Yoki aniq boshlanish YYYY-MM-DD"},
                  "end_date": {"type": S, "description": "Yoki aniq tugash YYYY-MM-DD"},
                  "sections": {"type": S, "description": "kirim, chiqim, xarajat, qarz, qoldiq (vergul bilan; bo'sh — "
                                                          "hammasi)"},
                  "store": {"type": S, "description": "Faqat shu do'kon qarzi (ixtiyoriy)"},
                  "history": {"type": S, "description": "yes — to'lov / yopilish tarixi ham (faqat aniq so'ralsa)"}},
                 [], _perm(Permission.VIEW_EXPENSES, Permission.VIEW_DEBTS), self._t_period_report),
            Tool("attendance_summary","Davomat davr bo'yicha: har bir ishchi necha kun keldi / kelmadi.",
                 period, ["start_date"], _non_admin(Permission.VIEW_ANALYTICS), self._t_att),
            Tool("payroll_summary", "Oy bo'yicha maosh hisobi (davomat asosida): oylik, ushlanma, to'lanadigan.",
                 {"year": {"type": N, "description": "Yil"}, "month": {"type": N, "description": "Oy (1-12)"},
                  "worker": {"type": S, "description": "Faqat shu ishchi («Behruz oyligi»)"}},
                 [], _perm(Permission.VIEW_ATTENDANCE), self._t_payroll),
            Tool("find_entries", "Tahrirlash / o'chirish uchun yozuvlarni topish: mahsulot va sana bo'yicha "
                 "(sana bo'lmasa — bugungilar, bo'lmasa oxirgilar). Natijadagi `row` raqami draft_edit_entry / "
                 "draft_delete_entry uchun kerak. shop uchun sana kerak.",
                 {"kind": kind, "product": {"type": S, "description": "Mahsulot yoki izoh (ixtiyoriy)"}, "date": day},
                 ["kind"], _writer(Permission.MANAGE_WAREHOUSE), self._t_find),
            # ---- yozish: faqat qoralama, foydalanuvchi ✅ bosadi ----
            Tool("draft_inflow", "➕ Kirim (Приход) qoralamasi (har bir mahsulot uchun alohida chaqiring). Miqdor "
                 "dona/birlikda yoki karobkada (unit_mode=box). Narx aytilmasa — oxirgi narx olinadi; «narxsiz» "
                 "deyilsa — 0.",
                 {"product": product, "quantity": {"type": N, "description": "Miqdor"},
                  "unit_mode": {"type": S, "description": "unit (dona/birlik) yoki box (karobka)"},
                  "price_per_unit": {"type": N, "description": "1 birlik narxi, so'm (0 — narxi keyin)"},
                  "price_per_box": {"type": N, "description": "1 karobka narxi, so'm (ixtiyoriy)"},
                  "date": said,
                  "supplier": {"type": S, "description": "Do'kon / yetkazib beruvchi. Aytilmasa — BO'SH qoldiring va "
                                                         "so'ramang: do'kon tugmalari o'zi chiqadi"},
                  "payment": pay,
                  "unit": {"type": S, "description": "Faqat katalogda yo'q yangi tovar uchun o'lchov birligi"},
                  "new_product": {"type": S, "description": "Botning ichki maydoni — bo'sh qoldiring"}},
                 ["product", "quantity"], _writer(Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS),
                 self._w_inflow, True),
            Tool("draft_outflow", "➖ Chiqim (Расход) qoralamasi: qoldiq tekshiriladi (har bir mahsulot uchun "
                 "alohida chaqiring).",
                 {"product": product, "quantity": {"type": N, "description": "Miqdor (birlikda)"},
                  "recipient": {"type": S, "description": "Oluvchi usta (Справочник «Мастера» dagi nomga "
                                "avtomatik moslanadi: «Samadga» -> «Самад Уста»). Aytilmasa — bo'sh qoldiring: "
                                "foydalanuvchiga 1 bosishli ustalar tugmalari chiqadi (so'ramang)"},
                  "purpose": {"type": S, "description": "Buyurtma / sex / izoh (ixtiyoriy)"},
                  "new_recipient": {"type": S, "description": "yes — foydalanuvchi YANGI usta qo'shishni tasdiqladi"},
                  "date": said},
                 ["product", "quantity"], _writer(Permission.MAKE_OUTFLOW), self._w_outflow, True),
            Tool("draft_edit_entry", "✏️ Bugungi yoki o'tgan kundagi yozuvni tahrirlash (avval find_entries). "
                 "inflow: quantity, price_per_unit, party (do'kon), date; outflow: quantity, party (oluvchi), purpose, "
                 "date; other: amount, category, description, date. Do'kon (shop) uchun draft_shop_expense.",
                 {"kind": kind, "row": {"type": N, "description": "find_entries dagi row"},
                  "quantity": {"type": N, "description": "Yangi miqdor"},
                  "price_per_unit": {"type": N, "description": "Yangi narx (0 — narxsiz)"},
                  "party": {"type": S, "description": "Yangi do'kon / oluvchi"},
                  "purpose": {"type": S, "description": "Yangi izoh (chiqim)"},
                  "new_date": {"type": S, "description": "Yangi sana YYYY-MM-DD"},
                  "amount": {"type": S, "description": "Yangi summa (other)"},
                  "category": {"type": S, "description": "Yangi kategoriya (other)"},
                  "description": {"type": S, "description": "Yangi izoh (other)"}},
                 ["kind", "row"], _writer(Permission.MANAGE_WAREHOUSE), self._w_edit, True),
            Tool("draft_delete_entry", "🗑 Yozuvni butunlay o'chirish (avval find_entries). inflow / outflow / "
                 "other — row bilan; shop — date bilan (kun summasi o'chiriladi).",
                 {"kind": kind, "row": {"type": N, "description": "find_entries dagi row"}, "date": day,
                  "reason": {"type": S, "description": "Sabab (Bossga yuborilgan do'kon kuni uchun majburiy)"}},
                 ["kind"], _writer(Permission.MANAGE_WAREHOUSE), self._w_delete, True),
            Tool("draft_new_product", "➕ Yangi mahsulot qoralamasi. Kategoriya standartlardan (Фурнитура, "
                 "Крепеж / Метизы, Клей и Химия, Поролон и Обивка, Расходники, Инструменты, Кромка ПВХ); "
                 "Мин. остаток > 0 majburiy.",
                 {"name": {"type": S, "description": "Mahsulot nomi"},
                  "category": {"type": S, "description": "Kategoriya (bo'sh — avtomatik)"},
                  "unit": {"type": S, "description": "O'lchov birligi (шт, кг, пара, рулон, пачка ...)"},
                  "min_stock": {"type": N, "description": "Мин. остаток (> 0)"},
                  "pack": {"type": N, "description": "1 karobkadagi dona (ixtiyoriy, standart 1)"}},
                 ["name", "unit", "min_stock"], _writer(Permission.MANAGE_WAREHOUSE), self._w_product, True),
            Tool("draft_rename_product", "✏️ Mahsulot nomini o'zgartirish — FAQAT foydalanuvchining joriy tilidagi "
                 "ustun: uz -> «Наименование (UZ Lotin)», cyrl -> «(UZ Кирилл)», ru -> asosiy nom (barcha varaqlarda). "
                 "Boshqa tildagi nom so'ralsa — tool xato qaytaradi: avval tilni almashtirishni ayting.",
                 {"product": product, "new_name": {"type": S, "description": "Yangi nom"},
                  "language": {"type": S, "description": "ru | uz | cyrl (bo'sh — ru)"}}, ["product", "new_name"],
                 _writer(Permission.MANAGE_WAREHOUSE), self._w_rename, True),
            Tool("food_entries", "🥗 Bir kundagi oziq-ovqat xaridlari (har biri tx_id bilan): vaqt, summa, izoh, kim.",
                 {"date": day}, [], _perm(Permission.MARK_EXPENSES, Permission.VIEW_EXPENSES), self._r_food_entries),
            Tool("draft_food_entry_change", "🥗 Bitta oziq-ovqat xaridini o'chirish yoki o'zgartirish (summa / sana) — "
                 "Магазин, Долги магазинам va Баланс магазинов bir vaqtda (tx_id bo'yicha). tx_id bo'lmasa — sana "
                 "va summa bo'yicha topiladi.",
                 {"action": {"type": S, "description": "delete | edit"},
                  "tx_id": {"type": S, "description": "Xarid tx_id (food_entries dan)"}, "date": day,
                  "amount": {"type": S, "description": "Hozirgi summa (topish uchun)"},
                  "new_amount": {"type": S, "description": "Yangi summa (edit)"},
                  "new_date": {"type": S, "description": "Yangi sana YYYY-MM-DD (edit, o'tgan kunga ko'chirish)"}},
                 ["action"], _writer(Permission.MARK_EXPENSES), self._w_food_tx, True),
            Tool("draft_delete_product", "🗑 Mahsulotni katalogdan (Остатки и Расходы va Справочник) o'chirish.",
                 {"product": product}, ["product"], _writer(Permission.MANAGE_WAREHOUSE), self._w_del_product, True),
            Tool("draft_stock_adjustment", "⚖️ Qoldiqni to'g'rilash / o'rnatish qoralamasi. «qoldig'ini 50 qil», "
                 "«omborda 50 ta qoldi», «остаток сделай 50» -> target_stock=50 (aniq yangi qoldiq; farq bot o'zi "
                 "hisoblaydi). «10 ta qo'sh» / «5 ta ayir» -> delta=+10 / -5. Ikkalasidan BITTASINI bering.",
                 {"product": product, "delta": {"type": N, "description": "+N yoki -N (nisbiy o'zgarish)"},
                  "target_stock": {"type": N, "description": "Yangi aniq qoldiq (masalan 50)"}},
                 ["product"], _writer(Permission.MANAGE_WAREHOUSE), self._w_adjust, True),
            Tool("draft_set_price", "💰 Narxi kiritilmagan kirimga narx belgilash qoralamasi.",
                 {"product": product, "price_per_unit": {"type": N, "description": "1 birlik narxi, so'm"},
                  "date": {"type": S, "description": "Kirim sanasi YYYY-MM-DD (bir nechta bo'lsa)"}},
                 ["product", "price_per_unit"], _writer(Permission.MANAGE_WAREHOUSE), self._w_price, True),
            Tool("draft_shop_expense", "🥗 Oziq-ovqat xarajati («Магазин» varag'i + «Озиқ-овқат» qarzi) — YAGONA "
                 "ovqat hisobi: oziq-ovqat, bozorlik, bozorcha, tushlik, non, go'sht, продукты, питание, обед. Bugun "
                 "yoki o'tgan sana («mana bu kuni mana buncha bo'ldi», «3-dekabr 450»), yakshanba ham mumkin. "
                 "Default mode=add — har bir yangi xarid kun summasiga QO'SHILADI (bir kunda bir nechta xarid "
                 "ustma-ust yozilmaydi) va katak izohiga yoziladi. mode=set — FAQAT foydalanuvchi kun summasini "
                 "tuzatsa («450 ming emas 500 ming bo'lishi kerak»). Summani AYNAN aytilganidek bering (ko'paytirmang). set uchun Bossga yuborilgan "
                 "kun — sabab (reason) majburiy.",
                 {"amount": {"type": S, "description": "Summa, foydalanuvchi yozganidek"}, "date": day,
                  "mode": {"type": S, "description": "add (default) | set"},
                  "description": {"type": S, "description": "Nima olingani (non, go'sht, sabzavot...) — izohga"},
                  "reason": {"type": S, "description": "Tuzatish sababi (Bossga yuborilgan kun uchun)"}},
                 ["amount"], _writer(Permission.MARK_EXPENSES), self._w_shop, True),
            Tool("draft_other_expense", "🧾 Boshqa xarajat (Прочие расходы) qoralamasi. Kategoriyani O'ZINGIZ "
                 "aniqlang: Топливо / Бензин (benzin, yoqilg'i), Офис / Помещение (svet, gaz, suv, ijara, internet), "
                 "Транспорт / Грузы (yuk, taksi, dostavka), Ремонт (ta'mir), Озиқ-овқат (oziq-ovqat, tushlik, "
                 "bozorlik, продукты, обед), Прочее (boshqa). 🥗 HAR QANDAY oziq-ovqat (naqd yoki qarzga) — "
                 "draft_shop_expense (mode=add). Summani AYNAN aytilganidek bering (ko'paytirmang).",
                 {"amount": {"type": S, "description": "Summa, foydalanuvchi yozganidek"},
                  "category": {"type": S, "description": "Kategoriya (yuqoridagi 6 tadan biri)"},
                  "description": {"type": S, "description": "TO'LIQ izoh (foydalanuvchi tilida), masalan «Damas uchun "
                                                            "benzin quyildi», «Ustalar tushligi (6 kishi)», «Sex "
                                                            "elektr energiyasi uchun to'lov»"}, "date": day},
                 ["amount", "description"], _writer(Permission.MANAGE_WAREHOUSE), self._w_other, True),
            Tool("open_live_dashboard", "📊 Jonli Dashboard (Telegram Mini App) tugmasini yuborish. Foydalanuvchi "
                 "«dashboardni och», «grafiklarni ko'rsat», «открой дашборд» desa — darhol chaqiring.", {}, [],
                 lambda r: ai_allowed(r) and r in (Role.ADMIN, Role.BOSS), self._t_dashboard),
            Tool("export_file", "📄 Hisobotni PDF yoki CSV fayl qilib yuborish. report: deficit (tanqis), all_stock "
                 "(barcha qoldiqlar), unpriced (narxsiz kirimlar), debts (do'konlarga qarz), other_expenses, "
                 "shop_expenses, attendance, payroll, new_products yoki last_list (oxirgi ro'yxat).",
                 {"report": {"type": S, "description": "Hisobot turi (yuqoridagilardan biri)"},
                  "file_format": {"type": S, "description": "pdf yoki csv"},
                  "start_date": {"type": S, "description": "Davr boshi YYYY-MM-DD (xarajat / davomat uchun)"},
                  "end_date": {"type": S, "description": "Davr oxiri YYYY-MM-DD"}},
                 ["report", "file_format"], _perm(Permission.DOWNLOAD_REPORTS), self._t_export),
            Tool("get_supplier_debts", "💳 Do'konlar qarzi hisoboti. store BO'LMASA — umumiy hisobot: barcha do'konlar "
                 "bo'yicha jami olingan (Всего куплено), jami to'langan, jami qolgan qarz + har bir do'kon va oxirgi "
                 "operatsiya sanasi. store BERILSA (har qanday yozuvda: «Mobaks», «Qorasaroy», «Rustam do'kon») — "
                 "shu do'kon: jami olingan, to'langan qismi, qolgan joriy qarz, oxirgi operatsiya, oxirgi yopilgan "
                 "sana va xronologik operatsiyalar tarixi. period BERILSA (d kunlik / w haftalik / m oylik / "
                 "s mavsumiy / y yillik) — 🥗 Oziq-ovqat kabi DAVRLI xarajat hisoboti: shu davrda xarid (qarzga), "
                 "to'langan, amallar soni, oldingi davr bilan solishtirish, davr oxiridagi qarz va amallar ro'yxati "
                 "(store yo'q yoki «all» — barcha FAOL do'konlar, har biri alohida). «Мобах bu oy», «Qorasaroy "
                 "o'tgan hafta» (offset=-1), «barcha do'konlar yillik», «Мобах qishda» (period=s, season=0). "
                 "Javobda sanalar DD.MM.YYYY, summalar 500,000 uzs.",
                 {"store": {"type": S, "description": "Do'kon nomi (ixtiyoriy; «all» — barcha do'konlar)"},
                  "period": {"type": S, "description": "Ixtiyoriy davr: d, w, m, s, y (kunlik ... yillik)"},
                  "offset": {"type": "integer", "description": "0 — joriy davr, -1 — oldingi (o'tgan), -2 ..."},
                  "season": {"type": "integer", "description": "Faqat period=s: 0 qish, 1 bahor, 2 yoz, 3 kuz"}},
                 [], _perm(Permission.VIEW_DEBTS), self._t_debts),
            Tool("payment_report", "📊 SANA / DAVR bo'yicha kirim (xarid) va chiqim ro'yxati HAMDA to'lov turi. HAR "
                 "QANDAY savol shu vosita: «29-dekabr kirimlarini ko'rsat», «29-dekabr naqdga olinganmi?», «kecha "
                 "nima keldi», «29-dekabr qarzga olinganlar», «bu oydagi karta to'lovlari», «Asilga yozilgan "
                 "qarzlar», «ZZM naqdga olgan narsalar», «bugungi chiqimlar». Javobni bot bazadan o'zi chiqaradi — "
                 "matn yozma, to'lov turini HECH QACHON o'zing aytma.",
                 {"method": {"type": S, "description": "all | naqd | karta | qarz (qarzga) | chiqim (Расход)"},
                  "actor": {"type": S, "description": "shaxs: З-З-М, Асил ...; aytilmasa bo'sh"},
                  "start_date": {"type": S, "description": "YYYY-MM-DD; aytilmasa bo'sh (shu yil)"},
                  "end_date": {"type": S, "description": "YYYY-MM-DD; aytilmasa bo'sh"},
                  "product": {"type": S, "description": "faqat bitta tovar so'ralsa — uning nomi"},
                  "store": {"type": S, "description": "faqat bitta do'kondan olinganlar so'ralsa"}},
                 [], _perm(Permission.RECORD_OPS), self._t_pay_report),
            Tool("get_store_statement", "📄 Do'kon hisob varaqasi (PDF): FAQAT oxirgi qarz yopilgan sanadan KEYINGI "
                 "xaridlar (sana, tovar, narx) va to'lovlar, joriy qarz. «Akfa hisobini PDF qilib ber», «Akfaga "
                 "qancha qarzmiz, nimalar olingan».",
                 {"store": {"type": S, "description": "Do'kon nomi"}}, ["store"], _perm(Permission.VIEW_DEBTS),
                 self._t_statement),
            Tool("compare_years", "📅 Yillarni solishtirish (arxiv / yashirin yil varaqlari ham): kirim, chiqim, "
                 "ombor qiymati, eng ko'p sarflangan tovarlar, ustalar, do'kon va boshqa xarajatlar, qarzlar. "
                 "«2026 va 2027 ni solishtir», «o'tgan yilga nisbatan qanday?». Bitta yil berilsa — o'sha yil yakuni.",
                 {"year_a": {"type": N, "description": "Birinchi yil (bo'sh — o'tgan yil)"},
                  "year_b": {"type": N, "description": "Ikkinchi yil (bo'sh — joriy yil)"}},
                 [], _perm(Permission.VIEW_DEBTS), self._t_compare_years),
            Tool("get_business_advice", "📈 Biznes maslahatchi: o'lik zaxira, qarz o'sishi, eng katta xarajatlar, "
                 "tanqislar — aniq raqamlar va amaliy tavsiyalar. Natijani oddiy tilda, raqamlar bilan, 5-6 qisqa "
                 "bandda tushuntiring.", {}, [], _perm(Permission.VIEW_DEBTS), self._t_advice),
            Tool("draft_year_rollover", "📅 Yangi yilga o'tish (Admin): o'tgan yil varaqlari arxivlanadi, faqat "
                 "qoldig'i > 0 va narxi > 0 tovarlar yangi yilga o'tkaziladi. Odatda 1-yanvar 00:05 da o'zi bajariladi.",
                 {}, [], _writer(Permission.MANAGE_USERS), self._w_rollover, True),
            Tool("draft_debt_sync", "🔄 Qarzlarni sinxronlash (Admin): bot (SQLite) va Google Sheets «Долги магазинам» "
                 "solishtiriladi — jadvaldagi ortiqcha («arvoh», botda o'chirilgan) qatorlar o'chiriladi, yo'qlari "
                 "qo'shiladi. Avval nima o'zgarishi kartada ko'rsatiladi.",
                 {}, [], _writer(Permission.MANAGE_USERS), self._w_debt_sync, True),
            Tool("search_supplier_debt_entries", "🔎 «Долги магазинам» jurnalidagi xarid / to'lov yozuvlari: do'kon, "
                 "sana, izoh matni yoki tur bo'yicha. Har yozuvda entry_id (#), varaq qatori, summa. Tahrirlash / "
                 "o'chirishdan oldin shu bilan aniq yozuvni toping.",
                 {"store": {"type": S, "description": "Do'kon nomi (ixtiyoriy)"}, "date": day,
                  "text": {"type": S, "description": "Izohdagi so'z (ixtiyoriy)"},
                  "kind": {"type": S, "description": "purchase (qarzga xarid) | payment (to'lov) | bo'sh"}},
                 [], _perm(Permission.VIEW_DEBTS), self._t_debt_entries),
            Tool("create_supplier_store", "🏪 Yangi yetkazib beruvchi do'konni ro'yxatga olish (xaridsiz ham, qarz 0): "
                 "«Yangi do'kon qo'sh: Ideal Furnitura». O'xshash nom bo'lsa xato qaytadi — foydalanuvchidan so'rang; "
                 "baribir qo'shish kerak bo'lsa force=yes.",
                 {"name": {"type": S, "description": "Do'kon nomi"},
                  "force": {"type": S, "description": "yes — o'xshash nom bo'lsa ham qo'shish"}},
                 ["name"], _writer(Permission.MANAGE_DEBTS), self._w_store_add, True),
            Tool("rename_supplier_store", "✏️ Do'kon nomini HAMMA joyda o'zgartirish (Долги магазинам, Баланс "
                 "магазинов, Справочник, Приход, SQLite): «Akfa do'koni nomini Akfa Plast deb o'zgartir».",
                 {"store": {"type": S, "description": "Hozirgi nom"}, "new_name": {"type": S, "description": "Yangi nom"}},
                 ["store", "new_name"], _writer(Permission.MANAGE_DEBTS), self._w_store_rename, True),
            Tool("delete_supplier_store", "🗑 Do'konni tizimdan BUTUNLAY o'chirish (barcha qarz / to'lov yozuvlari "
                 "bilan). Qarzi bo'lsa kartada ogohlantirish chiqadi.",
                 {"store": {"type": S, "description": "Do'kon nomi"}},
                 ["store"], _writer(Permission.MANAGE_DEBTS), self._w_store_delete, True),
            Tool("edit_supplier_debt_entry", "✏️ Bugungi yoki o'tgan qarzga xarid / to'lov yozuvini tahrirlash: summa, "
                 "izoh yoki sana. «Kecha Akfaga yozilgan 3 mln 200 ming qarzni 2 mln 800 mingga o'zgartir» -> "
                 "store=Akfa, date=kecha, old_amount=3200000, new_amount=2800000. entry_id bo'lsa — aniq yozuv. "
                 "Bir nechta mos kelsa ro'yxat qaytadi — qaysi biri ekanini so'rang.",
                 {"entry_id": {"type": N, "description": "Yozuv # (search_supplier_debt_entries dan)"},
                  "store": {"type": S, "description": "Do'kon nomi"}, "date": day,
                  "kind": {"type": S, "description": "purchase | payment (ixtiyoriy)"},
                  "old_amount": {"type": S, "description": "Hozirgi summa (yozuvni topish uchun, ixtiyoriy)"},
                  "new_amount": {"type": S, "description": "Yangi summa"},
                  "new_description": {"type": S, "description": "Yangi izoh"},
                  "new_date": {"type": S, "description": "Yangi sana YYYY-MM-DD"}},
                 [], _writer(Permission.MANAGE_DEBTS), self._w_debt_edit, True),
            Tool("delete_supplier_debt_entry", "🗑 Bitta qarzga xarid yoki to'lov yozuvini o'chirish (varaqdan qator "
                 "butunlay o'chadi, balans qayta hisoblanadi). Topish — edit_supplier_debt_entry bilan bir xil.",
                 {"entry_id": {"type": N, "description": "Yozuv #"}, "store": {"type": S, "description": "Do'kon nomi"},
                  "date": day, "kind": {"type": S, "description": "purchase | payment (ixtiyoriy)"},
                  "amount": {"type": S, "description": "Summa (topish uchun, ixtiyoriy)"}},
                 [], _writer(Permission.MANAGE_DEBTS), self._w_debt_delete, True),
            Tool("draft_store_purchase", "💳 Do'kondan QARZGA (nasiya) xarid qoralamasi: do'kon qarzi oshadi va Bossga "
                 "xabar boradi. Masalan «Akfa do'konidan 3 mln 200 mingga qarzga furnitura olindi», «Petlya "
                 "pryamoy 10 dona Mobaksdan keldi, 50 000». Tovar omborda bo'lsa Приход ga O'ZI yozadi — shu tovar uchun "
                 "draft_inflow ni qo'shimcha CHAQIRMANG. 🥗 OZIQ-OVQAT "
                 "(bozorlik, bozorcha, продукты) — bu tool EMAS, draft_shop_expense (mode=add).",
                 {"store": {"type": S, "description": "Do'kon nomi (aytilmasa — bo'sh qoldiring, tugmalar chiqadi)"},
                  "amount": {"type": S, "description": "Umumiy summa so'mda (3 200 000)"},
                  "description": {"type": S, "description": "Nima olingani: tovar nomi + miqdor + birlik, vergul bilan "
                                                            "(«Petlya pryamoy 10 dona»). Miqdor aytilgan bo'lsa ALBATTA "
                                                            "yozing"}, "date": day,
                  "payment": pay,
                  "new_store": {"type": S, "description": "yes — foydalanuvchi «➕ Yangi do'kon» deb tasdiqlagan "
                                                          "(o'xshash saqlangan nomga bog'lanmaydi)"}},
                 ["amount"], _writer(Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS),
                 self._w_debt_purchase, True),
            Tool("change_draft_store", "🏪 Hali tasdiqlanmagan (ochiq) kirim / xarid kartasida FAQAT do'konni "
                 "almashtirish yoki «Qaysi do'kondan keldi?» ga javob: «yo'q, bu do'kon emas, Mobaks», «Mobaksga "
                 "o'zgartir», «Mobaksdan». Tovar, miqdor, narx va sana saqlanadi — qaytadan draft_inflow / "
                 "draft_store_purchase CHAQIRMANG.",
                 {"store": {"type": S, "description": "To'g'ri do'kon nomi"}}, ["store"],
                 _writer(Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS), self._w_change_store, True),
            Tool("draft_mark_cash", "💵 Kirim aslida NAQD / to'langan bo'lgan (qarz emas): «naqdga olingan», «to'langan "
                 "edi», «Mobaks petlyasi qarzga emas». Ochiq karta bo'lsa — o'sha kartada qarz olib tashlanadi; yozib "
                 "bo'lingan bo'lsa — Приход qoladi, faqat «Долги магазинам» dagi yozuv olinadi.",
                 {"product": {"type": S, "description": "Tovar (aytilgan bo'lsa)"},
                  "store": {"type": S, "description": "Do'kon (aytilgan bo'lsa)"}, "date": day,
                  "entry": {"type": S, "description": "Tugmadan tanlangan yozuv (#raqam)"}},
                 [], _writer(Permission.MANAGE_WAREHOUSE, Permission.RECORD_OPS), self._w_mark_cash, True),
            Tool("draft_store_payment", "💳 Do'kon (yoki 🥗 «Озиқ-овқат» hisobi) qarziga to'lov qoralamasi. amount bo'lmasa yoki «yopildi» — butun "
                 "qarz yopiladi (0 so'm).",
                 {"store": {"type": S, "description": "Do'kon nomi"},
                  "amount": {"type": S, "description": "To'langan summa yoki full"}, "date": day},
                 ["store"], _writer(Permission.MANAGE_DEBTS), self._w_debt_payment, True),
            Tool("draft_settle_all_debts", "💳 HAMMA (barcha) do'konlar qarzini yopish: «hamma do'konlar qarzini yop», "
                 "«barcha do'kon qarzlarini nolga tushir», «hammasini yop», «закрой все долги». Bitta tasdiqlash "
                 "kartasi; do'kon nomini so'rama, har do'konga alohida vosita chaqirma.", {}, [],
                 _writer(Permission.MANAGE_DEBTS), self._w_debt_settle_all, True),
            Tool("draft_close_debt", "💸 Do'kon (yoki 🥗 Oziq-ovqat) qarzini OY BO'YICHA yopish qoralamasi. "
                 "mode=all — butun qarz («Akfa qarzi to'liq yopildi»); mode=month — faqat bitta oy («Noyabr oyidagi "
                 "Akfa qarzi yopildi», «ноябрьский долг закрыт»); mode=except — bitta oydan TASHQARI hammasi "
                 "(«Dekabr oyidan tashqari oziq-ovqat qarzi yopildi», «кроме декабря»). Karta: yopiladigan oylar, "
                 "ochiq qoladigan oy va aniq summa.",
                 {"store": {"type": S, "description": "Do'kon nomi yoki «Oziq-ovqat»"},
                  "mode": {"type": S, "description": "all | month | except"},
                  "month": {"type": S, "description": "Oy (noyabr / ноябрь / 11 / 2026-11) — month va except uchun"},
                  "year": {"type": S, "description": "Yil (ixtiyoriy)"}},
                 ["store", "mode"], _writer(Permission.MANAGE_DEBTS), self._w_close_debt, True),
            Tool("audit_who_entered", "🧾 Kim kiritdi? Mahsulot / do'kon / sana / izoh bo'yicha yozuvlarni KIM kiritgani "
                 "(ism, @username, telefon, vaqt, amal). «Bu ma'lumotni kim kiritdi?», «Petlya chiqimini kim "
                 "yozgan?», «12-dekabr oziq-ovqatni kim kiritdi?» (sana YYYY-MM-DD ko'rinishida).",
                 {"query": {"type": S, "description": "Mahsulot / do'kon nomi, sana (YYYY-MM-DD) yoki izoh"}},
                 ["query"], audit, self._r_audit_who),
            Tool("audit_user_entries", "🧾 Falonchi nimalar kiritgan? Foydalanuvchi (ism, @username, telefon yoki ID) "
                 "kiritgan oxirgi yozuvlar: ism, @username, telefon va yozuvlar ro'yxati.",
                 {"user": {"type": S, "description": "Ism, @username, telefon yoki Telegram ID"},
                  "limit": {"type": N, "description": "Nechta (default 20)"}},
                 ["user"], audit, self._r_audit_user),
            Tool("send_month_debt_report", "📑 Oylik qarzlar PDF (HAR BIR do'kon + 🥗 Oziq-ovqat: kunma-kun yozuvlar, "
                 "oyda qarzga olingan, to'langan, keyingi oyga o'tgan qoldiq) — Bossga yuborish qoralamasi. "
                 "«Oylik qarz hisobotini Bossga yubor», «noyabr oyi do'konlar hisobotini yubor», «Oziq-ovqatning "
                 "shu oylik hisobotini ber» (store=Oziq-ovqat).",
                 {"month": {"type": S, "description": "Oy (ixtiyoriy; bo'lmasa — joriy oy)"},
                  "store": {"type": S, "description": "Faqat shu do'kon / Oziq-ovqat (ixtiyoriy; bo'lmasa — hammasi)"},
                  "year": {"type": S, "description": "Yil (ixtiyoriy)"}},
                 [], _writer(Permission.MANAGE_DEBTS), self._w_month_report, True),
            Tool("draft_attendance", "📝 Yo'qlama qoralamasi (Google Sheets dagi ishchilar ro'yxati bo'yicha). "
                 "«Bugun hamma keldi, faqat Sardor kelmadi» -> everyone_present=yes, absent=Sardor. Ismlar vergul bilan.",
                 {"date": day,
                  "everyone_present": {"type": S, "description": "yes — qolgan hamma keldi"},
                  "present": {"type": S, "description": "Kelganlar (vergul bilan)"},
                  "absent": {"type": S, "description": "Sababsiz kelmaganlar (vergul bilan)"},
                  "excused": {"type": S, "description": "Sababli kelmaganlar (vergul bilan)"},
                  "send_to_boss": {"type": S, "description": "yes — saqlangach Bossga yuborish (kuniga 1 marta)"}},
                 [], _writer(Permission.MARK_ATTENDANCE), self._w_attendance, True),
            Tool("draft_worker", "👷 Ishchini yo'qlama jadvaliga qo'shish / o'chirish (👷 Ishchilar tugmasi bilan bir xil; "
                 "faqat JORIY oy bloki, eski oylar o'zgarmaydi). «Yangi ishchi Behruz, oyligi 2 mln» -> action=add; "
                 "«Sardorni bo'shatdik / ro'yxatdan o'chir» -> action=remove.",
                 {"action": {"type": S, "description": "add yoki remove"},
                  "name": {"type": S, "description": "Ishchi ismi"},
                  "salary": {"type": S, "description": "Oylik maosh (add; bo'sh bo'lsa — odatiy oylik)"},
                  "force": {"type": S, "description": "yes — o'xshash ism bor, lekin foydalanuvchi bu YANGI ishchi "
                                                      "ekanini tasdiqladi"}},
                 ["action", "name"], _writer(Permission.MANAGE_WORKERS), self._w_worker, True),
            Tool("draft_worker_mark", "✏️ BITTA ishchining BITTA kundagi davomatini o'zgartirish (+ keldi / - kelmadi), "
                 "butun ro'yxatsiz. «Behruz 21-dekabrda kelgan», «Behruz 21-dekabr plyus qo'y» -> status=+; «Furqat "
                 "19-dekabr kelmadi» -> status=-. O'tgan yoki bugungi sana. Bir nechta / hamma ishchi — draft_attendance.",
                 {"worker": {"type": S, "description": "Ishchi ismi, aytilganidek"},
                  "date": {"type": S, "description": "Sana YYYY-MM-DD yoki aytilganidek («21-dekabr», «kecha»)"},
                  "status": {"type": S, "description": "+ (keldi) yoki - (kelmadi)"}},
                 ["worker", "status"], _writer(Permission.MARK_ATTENDANCE), self._w_worker_mark, True),
            Tool("draft_holidays", "📅 Rasmiy dam kuni / dam kunlari (bayram, «ishlamaymiz»): bitta sana yoki oraliq, "
                 "o'tgan va KELASI sanalar ham mumkin, yildan yilga o'tishi ham. «Y-gacha», «до Y» yoki «Y-dan ish» — "
                 "Y ISH kuni: resume_date=Y, end_date bo'sh («31-dekabrdan 4-yanvargacha» -> start_date=31.12, "
                 "resume_date=04.01). «Y-gacha (shu jumladan)», «28–31 dekabr», «по Y» — end_date=Y. Ustunlar qizil "
                 "bo'ladi, belgilar tozalanadi, ushlanma bo'lmaydi, dam kunlari bot xabar yubormaydi.",
                 {"start_date": {"type": S, "description": "Birinchi dam kuni YYYY-MM-DD"},
                  "end_date": {"type": S, "description": "OXIRGI dam kuni YYYY-MM-DD (bitta kun bo'lsa bo'sh)"},
                  "resume_date": {"type": S, "description": "Ish boshlanadigan kun YYYY-MM-DD («Y-gacha», «Y-dan ish»)"},
                  "action": {"type": S, "description": "add (odatiy) yoki remove (dam kunini bekor qilish)"}},
                 ["start_date"], _writer(Permission.MARK_ATTENDANCE), self._w_holidays, True),
            Tool("list_holidays", "📅 E'lon qilingan dam olish kunlari ro'yxati va ishga chiqish sanasi («dam olish "
                 "kunlari ro'yxati», «qachon dam?»).", {}, [], _sees_holidays, self._t_holidays),
            Tool("draft_worker_salary", "💰 Ishchining «Oylik maosh»ini o'zgartirish (faqat JORIY oy). «Behruzning "
                 "oyligini 2 500 000 qilib qo'y», «Olmoshning maoshini 2 mln dan 2.5 mln ga o'zgartir» -> "
                 "new_salary=yangi summa (eskisi emas).",
                 {"worker": {"type": S, "description": "Ishchi ismi, aytilganidek"},
                  "new_salary": {"type": S, "description": "Yangi oylik, aynan aytilganidek («2 500 000», «2.5 mln»)"}},
                 ["worker", "new_salary"], _writer(Permission.MANAGE_WORKERS), self._w_worker_salary, True),
            Tool("create_product_category", "🏷 Yangi mahsulot kategoriyasi qoralamasi (menyular, avto-kategoriya, "
                 "hisobotlar va dashboardda darhol ko'rinadi).", {"name": {"type": S, "description": "Kategoriya nomi"}},
                 ["name"], _writer(Permission.MANAGE_WAREHOUSE), self._w_category, True),
            Tool("draft_directory", "👷 Usta yoki 📏 o'lchov birligini Справочник ga qo'shish / o'chirish.",
                 {"kind": {"type": S, "description": "master yoki unit"},
                  "action": {"type": S, "description": "add yoki delete"},
                  "value": {"type": S, "description": "Nomi"}}, ["kind", "action", "value"],
                 _writer(Permission.MANAGE_WAREHOUSE), self._w_directory, True),
            Tool("draft_send_shop_report", "📤 🥗 Kunlik oziq-ovqat xarajatini Bossga yuborish (🥗 menyudagi «📤 "
                 "Bossga yuborish» tugmasi bilan bir xil; kuniga 1 marta). «Oziq-ovqatni bossga yubor», «Kechagi "
                 "xarajatni bossga jo'nat».", {"date": day}, [], _writer(Permission.MARK_EXPENSES),
                 self._w_shop_send, True),
            Tool("draft_edit_product_details", "📦 Mahsulot ma'lumotlarini o'zgartirish (📦 Mahsulotlar → ✏️ "
                 "tahrirlash tugmasi bilan bir xil): o'lchov birligi (birlik), kategoriya, Мин. остаток (min norma) "
                 "yoki 1 karobkadagi dona (pack). «Petlya min normasi 20», «Vint birligi kg», «Kromka karobkada 10». "
                 "Faqat aytilgan maydonlarni bering. Nomni o'zgartirish — draft_rename_product.",
                 {"product": product, "unit": {"type": S, "description": "Yangi o'lchov birligi"},
                  "category": {"type": S, "description": "Yangi kategoriya (mavjudlaridan)"},
                  "min_stock": {"type": N, "description": "Yangi Мин. остаток (> 0)"},
                  "pack": {"type": N, "description": "1 karobkadagi dona (>= 1)"}},
                 ["product"], _writer(Permission.MANAGE_WAREHOUSE), self._w_product_details, True),
            Tool("draft_manage_category", "🏷 Mavjud kategoriyani qayta nomlash (action=rename, new_name) yoki "
                 "o'chirish (action=delete; unda mahsulot bo'lsa — o'chirilmaydi). «Kromka kategoriyasini Kromka "
                 "PVX deb o'zgartir», «Bo'yoq kategoriyasini o'chir».",
                 {"action": {"type": S, "description": "rename | delete"},
                  "category": {"type": S, "description": "Hozirgi kategoriya nomi"},
                  "new_name": {"type": S, "description": "Yangi nom (rename)"}},
                 ["action", "category"], _writer(Permission.MANAGE_WAREHOUSE), self._w_manage_category, True),
            Tool("draft_manage_user", "👥 Xodim / foydalanuvchi boshqaruvi (FAQAT Admin; 👥 Xodimlar & Ustalar "
                 "tugmalari bilan bir xil): action = approve (kutayotganni tasdiqlash + rol), reject (so'rovni rad "
                 "etish), set_role (rolni o'zgartirish), link_worker (ishchini yo'qlama jadvalidagi ism bilan "
                 "bog'lash), link_master (Usta ismiga bog'lash), phone (telefonni o'zgartirish), remove (tizimdan "
                 "chiqarish). Rollar: admin, boss, sklad (storekeeper), usta (master), ishchi (worker). "
                 "«Alini ustaga o'tkaz», «Yangi so'rovni sklad qilib tasdiqla», «Sardorni Sardor Karimov ga bog'la».",
                 {"action": {"type": S, "description": "approve | reject | set_role | link_worker | link_master | "
                                                       "phone | remove"},
                  "user": {"type": S, "description": "Ism, @username, telefon yoki Telegram ID (bo'sh — yagona "
                                                     "kutayotgan so'rov)"},
                  "role": {"type": S, "description": "admin | boss | sklad | usta | ishchi (approve / set_role)"},
                  "name": {"type": S, "description": "Bog'lanadigan ism (link_worker / link_master)"},
                  "phone": {"type": S, "description": "Yangi telefon (phone)"}},
                 ["action"], _writer(Permission.MANAGE_USERS), self._w_manage_user, True),
        ]

    def tools_for(self, role: Optional[Role]) -> List[Tool]:
        return [t for t in self._tools.values() if t.allow(role)]

    _NO_CACHE = {"export_file", "open_live_dashboard", "change_language", "get_store_statement", "payment_report",
                 "show_voice_guide", "product_info"}

    def _period(self, args: Dict[str, Any]):
        today = self.today()
        end = self._parse_day(args.get("end_date"), today) or today
        start = self._parse_day(args.get("start_date"), end) or end
        if start > end:
            start, end = end, start
        if (end - start).days > MAX_RANGE_DAYS:
            start = end - timedelta(days=MAX_RANGE_DAYS)
        return start, end

    @staticmethod
    def _product_row(p, lang: str = "uz", prices: bool = True) -> Dict[str, Any]:
        row = {"name": p.name, "display_name": localize_product_name(p.name, lang),
               "display_unit": localize_unit(p.unit, lang), "category": cat_label(p.category, lang) if p.category else "",
               "unit": p.unit, "stock": _r(p.stock),
               "min_norm": _r(p.min_stock), "low": bool(p.is_low), "pack": _r(p.pack)}
        if prices:                                   # 🧰 Usta — narxsiz (tugmalardagi kabi)
            row.update(avg_price_sum=_r(p.avg_price), stock_value_sum=_r(p.value or p.stock * p.avg_price))
        return row

    def _warm_snapshot(self, since: float) -> None:
        warm = getattr(self._wh, "warm", None)
        if warm is None:
            return
        import asyncio
        task = asyncio.get_running_loop().create_task(warm(since))
        self._warm_tasks.add(task)
        task.add_done_callback(self._warm_tasks.discard)

    async def _resolve(self, query: str):
        """(Product | None, nomzodlar). Aniq / qism-so'z / o'xshash; bir nechta bo'lsa — nomzodlar.
        AI so'rovi ichida: so'rov boshida parallel o'qilgan katalog; aks holda (menyu) yangi o'qish."""
        since = _TURN_START.get()
        catalog = await (self._wh.catalog(force=True) if since is None else self._wh.catalog(since=since))
        return self._match_product(query, catalog)

    @staticmethod
    def _match_product(query: str, catalog):
        names = [p.name for p in catalog]
        by = {p.name: p for p in catalog}
        query = normalize_query(query)                                      # 12.8 lik ruchka / ef 15 skoba
        hit = exact_match(query, names) or exact_any(query, names) or PQ.exact(query, names)   # «kromka 1.19 dona»
        if hit:
            return by[hit], []
        query = normalize_query(PQ.clean(query))                            # 🧹 «mahsuloti», «kram», «48 kg»
        code = staple_code(query) if is_staple_query(query) else ""
        if code:
            staples = [n for n in names if is_staple_query(n)]
            same = [n for n in staples if staple_code(n) == code]
            if len(same) == 1:
                return by[same[0]], []
            digits = re.sub(r"\D", "", code)
            near = [n for n in staples if staple_code(n)[:len(code)] == code] or \
                   [n for n in staples if re.sub(r"\D", "", staple_code(n)) == digits]
            return None, (near or staples)[:PICK_HITS]
        hit, hits = NM.match(NM.uncounted(query), names)   # 🎯 «polugarbatiy», so'z tartibi, hamma variantlar
        if not hit and not hits:
            hit, hits = PQ.find(query, names)      # 🧹 qo'shimchalar («50dan») ham katalogga qarab kesiladi
            if not hit and spoken_alias(query):    # «Salaska 50» -> «Салазки 50 см»
                hit, more = PQ.find(spoken_alias(query), names)
                hits = more or hits
            if not hit:                            # «petlya <tushunarsiz>» — butun oila ko'rsatiladi
                hits = list(dict.fromkeys([*hits, *NM.family(query, names)]))
        if hit:
            return by[hit], []
        return None, hits[:PICK_HITS]

    # ---- til ----
    async def _t_lang(self, ctx: Ctx, language: str = "") -> Any:
        code = str(language or "").strip().lower()[:2]
        raw = str(language or "").strip().lower()
        if raw.startswith(("cyr", "kir", "кир", "kr")):
            code = "cyrl"
        else:
            code = {"ру": "ru", "uz": "uz", "ru": "ru", "o'": "uz", "ўз": "uz", "уз": "uz", "lo": "uz"}.get(code, code)
        if code not in ("uz", "ru", "cyrl"):
            return {"error": "language must be uz (Latin), cyrl (Uzbek Cyrillic) or ru"}
        ctx.new_lang = code
        return {"status": "language_changed", "language": code,
                "note": "Reply with one short confirmation sentence in the NEW language."}

    async def _t_guide(self, ctx: Ctx) -> Any:
        ctx.guide = True
        return {"status": "report_shown", "note": "The guide window is shown to the user. Write nothing."}

    # ---- o'qish ----
    async def _t_search(self, ctx: Ctx, query: str = "") -> Any:
        catalog = await self._wh.catalog()
        names = [p.name for p in catalog]
        by = {p.name: p for p in catalog}
        product, cands = self._match_product(query, catalog)
        if product is None and len(cands) > 1:
            return {"error": "ambiguous", "candidates": cands}
        hits = [product.name] if product is not None else cands
        rows = []
        for n in (x for x in hits if x in by):
            row = self._product_row(by[n], ctx.lang, sees_prices(ctx.role))
            if sees_prices(ctx.role) and len(hits) <= 5:
                last = await self._wh.last_inflow(n)
                row.update(last_price_sum=_r(last.price) if last else None,
                           last_price_date=last.day.strftime("%d.%m.%Y") if last and last.day else "",
                           last_price_store=last.store if last else "")
            rows.append(row)
        return {"matches": rows}

    async def _t_product_info(self, ctx: Ctx, product: str = "") -> Any:
        found, cands = await self._resolve(_clean(product, 80))
        if found is None and len(cands) > 1:
            return {"error": "ambiguous", "candidates": cands}
        name = found.name if found is not None else (cands[0] if cands else "")
        if not name:
            return {"error": "not_found"}
        ctx.card = name
        return {"status": "report_shown", "note": "The product card is shown to the user. Do not add any text."}

    async def _direct_card(self, ctx: Ctx, text: str) -> Optional[AgentReply]:
        """📦 «... haqida ma'lumot» / «... oxirgi narxi qancha?» — Gemini'siz; aniq tovar bo'lmasa — None."""
        from app.services import pay_report as PR, product_card
        tool = self._tools.get("product_info")
        asked = product_card.asked_product(text)
        if not asked or tool is None or not tool.allow(ctx.role) or _NOT_PRODUCT_RE.search(asked):
            return None
        if PR.mentions_store(asked, await self._store_names()):
            return None
        found, cands = await self._resolve(asked)
        if found is not None:
            return AgentReply("", card=found.name)
        if len(cands) > 1:
            await self._product_pick(ctx, "product_info", {}, cands)
            if ctx.picks:
                return AgentReply("", picks=list(ctx.picks))
        return None

    async def _t_low(self, ctx: Ctx) -> Any:
        low = sorted(await self._wh.low_items(), key=lambda p: p.stock / (p.min_stock or 1))
        return {"count": len(low), "items": [self._product_row(p, ctx.lang, sees_prices(ctx.role)) for p in low[:40]]}

    async def _t_category(self, ctx: Ctx, category: str = "") -> Any:
        catalog = await self._wh.catalog()
        if not category:
            counts: Dict[str, int] = {}
            for p in catalog:
                counts[p.category or "—"] = counts.get(p.category or "—", 0) + 1
            return {"categories": counts, "products_total": len(catalog)}
        k = normalize(category)
        items = [p for p in catalog if k and k in normalize(p.category or "")]
        return {"category": category, "count": len(items),
                "items": [self._product_row(p, ctx.lang, sees_prices(ctx.role)) for p in items[:60]]}

    async def _t_value(self, ctx: Ctx) -> Any:
        by: Dict[str, float] = {}
        for p in await self._wh.catalog():
            by[p.category or "—"] = by.get(p.category or "—", 0.0) + (p.value or p.stock * p.avg_price)
        return {"total_sum": _r(sum(by.values())), "by_category_sum": {k: _r(v) for k, v in by.items()}}

    async def _t_unpriced(self, ctx: Ctx) -> Any:
        rows = await self._wh.unpriced()
        return {"count": len(rows), "items": [{"date": r.day.isoformat() if r.day else "", "name": r.name,
                                               "qty": _r(r.qty), "unit": r.unit, "supplier": r.supplier}
                                              for r in rows[:40]]}

    async def _t_new(self, ctx: Ctx, **args) -> Any:
        log = getattr(self._wh, "product_log", None)
        if log is None:
            return {"error": "not configured"}
        start, end = self._period(args)
        items = await log.between(start, end)
        return {"period": [start.isoformat(), end.isoformat()], "count": len(items),
                "items": [{"date": i.day, "name": i.name, "category": i.category, "unit": i.unit,
                           "min": _r(i.min_stock), "by": i.user_name} for i in items[:40]]}

    async def _t_flows(self, ctx: Ctx, **args) -> Any:
        start, end = self._period(args)
        summary = await self._flows.summary(start, end) if self._flows else {}
        out: Dict[str, Any] = {"period": [start.isoformat(), end.isoformat()]}
        for key, label in (("inflow", "prixod"), ("outflow", "rasxod")):
            s = summary.get(key)
            out[label] = {"rows": s.count if s else 0, "sum": _r(s.amount) if s else 0,
                          "top": [{"name": n, "qty": _r(q), "sum": _r(a)} for n, q, a in (s.top if s else [])]}
        today = self.today()
        if self._flows and start <= today <= end:            # bugungi qatorlar kunlik yopilishdan oldin ham
            try:
                deltas = await self._flows.preview(today)
                stored_today = await self._flows.summary(today, today)
                for key, label in (("inflow", "prixod"), ("outflow", "rasxod")):
                    d, already = deltas.get(key), stored_today.get(key)
                    if d and d.new_rows and not (already and already.count):
                        out[label]["rows"] += len(d.new_rows)
                        out[label]["sum"] = _r(out[label]["sum"] + sum(r.amount or 0 for r in d.new_rows))
            except Exception:
                logger.warning("AI: bugungi kirim/chiqimni o'qib bo'lmadi", exc_info=True)
        try:                                                 # 👷 chiqim qatorlari: kim, nima, qancha, summa
            rows = [e for e in await self._wh.all_entries("out") if e.day and start <= e.day <= end
                    and not is_system_adjustment(e.party)]
            rows.sort(key=lambda e: (e.day, e.row), reverse=True)
            out["rasxod"]["latest_rows"] = [
                {"date": e.day.isoformat(), "display_name": localize_product_name(e.name, ctx.lang),
                 "qty": _r(e.qty), "recipient": e.party or "—", "total_sum": _r(e.total) if e.total else 0}
                for e in rows[:20]]
        except Exception:
            logger.warning("AI: chiqim qatorlarini o'qib bo'lmadi", exc_info=True)
        return out

    async def _t_shop(self, ctx: Ctx, **args) -> Any:
        start, end = self._period(args)
        st = await self._shop.period_stats(start, end)
        return {"period": [start.isoformat(), end.isoformat()], "total_sum": _r(st.total),
                "per_day_sum": {d.isoformat(): _r(v) for d, v in sorted(st.per_day.items())},
                "days_without_amount": [d.isoformat() for d in st.missing][:31]}

    async def _t_other(self, ctx: Ctx, **args) -> Any:
        other = getattr(self._wh, "other", None)
        if other is None:
            return {"error": "not configured"}
        start, end = self._period(args)
        s = await other.summary(start, end)
        return {"period": [start.isoformat(), end.isoformat()], "total_sum": _r(s.total), "count": s.count,
                "by_category_sum": {k: _r(v) for k, v in s.by_category.items()},
                "rows": [{"date": r.day.isoformat(), "category": r.category, "description": r.description,
                          "sum": _r(r.amount)} for r in s.rows[:30]]}

    async def _t_period_report(self, ctx: Ctx, period: str = "", start_date: str = "", end_date: str = "",
                               sections: str = "", store: str = "", history: str = "") -> Any:
        """📅 Boss davr so'rovi: faqat so'ralgan davr raqamlari + hozirgi aktiv qarz; tarix — faqat so'ralsa."""
        from app.services.period_query import parse_period, wants_history
        today = self.today()
        p = parse_period(period, today) if period else None
        if p is not None:
            s, e, kind = p.start, p.end, p.kind
        elif start_date or end_date:
            (s, e), kind = self._period({"start_date": start_date, "end_date": end_date}), "range"
        else:
            return {"error": "period not understood — ask ONE short question: which day / week / month / range?"}
        if (e - s).days > MAX_RANGE_DAYS:
            s = e - timedelta(days=MAX_RANGE_DAYS)
        words = _plain(str(sections or "")).casefold()
        keys = {"kirim": ("kirim", "приход", "inflow", "кирим"), "chiqim": ("chiqim", "расход", "outflow", "чиқим"),
                "xarajat": ("xarajat", "расходы", "expense", "харажат", "oziq", "питан"),
                "qarz": ("qarz", "долг", "debt", "қарз"), "qoldiq": ("qoldiq", "остат", "stock", "қолдиқ")}
        want = {k for k, ws in keys.items() if any(w in words for w in ws)} or set(keys)
        args = {"start_date": s.isoformat(), "end_date": e.isoformat()}
        out: Dict[str, Any] = {"period": [s.isoformat(), e.isoformat()], "period_kind": kind,
                               "period_label": f"{s.strftime('%d.%m.%Y')} — {e.strftime('%d.%m.%Y')}"
                               if s != e else s.strftime("%d.%m.%Y")}
        if want & {"kirim", "chiqim"} and self._flows is not None:
            try:
                f = await self._t_flows(ctx, **args)
                for key, label in (("kirim", "prixod"), ("chiqim", "rasxod")):
                    if key in want:
                        x = f.get(label) or {}
                        out[key] = {"rows": x.get("rows", 0), "sum": x.get("sum", 0),
                                    "sum_text": format_uzs(x.get("sum", 0)), "top": (x.get("top") or [])[:5]}
            except Exception:
                logger.warning("period_report: kirim/chiqim", exc_info=True)
        if "xarajat" in want:
            food = other = 0.0
            cats: Dict[str, Any] = {}
            try:
                if self._shop is not None:
                    food = float((await self._t_shop(ctx, **args)).get("total_sum") or 0)
            except Exception:
                logger.warning("period_report: oziq-ovqat", exc_info=True)
            try:
                o = await self._t_other(ctx, **args)
                other, cats = float(o.get("total_sum") or 0), o.get("by_category_sum") or {}
            except Exception:
                logger.warning("period_report: boshqa xarajat", exc_info=True)
            out["xarajat"] = {"food_sum": _r(food), "other_sum": _r(other), "other_by_category": cats,
                              "total_sum": _r(food + other), "total_text": format_uzs(food + other)}
        if "qarz" in want and self._debts is not None:
            try:
                bals = await self._debts.balances(include_closed=True)
                name = None
                if store:
                    name, _sim = await self._debts.find_store(store)
                    bals = [b for b in bals if name and b.store == name] or bals
                if name:
                    rows = [x for x in await self._debts.entries(name, limit=100000) if s.isoformat() <= x.day <= e.isoformat()]
                    bought, paid = sum(x.purchase for x in rows), sum(x.paid for x in rows)
                else:
                    bought, paid = await self._debts.period_totals(s, e)
                active = sum(b.debt for b in bals if b.debt > 0.009)
                out["qarz"] = {"period_purchased": _r(bought), "period_paid": _r(paid),
                               "active_unpaid_now": _r(active), "active_unpaid_text": format_uzs(active),
                               "stores_with_debt": [{"store": b.store, "debt": _r(b.debt)}
                                                    for b in sorted(bals, key=lambda b: -b.debt) if b.debt > 0.009][:10]}
                if _yes(history) or wants_history(period):
                    pays = [x for x in await self._debts.entries(name or "", kind="payment", limit=100000)
                            if s.isoformat() <= x.day <= e.isoformat()]
                    out["qarz"]["payment_history"] = [{"date": x.day, "store": x.store, "paid": _r(x.paid),
                                                       "paid_text": format_uzs(x.paid)} for x in pays[:30]]
                    out["qarz"]["closures"] = [{"store": b.store, "closed_on": b.last_closed} for b in bals
                                               if b.last_closed and s.isoformat() <= b.last_closed <= e.isoformat()]
            except Exception:
                logger.warning("period_report: qarz", exc_info=True)
        if "qoldiq" in want:
            try:
                v = await self._t_value(ctx)
                if isinstance(v, dict):
                    out["qoldiq"] = dict(v, note="current warehouse snapshot (today), not historical")
            except Exception:
                logger.warning("period_report: qoldiq", exc_info=True)
        out["answer_rules"] = ("Reply in 3-6 short lines: the period label, then ONLY the requested figures in "
                               "'500,000 uzs' format, then the active unpaid debt if qarz was requested. Do NOT list "
                               "past payments unless payment_history is present.")
        return out

    async def _t_att(self, ctx: Ctx, **args) -> Any:
        from app.services.worker_ops import day_status, show_name
        t = get_texts(ctx.lang)
        start, end = self._period(args)
        st = await self._att.period_stats(start, end)
        out = {"period": [start.isoformat(), end.isoformat()], "recorded_days": st.recorded_days,
               "work_days": st.work_days,
               "workers": [{"name": show_name(t, w), "came": w.came, "absent": w.absent, "excused": w.excused}
                           for w in st.workers]}
        today = self.today()
        if start <= today <= end:                       # 📅 «Bugungi holat»: Kelgan / Kelmagan / Belgilanmagan
            try:
                status = await day_status(t, self._att, today)
                if status is not None:
                    out["today_status"] = status
            except Exception:
                logger.warning("AI: bugungi davomat holatini o'qib bo'lmadi", exc_info=True)
        return out

    async def _t_payroll(self, ctx: Ctx, year: Any = None, month: Any = None, worker: str = "") -> Any:
        today = self.today()
        y, m = int(_num(year) or today.year), int(_num(month) or today.month)
        if not 1 <= m <= 12:
            return {"error": "bad month"}
        until = today if (y, m) == (today.year, today.month) else (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
        rep = await self._att.month_payroll(y, m, until)
        if not rep.tab_found:
            return {"error": "attendance sheet not found"}
        out: Dict[str, Any] = {"year": y, "month": m, "work_days": rep.work_days}
        if rep.pays is None:
            out["error"] = "salary columns not found"
        else:
            from app.services.worker_ops import show_name
            t = get_texts(ctx.lang)
            # har bir yozuv — jadvalning alohida qatori; bir xil ismlar («Санжар», «Sanjar») qator raqami bilan
            out["workers"] = [{"name": show_name(t, p), "row": p.row, "salary": p.salary, "deduct_days": p.deduct_days,
                               "deduction": p.deduction, "payable": p.payable} for p in rep.pays]
            out["total_payable"] = sum(p.payable or 0 for p in rep.pays)
            if _clean(worker, 60):                       # 💰 «Behruz oyligi» — faqat shu ism(lar)
                from app.services.workers import find_workers
                idx = find_workers(_clean(worker, 60), [p.name for p in rep.pays])
                if not idx:
                    return {"error": "worker not found", "workers": [p.name for p in rep.pays]}
                out["workers"] = [out["workers"][i] for i in idx]
                out.pop("total_payable")
            out["note"] = ("Every entry is a DIFFERENT person (separate sheet row). List them all; never merge or drop "
                           "similar names, keep the row note in the name. If the user asked about one name and several "
                           "entries match, show all of them.")
        return out

    @staticmethod
    def _entry_json(e, lang: str = "uz") -> Dict[str, Any]:
        out = {"row": e.row, "date": e.day.isoformat() if e.day else "", "name": e.name,
               "display_name": localize_product_name(e.name, lang), "qty": _r(e.qty), "party": e.party}
        if e.kind == "in":
            out.update(unit=e.unit, price=_r(e.price) if e.price else 0, supplier=e.party, payment=_paid_as(e.party))
        else:
            # 👷 Расход: kim olgani (Мастер / Получатель) har doim ko'rsatiladi
            out.update(recipient=e.party or "—", purpose=e.purpose, total_sum=_r(e.total) if e.total else 0)
        return out

    async def _entries(self, kind: str, product: str = "", day: Optional[date] = None, limit: int = 10):
        entries = await self._wh.flow_entries("in" if kind == "inflow" else "out", product, day, limit=60)
        if day is None:                                      # sana aytilmagan: avval bugungilar
            today = [e for e in entries if e.day == self.today()]
            entries = today or entries
        return entries[:limit]

    async def _other_rows(self, text: str = "", day: Optional[date] = None):
        other = getattr(self._wh, "other", None)
        if other is None:
            return []
        rows = await other.rows(force=True)
        if day is not None:
            rows = [r for r in rows if r.day == day]
        if text:
            q = normalize(text)
            rows = [r for r in rows if q and (q in normalize(r.description) or q in normalize(r.category))] or rows
        return sorted(rows, key=lambda r: (r.day, r.row), reverse=True)

    def _no_today(self, ctx: Ctx, kind: str) -> str:
        key = {"inflow": "ai_no_today_in", "outflow": "ai_no_today_out"}.get(kind, "ai_no_today")
        return get_texts(ctx.lang)[key]

    async def _t_find(self, ctx: Ctx, kind: str = "", product: str = "", date: str = "") -> Any:
        day = self._parse_day(date, None)
        kind = (kind or "").strip().lower()
        if ctx.only_today or day == self.today():
            day, ctx.only_today = self.today(), True      # keyingi qidiruv ham eski sanaga o'tmaydi
        elif day is not None:
            ctx.find_day = day.isoformat()
        if kind in ("inflow", "outflow"):
            entries = await self._entries(kind, product, day)
            if not entries and ctx.only_today:
                message = self._no_today(ctx, kind)
                if _CHANGE_WORD.search(ctx.text):
                    ctx.notice = message
                return {"kind": kind, "count": 0, "entries": [], "message": message}
            return {"kind": kind, "count": len(entries), "entries": [self._entry_json(e, ctx.lang) for e in entries]}
        if kind == "other":
            rows = (await self._other_rows(product, day))[:10]
            return {"kind": kind, "entries": [{"row": r.row, "date": r.day.isoformat(), "category": r.category,
                                               "description": r.description, "amount": _r(r.amount)} for r in rows]}
        if kind == "shop":
            d = day or self.today()
            found = await self._shop.get_day(d)
            amount = found[1] if found and found[0] else None
            sent = bool(self._pending and await self._pending.is_sent("shop", d.isoformat()) is True)
            return {"kind": kind, "date": d.isoformat(), "amount": amount, "sent_to_boss": sent}
        return {"error": "kind must be inflow | outflow | other | shop"}

    # ---- yozish: qoralamalar ----
    @staticmethod
    def _is_unclear(ctx: Ctx, calls: Sequence[Tuple[str, Dict[str, Any], Any]]) -> bool:
        """🤔 Hech qanday natija yo'q: vosita umuman chaqirilmadi yoki hammasi xato qaytardi. Aniq sababi bor xatolar
        («message»: sana, qoldiq yetmasligi ...) va topilmagan tovar — tushunilgan buyruq, yo'riqnoma kerak emas."""
        if ctx.drafts or ctx.picks or ctx.files or ctx.list is not None or ctx.dashboard or ctx.new_lang:
            return False
        return all(isinstance(r, dict) and r.get("error") and not r.get("message") and r.get("error") != "not_found"
                   for _name, _args, r in calls)

    def _hint(self, text: str, role: Optional[Role], stores: Sequence[str] = ()) -> str:
        """⚡ Qisqa buyruq tahlili — faqat shu rolga ruxsat etilgan vosita bo'lsa."""
        parsed = parse_short(text, self.today(), stores)
        if parsed is None:
            return ""
        tool = self._tools.get(parsed[0])
        if tool is None or not tool.allow(role):
            return ""
        return format_hint(*parsed)

    async def _direct_report(self, text: str, role: Optional[Role]) -> Optional[Dict[str, str]]:
        """«naqdga olinganlarni ko'rsat», «Asilga yozilgan qarzlar» -> filtr; aniq do'kon aytilsa — model hal qiladi."""
        from app.services import pay_report as PR
        tool = self._tools.get("payment_report")
        if tool is None or not tool.allow(role) or self._debts is None:
            return None
        try:
            found = PR.parse_query(text, self.today(), await PR.actor_names(self._debts))
            if found is None and self._wh is not None:        # «Petlya kirimlari va narxlarini ko'rsat»
                names = [p.name for p in await self._wh.catalog()]
                found = PR.parse_product_history(text, self.today(), names)
        except Exception:
            logger.debug("Hisobot so'rovi tahlil qilinmadi", exc_info=True)
            return None
        if found is None:
            return None
        stores = await self._store_names()
        if PR.mentions_store(text, stores):
            if "keldi" not in found["q"] and "olin" not in found["q"] and found["m"] == "all":
                return None                              # sof do'kon savoli — do'kon hisoboti (model)
            found["st"] = next((x for x in stores if PR.mentions_store(text, [x])), "")
        return found

    async def _direct_holidays(self, ctx: Ctx, text: str) -> Optional[AgentReply]:
        """📅 «Dam olish kunlari ro'yxati» — Gemini'siz, SQLite dan."""
        tool = self._tools.get("list_holidays")
        if tool is None or self._att is None or not tool.allow(ctx.role) or not asks_holidays(text):
            return None
        await self._t_holidays(ctx)
        return AgentReply(ctx.notice)

    async def _direct_settle_all(self, ctx: Ctx, text: str) -> Optional[AgentReply]:
        tool = self._tools.get("draft_settle_all_debts")
        if tool is None or not tool.allow(ctx.role) or self._debts is None:
            return None
        parsed = parse_short(text, self.today())
        if parsed is None or parsed[0] != "draft_settle_all_debts":
            return None
        res = await self.run_tool("draft_settle_all_debts", {}, ctx)
        if ctx.drafts:
            return AgentReply("", drafts=list(ctx.drafts))
        msg = res.get("message") if isinstance(res, dict) else None
        return AgentReply(msg or get_texts(ctx.lang)["ai_fail_generic"])

    async def _store_names(self) -> List[str]:
        try:
            return list(await self._debts.stores()) if self._debts is not None else []
        except Exception:
            logger.debug("Do'konlar ro'yxati o'qilmadi", exc_info=True)
            return []

    def _pick(self, ctx: Ctx, tool: str, args: Dict[str, Any], param: str, options: Sequence[str]) -> Dict[str, Any]:
        """👆 1 bosishli tanlov: tugma bosilganda shu vosita `param=<tanlov>` bilan qayta ishga tushadi."""
        options = [str(o) for o in options if str(o).strip()][:8]
        if not options:
            return {"error": f"{param} required — ask the user once"}
        if any(pk["tool"] == tool and pk["args"] == args for pk in ctx.picks):
            return {"status": "awaiting_user_choice"}
        ctx.picks.append({"tool": tool, "args": {k: v for k, v in args.items() if v not in (None, "")},
                          "param": param, "options": options})
        return {"status": "awaiting_user_choice", "options": options,
                "note": "The user picks with one tap on the buttons. Do NOT ask in text and do not call again."}

    async def _product_pick(self, ctx: Ctx, tool: str, args: Dict[str, Any], cands: Sequence[str],
                            quiet: bool = False, param: str = "", values: Sequence[str] = ()) -> Dict[str, Any]:
        """👆 «Qaysi birini nazarda tutdingiz?» — qolgan hamma maydonlar (miqdor, narx, usta, sana) saqlanadi."""
        t = get_texts(ctx.lang)
        param = param or _PRODUCT_TOOLS[tool]
        by = {p.name: p for p in await self._wh.catalog()}
        cands = [c for c in cands if c in by][:PICK_HITS]
        if not cands:
            return {"error": "not_found"}
        options = list(values[:len(cands)]) or list(cands)
        labels = [f"{localize_product_name(c, ctx.lang)} ({_n(by[c].stock)} {localize_unit(by[c].unit, ctx.lang)})"
                  for c in cands]
        query = args.get(param)
        if tool == "draft_inflow" and query:
            options.append(NEW_PRODUCT)                      # yaqin mosliklar + ➕ yangi tovar + ❌
            labels.append(t["np_pick_new"].format(name=_clean(PQ.new_name(query), 40)))
        if quiet:
            args["notify_boss"] = "false"
        if ctx.said_cash and tool in ("draft_inflow", "draft_store_purchase"):
            args["payment"] = "cash"
        qty = args.get("quantity")
        head = t["prod_pick"] + (f"\n🔢 {_esc(qty)}" if qty not in (None, "") else "")
        ctx.picks.append({"tool": tool, "args": {k: v for k, v in args.items() if v not in (None, "")},
                          "param": param, "options": options, "labels": labels, "text": head, "icon": "📦"})
        return {"status": "awaiting_user_choice", "options": labels,
                "note": "Buttons were shown («Qaysi birini nazarda tutdingiz?»). Do NOT ask in text, do not call again."}

    def _draft(self, ctx: Ctx, kind: str, payload: Dict[str, Any], card: str,
               future: Optional[date] = None) -> Dict[str, Any]:
        if len(ctx.drafts) >= MAX_DRAFTS_PER_ASK:
            return {"error": "too many drafts in one message"}
        if future is not None:
            # 📅 Kelajak sana: HECH NARSA yozilmaydi. Karta ogohlantirish bilan; faqat
            # [📅 Bugungi sana (...) bilan kiritish] aniq bosilsa — bugungi sana bilan saqlanadi.
            from app.utils.dates import future_date_text
            payload["future_iso"] = future.isoformat()
            card = future_date_text(future, self.today(), get_texts(ctx.lang)) + "\n\n" + card
        from app.services.boss_ledger import DEFERRED_KINDS
        source = "menu" if ctx.trusted else "ai"
        if source == "ai" and kind in DEFERRED_KINDS and "notify_boss" not in payload:
            # 🎙 ovoz / matn AI yozuvi: Bossga darhol emas — «Bossga yuborilmadi», 20:00 kechki hisobotda jamlanadi
            payload["notify_boss"] = False
            payload["deferred"] = True
        d = self.drafts.add(ctx.user_id, kind, payload, card, source=source)
        if PC.is_purchase(d):                       # 🏪 ixcham karta payload dan chiziladi (keyin joyida o'zgaradi)
            d.card = PC.render(get_texts(ctx.lang), d)
        ctx.drafts.append(d)
        if future is not None:
            return {"status": "blocked_future_date", "draft_id": d.id, "requested_date": future.isoformat(),
                    "today": self.today().isoformat(),
                    "note": ("NOT saved: the date is in the future. The card asks the user to save it with "
                             "today's date (📅 button) or cancel. Do not retry with another date.")}
        return {"status": "awaiting_user_confirmation", "draft_id": d.id,
                "note": "Saved NOT yet. The user must press ✅ Tasdiqlash on the card."}

    async def _resolve_any(self, query: str):
        return await self._resolve(query)

    async def _need_product(self, query: str):
        p, cands = await self._resolve(query)
        if p is None:
            return None, ({"error": "ambiguous", "candidates": cands} if cands else
                          {"error": "not_found", "hint": "Offer draft_new_product (ask unit and min_stock)."})
        return p, None

    async def _w_inflow(self, ctx: Ctx, product: str = "", quantity: Any = None, unit_mode: str = "unit",
                        price_per_unit: Any = None, price_per_box: Any = None, supplier: str = "",
                        date: str = "", payment: str = "", unit: str = "", new_product: str = "") -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        is_new = False
        if _yes(new_product) or (err and err.get("error") == "not_found"):
            name = _new_name(product)
            if name and (_num(quantity) or 0) > 0:          # ➕ katalogda yo'q: qo'shib, kirimni ham yozish taklifi
                p, err, is_new = SimpleNamespace(name=name, unit=_new_unit(unit), stock=0.0, pack=1.0), None, True
        if err:
            return err
        if any(p.name in (d.payload.get("credit_items") or []) for d in ctx.drafts if d.kind == "debt_purchase"):
            return {"status": "already_included", "note": "The credit purchase card already records this Приход."}
        q = _num(quantity)
        if not q or q <= 0:
            return {"error": "quantity must be > 0"}
        box = str(unit_mode or "").lower().startswith(("box", "kar", "кор", "пач", "упак")) and p.pack > 1
        qty = q * p.pack if box else q
        price = _num(price_per_unit)
        box_price = _num(price_per_box)
        if box_price and box_price > 0:
            price = box_price / (p.pack if p.pack > 1 else 1)
        last_used = False
        if price is None and box_price is None and not is_new:   # narx aytilmadi: oxirgi narx
            last = await self._wh.last_price(p.name)
            if last:
                price, last_used = last, True
        price = price if price and price > 0 else None
        day = self._parse_day(date, self.today())
        future = None
        if day > self.today():                               # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, self.today()
        payload = {"name": p.name, "unit": p.unit, "qty": qty, "price": price, "supplier": "",
                   "boxes": q if box else 0.0, "pack": p.pack, "iso": day.isoformat()}
        if last_used:
            payload["last_price"] = True
        if is_new:
            payload["new_product"] = True
        if self._is_cash(ctx, payment):
            payload["cash"] = True
        said = _clean(product, 80)
        if not is_new and said:
            from app.services import credit_inflow as CI
            if not CI.is_exact(said, p.name):               # qo'shimcha / qisman moslik — kartada so'raladi
                others = [x.name for x in CI.suggest(said, await self._wh.catalog(), limit=NM.LIMIT)
                          if x.name != p.name]
                payload["lines"] = [{"q": said, "qty": qty, "unit": "", "price": None, "name": None, "base": qty,
                                     "cands": [p.name, *others][:NM.LIMIT]}]
        res = await self._store_draft(ctx, "inflow", payload, _clean(supplier, 60), future)
        if last_used:
            res["price_used"] = {"last_price": _r(price)}
        return res

    @staticmethod
    def _is_cash(ctx: Ctx, payment: Any) -> bool:
        s = str(payment or "").strip().lower()
        return ctx.said_cash or s in ("cash", "paid", "naqd") or (bool(s) and PC.wants_cash(s))

    async def _store_draft(self, ctx: Ctx, kind: str, payload: Dict[str, Any], store: str,
                           future: Optional[date] = None) -> Dict[str, Any]:
        """🏪 Kirim / xarid kartasi. Do'kon aytilmagan yoki noaniq — «Qaysi do'kondan keldi?» tugmalari bilan
        (tovar, miqdor, narx, sana kartada saqlanib turadi)."""
        product = str(payload.get("name") or "")
        res = self._draft(ctx, kind, payload, "", future=future)
        if "draft_id" not in res:
            return res
        d = ctx.drafts[-1]
        if store:
            await PC.apply_store_text(d, store, self._debts, self._wh, allow_new=True)
        if PC.needs_store(d):
            d.ask_store = True
            if not d.store_opts:
                d.store_opts = await PC.store_options(self._debts, self._wh, product)
        d.card = PC.render(get_texts(ctx.lang), d)
        if d.ask_store and res.get("status") == "awaiting_user_confirmation":
            return {"status": "awaiting_user_choice", "draft_id": d.id,
                    "note": "Store buttons were shown («Qaysi do'kondan keldi?»). Do NOT ask in text and do not call "
                            "again; if the user names the store, call change_draft_store."}
        return res

    async def _w_change_store(self, ctx: Ctx, store: str = "") -> Any:
        """🏪 Ochiq kartada faqat do'kon almashadi."""
        d = self.drafts.latest(ctx.user_id, PC.KINDS)
        raw = PC.as_store_name(store) or _clean(store, 60)
        if d is None:
            return {"error": "no open purchase card — nothing to change"}
        if not raw:
            return {"error": "store name required"}
        await PC.apply_store_text(d, raw, self._debts, self._wh, allow_new=True)
        d.card = PC.render(get_texts(ctx.lang), d)
        if d not in ctx.drafts:
            ctx.drafts.append(d)
        return {"status": "awaiting_user_confirmation", "draft_id": d.id, "store": PC.store_of(d.payload)}

    async def _w_mark_cash(self, ctx: Ctx, product: str = "", store: str = "", date: str = "", entry: str = "") -> Any:
        """💵 Ochiq karta — naqdga o'tadi; yozilgan kirim — qarzdan olish kartasi (Приход qoladi)."""
        from app.services import arrival_debt as AD
        t = get_texts(ctx.lang)
        if self._debts is None:
            return {"error": "not configured"}
        m = re.search(r"\d+", str(entry or ""))
        d = None if m or product or date else self.drafts.latest(ctx.user_id, PC.KINDS)
        if d is not None and (not store or _key_eq(PC.store_of(d.payload), await self._debts.canonical_store(store))):
            if d.kind == "debt_purchase" and not PC.can_be_cash(d):
                return {"error": "no warehouse item in this purchase", "message": _plain(t["pc_cash_no_item"])}
            PC.toggle_cash(d, True)
            d.card = PC.render(t, d)
            if d not in ctx.drafts:
                ctx.drafts.append(d)
            return {"status": "awaiting_user_confirmation", "draft_id": d.id}
        if m:
            e = await self._debts.entry(int(m.group()))
        else:
            name = ""
            if _clean(product, 80):
                p, err = await self._need_product(product)
                if err:
                    return err
                name = p.name
            canon = await self._debts.canonical_store(store) if _clean(store, 60) else ""
            rows = await AD.linked_entries(self._debts, self._wh, name, canon, self._parse_day(date, None))
            if len(rows) > 1:
                opts = [f"#{x['debt_id']} · {x['day'].strftime('%d.%m') if x['day'] else ''} · {x['store']} · "
                        f"{localize_product_name(x['name'], ctx.lang)} {_n(x['qty'])}" for x in rows]
                ctx.picks.append({"tool": "draft_mark_cash", "args": {}, "param": "entry", "options": opts,
                                  "text": t["tc_pick"], "icon": "💵"})
                return {"status": "awaiting_user_choice", "options": opts}
            e = await self._debts.entry(rows[0]["debt_id"]) if rows else None
        if e is None or e.kind != "purchase":
            return {"error": "not found", "message": _plain(t["tc_none"])}
        payload, card = AD.cash_card(t, e)
        return self._draft(ctx, "to_cash", payload, card)

    async def _w_outflow(self, ctx: Ctx, product: str = "", quantity: Any = None, recipient: str = "",
                         purpose: str = "", new_recipient: str = "", date: str = "") -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        if err:
            return err
        qty = _num(quantity)
        if not qty or qty <= 0:
            return {"error": "quantity must be > 0"}
        reserved = sum(float(d.payload.get("qty") or 0) for d in ctx.drafts
                       if d.kind == "outflow" and d.payload.get("name") == p.name)
        available = p.stock - reserved
        if qty > available + 1e-9:
            return {"error": "insufficient_stock", "stock": _r(available), "unit": p.unit, "message": _neg(ctx.lang, p.name, available, p.unit, qty)}
        recipient = _clean(recipient, 60)
        from app.services.warehouse import RECIPIENT
        if ctx.role == Role.MASTER:                  # 🧰 Usta FAQAT o'zi uchun oladi (Справочник «Мастера» dagi ismi)
            if not ctx.master_name:
                return {"error": "master_not_linked", "message": _plain(get_texts(ctx.lang)["m_not_linked"])}
            recipient = ctx.master_name
        if not recipient:                            # 👆 «Petlya 10 chiqim» — usta tugmalari (2-ovozli xabar shart emas)
            return self._pick(ctx, "draft_outflow", {"product": p.name, "quantity": qty, "purpose": purpose,
                                                     "date": date}, "recipient",
                              await self._wh.top_names(RECIPIENT, 8))
        canon, similar = ((recipient, []) if ctx.role == Role.MASTER
                          else await self._wh.resolve_name(RECIPIENT, recipient))       # «Samadga» -> «Самад Уста»
        new_party = False
        if canon:
            recipient = canon
        elif _yes(new_recipient):
            new_party = True                       # foydalanuvchi YANGI usta ekanini tasdiqladi
        elif similar:
            return self._pick(ctx, "draft_outflow", {"product": p.name, "quantity": qty, "purpose": purpose,
                                                     "date": date}, "recipient", list(similar)[:8])
        elif not _yes(new_recipient):
            return {"error": "new master — not in Справочник. Ask the user to confirm adding it "
                             "(then call again with new_recipient=yes)",
                    "spoken": recipient, "known_recipients": await self._wh.top_names(RECIPIENT, 8)}
        else:
            new_party = True
        purpose = _clean(purpose, 100)
        day = self._parse_day(date, self.today())
        future = None
        if day > self.today():                               # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, self.today()
        card = t["ai_d_outflow"].format(name=pn(ctx.lang, p.name), qty=_n(qty), unit=pu(ctx.lang, p.unit),
                                        stock=_n(available), after=_n(available - qty), who=_esc(recipient),
                                        purpose=f" · 🛠 {_esc(purpose)}" if purpose else "",
                                        date=day.strftime("%d.%m.%Y"))
        if new_party:
            card += "\n" + t["ai_d_new_master"].format(name=_esc(recipient))
        return self._draft(ctx, "outflow", {"name": p.name, "unit": p.unit, "qty": qty, "recipient": recipient,
                                            "purpose": purpose, "iso": day.isoformat()}, card, future=future)

    async def _t_my_outflows(self, ctx: Ctx, recipient: str = "", limit: Any = None) -> Any:
        """📋 Ustaning chiqimlari (Usta rolida yo'q)."""
        who = _clean(recipient, 60)
        if who:
            from app.services.warehouse import RECIPIENT
            canon, _similar = await self._wh.resolve_name(RECIPIENT, who)
            who = canon or who
        n = max(1, min(int(_num(limit) or 15), 50))
        entries = await self._wh.flow_entries("out", limit=100_000)
        key = " ".join(who.split()).casefold()
        own = [e for e in entries if not key or " ".join(str(e.party or "").split()).casefold() == key][:n]
        prices = sees_prices(ctx.role)
        items = []
        for e in own:
            row = {"date": e.day.isoformat() if e.day else "", "product": localize_product_name(e.name, ctx.lang),
                   "qty": _r(e.qty), "unit": localize_unit(e.unit, ctx.lang), "recipient": e.party or ""}
            if prices and e.total is not None:
                row["amount_sum"] = _r(e.total)
            items.append(row)
        return {"recipient": who, "count": len(items), "items": items}

    async def _find_entry(self, kind: str, row: Any):
        r = int(_num(row) or 0)
        entries = await self._wh.flow_entries("in" if kind == "inflow" else "out", "", None, limit=100000)
        return next((e for e in entries if e.row == r), None)

    async def _w_edit(self, ctx: Ctx, kind: str = "", row: Any = None, quantity: Any = None,
                      price_per_unit: Any = None, party: str = "", purpose: str = "", new_date: str = "",
                      amount: Any = None, category: str = "", description: str = "") -> Any:
        t = get_texts(ctx.lang)
        kind = (kind or "").strip().lower()
        changes: List[str] = []
        fields: Dict[str, Any] = {}
        nd = self._parse_day(new_date, None)
        if nd and nd > self.today():
            return {"error": "future date"}
        if kind in ("inflow", "outflow"):
            e = await self._find_entry(kind, row)
            if e is None:
                return {"error": "row not found — call find_entries again"}
            if ctx.only_today and nd is None and e.day != self.today():
                ctx.notice = self._no_today(ctx, kind)
                return {"error": "not_today", "message": ctx.notice}
            q = _num(quantity)
            if q is not None:
                if q <= 0:
                    return {"error": "quantity must be > 0 (to remove the row use draft_delete_entry)"}
                p = await self._wh.product(e.name, force=True)        # yangi (keshsiz) qoldiq
                if kind == "outflow" and q > e.qty and p is not None and q - e.qty > p.stock + 1e-9:
                    return {"error": "insufficient_stock", "stock": _r(p.stock), "unit": p.unit, "message": _neg(ctx.lang, e.name, p.stock, p.unit, q - e.qty)}
                if kind == "inflow" and q < e.qty and p is not None and p.stock - (e.qty - q) < -1e-9:
                    # kirimni kamaytirish qoldiqni manfiy qiladi
                    return {"error": "insufficient_stock", "stock": _r(p.stock), "unit": p.unit, "message": _neg(ctx.lang, e.name, p.stock, p.unit, e.qty - q)}
                fields["qty"] = q
                changes.append(t["ai_ch_qty"].format(old=_n(e.qty), new=_n(q)))
            if kind == "inflow" and price_per_unit is not None and _num(price_per_unit) is not None:
                pr = _num(price_per_unit) or None
                fields["price"] = pr
                changes.append(t["ai_ch_price"].format(old=_n(e.price) if e.price else "—",
                                                       new=_n(pr) if pr else t["wh_price_later_mark"]))
            if party:
                fields["party"] = _clean(party, 60)
                changes.append(t["ai_ch_party"].format(old=_esc(e.party or "—"), new=_esc(fields["party"])))
            if kind == "outflow" and purpose:
                fields["purpose"] = _clean(purpose, 100)
                changes.append(t["ai_ch_purpose"].format(old=_esc(e.purpose or "—"),
                                                         new=_esc(fields["purpose"])))
            if nd:
                fields["iso"] = nd.isoformat()
                changes.append(t["ai_ch_date"].format(old=e.day.strftime("%d.%m.%Y") if e.day else "—",
                                                      new=nd.strftime("%d.%m.%Y")))
            if not fields:
                return {"error": "nothing to change"}
            card = t["ai_d_edit_in" if kind == "inflow" else "ai_d_edit_out"].format(
                date=e.day.strftime("%d.%m.%Y") if e.day else "—", row=e.row, name=pn(ctx.lang, e.name),
                changes="\n".join(changes))
            return self._draft(ctx, "edit_in" if kind == "inflow" else "edit_out",
                               {"expect": e.expect(), "fields": fields, "name": e.name}, card)
        if kind == "other":
            from app.services.other_expenses import DEFAULT_CATEGORIES as OTHER
            rows = await self._other_rows()
            r = next((x for x in rows if x.row == int(_num(row) or 0)), None)
            if r is None:
                return {"error": "row not found — call find_entries again"}
            if amount is not None and str(amount).strip():
                v = _money(amount)
                if not v or v <= 0:
                    return {"error": "amount not understood"}
                fields["amount"] = v
                changes.append(t["ai_ch_amount"].format(old=_n(r.amount), new=_n(v)))
            if category:
                k = normalize(category)
                cat = next((c for c, uz, ru in OTHER if k and (k in normalize(c) or k in normalize(uz)
                                                               or k in normalize(ru))), None)
                if cat is None:
                    return {"error": "unknown category", "categories": [c for c, _u, _r2 in OTHER]}
                fields["category"] = cat
                changes.append(t["ai_ch_category"].format(old=_esc(r.category), new=_esc(cat)))
            if description:
                fields["description"] = _clean(description, 200)
                changes.append(t["ai_ch_desc"].format(old=_esc(r.description),
                                                      new=_esc(fields["description"])))
            if nd:
                fields["iso"] = nd.isoformat()
                changes.append(t["ai_ch_date"].format(old=r.day.strftime("%d.%m.%Y"), new=nd.strftime("%d.%m.%Y")))
            if not fields:
                return {"error": "nothing to change"}
            card = t["ai_d_edit_other"].format(date=r.day.strftime("%d.%m.%Y"), desc=_esc(r.description),
                                               changes="\n".join(changes))
            return self._draft(ctx, "edit_other", {"expect": r.expect(), "fields": fields}, card)
        if kind == "shop":
            return {"error": "use draft_shop_expense with the date to change a store expense"}
        return {"error": "kind must be inflow | outflow | other"}

    async def _w_delete(self, ctx: Ctx, kind: str = "", row: Any = None, date: str = "", reason: str = "") -> Any:
        t = get_texts(ctx.lang)
        kind = (kind or "").strip().lower()
        if kind in ("inflow", "outflow"):
            e = await self._find_entry(kind, row)
            if e is None:
                return {"error": "row not found — call find_entries again"}
            rows = await self._delete_candidates(ctx, kind, e)
            if not rows:                                      # «bugungi» so'ralgan, bugun bunday yozuv yo'q
                ctx.notice = self._no_today(ctx, kind)
                return {"error": "not_today", "message": ctx.notice}
            e = rows[0]
            if len(rows) == 1 and kind == "inflow":           # kirimni o'chirish qoldiqni manfiy qilmasin
                p = await self._wh.product(e.name, force=True)
                if p is not None and p.stock - e.qty < -1e-9:
                    return {"error": "insufficient_stock", "stock": _r(p.stock), "unit": p.unit, "message": _neg(ctx.lang, e.name, p.stock, p.unit, e.qty)}
            real = "del_in" if kind == "inflow" else "del_out"
            choices = [self._delete_choice(ctx, real, x) for x in rows]
            if len(choices) == 1:
                return self._draft(ctx, real, {"expect": e.expect(), "name": e.name}, choices[0]["card"])
            # bir nechta mos yozuv — sana, miqdor, summa, do'kon tugmalari: aynan kerakligi tanlanadi
            out = self._draft(ctx, real, {"name": e.name},
                              t["ai_pick_row"].format(name=_esc(pn(ctx.lang, e.name))))
            if "error" not in out:
                ctx.drafts[-1].kind = "del_choose"
                ctx.drafts[-1].payload["choices"] = choices
            return out
        if kind == "other":
            rows = await self._other_rows()
            r = next((x for x in rows if x.row == int(_num(row) or 0)), None)
            if r is None:
                return {"error": "row not found — call find_entries again"}
            from app.services.other_expenses import category_label as other_label
            card = t["ai_d_del_other"].format(date=r.day.strftime("%d.%m.%Y"), cat=_esc(other_label(r.category, ctx.lang)),
                                              desc=_esc(r.description), amount=_n(r.amount))
            return self._draft(ctx, "del_other", {"expect": r.expect()}, card)
        if kind == "shop":
            d = self._parse_day(date, self.today())
            found = await self._shop.get_day(d)
            old = found[1] if found and found[0] else None
            if not old:
                return {"error": "no store expense on this date"}
            sent = bool(self._pending and await self._pending.is_sent("shop", d.isoformat()) is True)
            reason = _clean(reason, 200)
            if sent and not reason:
                return {"error": "reason required: this day was already reported to the Boss"}
            card = t["ai_d_clear_shop"].format(date=d.strftime("%d.%m.%Y"), old=_n(old))
            if sent:
                card += t["ai_d_shop_audit"].format(reason=_esc(reason))
            return self._draft(ctx, "clear_shop", {"iso": d.isoformat(), "old": old, "audit": sent,
                                                   "reason": reason}, card)
        return {"error": "kind must be inflow | outflow | other | shop"}

    async def _delete_candidates(self, ctx: Ctx, kind: str, chosen) -> list:
        """O'chirishga mos yozuvlar: bugungilar birinchi, keyin eng yangi sana, katta qator. Aytilgan sana / miqdor
        bilan toraytiriladi; «bugun» deyilgan bo'lsa eski yozuv hech qachon qaytmaydi."""
        from app.utils.date_text import strip_day
        rows = await self._wh.flow_entries("in" if kind == "inflow" else "out", "", None, limit=100000)
        same = [x for x in rows if _key_eq(x.name, chosen.name)]          # sana, qator bo'yicha yangisi birinchi
        day = ctx.find_day or ctx.said_day
        if ctx.only_today:
            same = [x for x in same if x.day == self.today()]
        elif day:
            same = [x for x in same if x.day and x.day.isoformat() == day] or same
        else:
            today = [x for x in same if x.day == self.today()]
            if today:                                  # model eski qatorni ko'rsatsa ham bugungisi birinchi
                same = today + ([chosen] if chosen.day != self.today() else [])
        said = {float(n.replace(",", ".")) for n in re.findall(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w.,])",
                                                             strip_day(ctx.text, self.today()))} if ctx.text else set()
        same = [x for x in same if x.qty in said] or same
        return same[:6]

    def _delete_choice(self, ctx: Ctx, real: str, e) -> Dict[str, Any]:
        t = get_texts(ctx.lang)
        day = e.day.strftime("%d.%m.%Y") if e.day else "—"
        card = t["ai_d_del_in" if real == "del_in" else "ai_d_del_out"].format(
            date=day, row=e.row, name=pn(ctx.lang, e.name), qty=_n(e.qty), unit=pu(ctx.lang, e.unit),
            party=_esc(e.party or "—"), purpose=_esc(e.purpose or "—"),
            price=f"{format_uzs(e.price)}" if e.price else t["wh_price_later_mark"])
        total = e.total or (e.qty * e.price if e.price else 0)
        label = [f"📅 {day[:5]}", f"{_n(e.qty)} {pu(ctx.lang, e.unit) if e.unit else ''}".strip(),
                 format_uzs(total) if total else "", e.party or ""]
        return {"kind": real, "expect": e.expect(), "name": e.name, "qty": e.qty, "card": card,
                "label": " · ".join(x for x in label if x)}

    async def _w_product(self, ctx: Ctx, name: str = "", category: str = "", unit: str = "", min_stock: Any = None,
                         pack: Any = None) -> Any:
        t = get_texts(ctx.lang)
        name = _clean(name, 100)
        catalog = await self._wh.catalog(force=True)
        names = [p.name for p in catalog]
        dup = PQ.exact(name, names)
        if not dup and not kromka.is_kromka(name):
            name = PQ.new_name(name)                      # 🧹 «mahsulot», «kram», «-dan» siz saqlanadi
        if len(name) < 2:
            return {"error": "name required"}
        if dup:
            return {"error": "already_exists", "name": dup}
        cats = await self._wh.all_categories()
        unit = _clean(unit, 15)
        if kromka.is_kromka(name):
            size = kromka.parse_size(name)
            if not size:
                return {"error": "kromka size required", "sizes": list(kromka.SIZES)}
            name, cat, unit = kromka.build_name(kromka.color_of(name) or "ПВХ", size), kromka.CATEGORY, kromka.UNIT
        else:
            cat = None
            if category:
                k = category.strip().casefold()
                cat = next((c for c in cats if k in (c.casefold(), cat_label(c, ctx.lang).casefold())
                            or k in c.casefold()), None)
            cat = cat or suggest_category(name, [(p.name, p.category) for p in catalog])
            if not cat:
                return {"error": "category required", "categories": cats}
        if not unit:
            return {"error": "unit required", "units": await self._wh.units()}
        if not kromka.is_kromka(name):
            cu = await self._wh.canonical_unit(unit)               # «dona» / «ta» -> «шт»
            if cu is None:
                return {"error": "unknown unit — choose from Справочник", "units": await self._wh.units()}
            unit = cu
        mn = _num(min_stock)
        if not mn or mn <= 0:
            return {"error": "min_stock must be > 0 (mandatory)"}
        pk = _num(pack) or 1.0
        pk = float(int(pk)) if pk >= 1 else 1.0
        card = t["ai_d_product"].format(name=_esc(name), cat=_esc(cat_label(cat, ctx.lang)),
                                        unit=_esc(unit), pack=_n(pk), min=_n(mn))
        return self._draft(ctx, "product", {"name": name, "category": cat, "unit": unit, "pack": pk, "min": mn},
                           card)

    async def _w_rename(self, ctx: Ctx, product: str = "", new_name: str = "", language: str = "") -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        if err:
            return err
        new = _clean(new_name, 100)
        if len(new) < 2:
            return {"error": "new_name required"}
        raw = str(language or "").strip().lower()
        asked = ("cyrl" if raw in ("cyrl", "cyrillic", "kirill", "кирилл") else "uz" if raw in ("uz", "latin", "lotin")
                 else "ru" if raw in ("ru", "rus", "russian", "рус", "русский") else None)
        lg = ctx.lang if ctx.lang in ("uz", "cyrl", "ru") else "uz"
        if (asked is not None and asked != lg) or script_conflict(new, lg):
            # 🌐 til qulfi: faqat joriy bot tilidagi ustun va shu tildagi yozuv (boshqa til — avval tilni almashtirish)
            return {"error": "language_locked", "message": t["ai_rename_lang_lock"]}
        if lg != "ru":
            card = t["ai_d_rename_lang"].format(old=_esc(localize_product_name(p.name, lg)),
                                                new=_esc(new), lang=LANG_NAMES_SHORT[lg], canon=_esc(p.name))
            return self._draft(ctx, "rename", {"old": p.name, "new": new, "lang": lg}, card)
        dup = exact_match(new, [x.name for x in await self._wh.catalog()])
        if dup and dup != p.name:
            return {"error": "already_exists", "name": dup}
        card = t["ai_d_rename"].format(old=_esc(p.name), new=_esc(new))
        return self._draft(ctx, "rename", {"old": p.name, "new": new, "lang": "ru"}, card)

    async def _w_del_product(self, ctx: Ctx, product: str = "") -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        if err:
            return err
        card = t["ai_d_del_product"].format(name=pn(ctx.lang, p.name), stock=_n(p.stock), unit=pu(ctx.lang, p.unit))
        return self._draft(ctx, "del_product", {"name": p.name}, card)

    async def _w_adjust(self, ctx: Ctx, product: str = "", delta: Any = None, target_stock: Any = None) -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        if err:
            return err
        target = _num(target_stock) if target_stock not in (None, "") else None
        if target is not None:
            if target < 0:
                return {"error": "target_stock must be >= 0"}
            fresh = await self._wh.product(p.name, force=True)      # 🔄 keshsiz: aynan hozirgi qoldiq
            p = fresh or p
            d = round(target - p.stock, 4)
            if abs(d) < 1e-9:
                return {"error": "stock already equals target", "stock": _r(p.stock), "unit": p.unit}
        else:
            d = _num(delta)
        if not d:
            return {"error": "delta must be non-zero (+N or -N)"}
        if p.stock + d < -1e-9:
            return {"error": "insufficient_stock", "stock": _r(p.stock), "unit": p.unit, "message": _neg(ctx.lang, p.name, p.stock, p.unit, abs(d))}
        card = t["ai_d_adjust"].format(name=pn(ctx.lang, p.name), stock=_n(p.stock), after=_n(p.stock + d),
                                       unit=pu(ctx.lang, p.unit), delta=("+" if d > 0 else "−") + _n(abs(d)))
        payload = {"name": p.name, "unit": p.unit, "delta": d}
        if target is not None:
            payload["target"] = target                  # tasdiqlashda farq yangi qoldiqdan qayta hisoblanadi
        return self._draft(ctx, "adjust", payload, card)

    async def _w_price(self, ctx: Ctx, product: str = "", price_per_unit: Any = None, date: str = "") -> Any:
        t = get_texts(ctx.lang)
        price = _num(price_per_unit)
        if not price or price <= 0:
            return {"error": "price must be > 0"}
        rows = await self._wh.unpriced()
        if not rows:
            return {"error": "no unpriced inflows"}
        names = sorted({r.name for r in rows})
        exact = PQ.exact(product, names)
        if exact:
            name = exact
        else:
            q = normalize(PQ.clean(product)).replace(" ", "")
            hits = [n for n in names if q and q in normalize(n).replace(" ", "")] or search_products(PQ.clean(product), names, 3)
            if len(hits) != 1:
                return {"error": "ambiguous" if hits else "not_found_in_unpriced", "unpriced_products": hits or names[:15]}
            name = hits[0]
        mine = [r for r in rows if r.name == name]
        if date:
            want = self._parse_day(date, self.today())
            mine = [r for r in mine if r.day == want] or mine
        if len(mine) > 1:
            return {"error": "several unpriced inflows, ask which date",
                    "entries": [{"date": r.day.isoformat() if r.day else "", "qty": _r(r.qty)} for r in mine]}
        r = mine[0]
        card = t["ai_d_price"].format(name=pn(ctx.lang, r.name), qty=_n(r.qty), unit=pu(ctx.lang, r.unit),
                                      date=r.day.strftime("%d.%m.%Y") if r.day else "—", price=_n(price),
                                      total=_n(price * r.qty))
        return self._draft(ctx, "price", {"row": r.row, "name": r.name, "qty": r.qty,
                                          "iso": r.day.isoformat() if r.day else "", "price": price}, card)

    async def _w_shop(self, ctx: Ctx, amount: Any = None, date: str = "", reason: str = "", mode: str = "",
                      description: str = "") -> Any:
        t = get_texts(ctx.lang)
        value = _money(amount)
        if value is None or value <= 0:
            return {"error": "amount not understood"}
        today = self.today()
        day = self._parse_day(date, today)
        future = None
        if day > today:                                      # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, today
        found = await self._shop.get_day(day)
        old = found[1] if found and found[0] and found[1] is not None else None
        added = 0
        set_mode = str(mode or "").strip().lower().startswith(("set", "tuz", "almash", "исправ", "замен", "="))
        if not set_mode:                                         # ➕ yangi xarid — kun summasiga QO'SHILADI
            added, value = value, int(old or 0) + int(value)
        sent = bool(self._pending is not None and await self._pending.is_sent("shop", day.isoformat()) is True)
        reason = _clean(reason, 200)
        if sent and not reason and set_mode:
            return {"error": "reason required: this day was already reported to the Boss (ask the reason)"}
        card = t["ai_d_shop"].format(date=day.strftime("%d.%m.%Y"), old=_n(old) if old else "—", amount=_n(value))
        desc = _clean(description, 150)
        if added:
            card += t["ai_d_shop_added"].format(add=_n(added))
        if desc:
            card += f"\n📝 {_esc(desc)}"
        if sent and set_mode:
            card += t["ai_d_shop_audit"].format(reason=_esc(reason))
        return self._draft(ctx, "shop", {"iso": day.isoformat(), "amount": value, "old": old or 0,
                                         "audit": sent and set_mode, "reason": reason, "add": added,
                                         "description": desc}, card, future=future)

    async def _w_other(self, ctx: Ctx, amount: Any = None, category: str = "", description: str = "",
                       date: str = "") -> Any:
        from app.services.other_expenses import DEFAULT_CATEGORIES as OTHER
        from app.services.other_expenses import category_label as other_label
        t = get_texts(ctx.lang)
        value = _money(amount)
        if value is None or value <= 0:
            return {"error": "amount not understood"}
        desc = _clean(description, 200)
        if not desc:
            return {"error": "description required"}
        k = normalize(category or "")
        cat = next((c for c, uz, ru in OTHER if k and (k in normalize(c) or k in normalize(uz) or k in normalize(ru))),
                   None) or _guess_other_category(f"{category} {desc}")
        from app.services.food_report import is_food_category
        if is_food_category(cat) and self._shop is not None:  # 🥗 yagona oziq-ovqat hisobi (Магазин + qarz)
            return await self._w_shop(ctx, amount, date, mode="add", description=desc)
        if len(desc.split()) < 3:                      # «benzin» -> «Yoqilg'i: benzin xarajati»
            desc = f"{_plain(other_label(cat, ctx.lang)).split(' ', 1)[-1]}: {desc}"
        today = self.today()
        day = self._parse_day(date, today)
        future = None
        if day > today:                                      # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, today
        card = t["ai_d_other"].format(date=day.strftime("%d.%m.%Y"), cat=_esc(other_label(cat, ctx.lang)),
                                      desc=_esc(desc), amount=_n(value))
        return self._draft(ctx, "other", {"iso": day.isoformat(), "category": cat, "description": desc,
                                          "amount": value}, card, future=future)

    async def _w_directory(self, ctx: Ctx, kind: str = "", action: str = "", value: str = "") -> Any:
        from app.services.warehouse import MASTER, UNIT_KIND
        t = get_texts(ctx.lang)
        k = (kind or "").strip().lower()
        dk = MASTER if k.startswith(("mas", "ust", "мас")) else UNIT_KIND if k.startswith(("un", "bir", "ед")) else None
        act = (action or "").strip().lower()
        add = act.startswith(("add", "qo", "доб"))
        if dk is None or not (add or act.startswith(("del", "o'ch", "уда", "och"))):
            return {"error": "kind must be master|unit and action add|delete"}
        val = _clean(value, 60 if dk == MASTER else 15)
        if not val:
            return {"error": "value required"}
        existing = await self._wh.directory(dk)
        hit = next((x for x in existing if x.casefold() == val.casefold()), None)
        if add and not hit:
            from app.services.resolve import canonical_unit, is_known_unit, resolve
            if dk == UNIT_KIND:
                same = canonical_unit(val, existing)
                if same and same in existing:
                    return {"error": "already_exists (synonym)", "value": same}
                if not is_known_unit(val) and same is None:
                    pass
            else:
                same, similar = resolve(val, existing)
                if same:
                    return {"error": "already_exists (same master)", "value": same}
                if similar:
                    return {"error": "similar masters exist — ask the user", "similar": similar}
        if add and hit:
            return {"error": "already_exists", "value": hit}
        if not add and not hit:
            return {"error": "not_found", "existing": existing[:30]}
        label = t["ai_dir_master" if dk == MASTER else "ai_dir_unit"]
        card = t["ai_d_dir_add" if add else "ai_d_dir_del"].format(kind=label, value=_esc(hit or val))
        return self._draft(ctx, "dir_add" if add else "dir_del", {"dk": dk, "value": hit or val}, card)

    # ================= v15: dashboard, fayllar, yo'qlama, do'kon qarzlari, kategoriya =================
    async def _t_dashboard(self, ctx: Ctx) -> Any:
        from app.keyboards.webapp import webapp_enabled
        if not webapp_enabled():
            return {"error": "dashboard_not_configured", "message": get_texts(ctx.lang)["ai_dash_off"]}
        ctx.dashboard = True
        return {"status": "dashboard_button_sent", "note": "Say in one short sentence that the button is below."}

    # ---- to'liq ro'yxatlar (sahifalash va eksport uchun) ----
    def _list_for(self, tool: str, result: Dict[str, Any], lang: str):
        """Vosita natijasi -> ai_lists.ListResult (10 tadan ortiq bo'lsa foydalanuvchiga sahifalab ko'rsatiladi)."""
        from app.services import ai_lists
        t = get_texts(lang)
        cur = t["es_cur"]
        title = t.get(f"ai_list_{tool}", tool)
        if tool in ("low_stock_products", "products_in_category", "search_products", "all_stock"):
            items = result.get("items") or result.get("matches") or []
            return ai_lists.from_rows(
                title, [t["col_name"], t["col_stock"], t["col_norm"], t["ai_col_unit"]],
                [[i.get("display_name") or i["name"], i["stock"], i["min_norm"], i.get("display_unit") or i["unit"]]
                 for i in items],
                lambda r: f"{'⚠️ ' if float(r[1] or 0) <= float(r[2] or 0) and float(r[2] or 0) > 0 else ''}"
                          f"<b>{_esc(str(r[0]))}</b> — {_n(r[1])} {_esc(str(r[3]))} "
                          f"(min {_n(r[2])})", "qoldiqlar")
        if tool == "unpriced_inflows":
            return ai_lists.from_rows(
                title, [t["ai_col_date"], t["col_name"], t["ai_col_qty"], t["ai_col_supplier"]],
                [[i["date"], i.get("display_name") or i["name"], f"{_n(i['qty'])} {i['unit']}", i["supplier"]]
                 for i in result.get("items", [])],
                lambda r: f"{_esc(str(r[0]))} · <b>{_esc(str(r[1]))}</b> — {_esc(str(r[2]))} · "
                          f"🏪 {_esc(str(r[3]))}", "narxsiz")
        if tool == "get_supplier_debts":
            return ai_lists.from_rows(
                title, [t["ai_col_store"], t["ai_col_bought"], t["ai_col_paid"], t["ai_col_debt"], t["ai_col_date"]],
                [[s["store"], s["purchased"], s["paid"], s["debt"], s["last"]] for s in result.get("stores", [])],
                lambda r: f"🏪 <b>{_esc(str(r[0]))}</b> — {t['ai_col_debt']}: <b>{format_uzs(r[3])}</b> "
                          f"({t['ai_col_bought']} {_n(r[1])}, {t['ai_col_paid']} {_n(r[2])})", "qarzlar")
        if tool == "search_supplier_debt_entries":
            return ai_lists.from_rows(
                title, ["#", t["ai_col_date"], t["ai_col_store"], t["ai_col_type"], t["ai_col_sum"], t["ai_col_desc"]],
                [[e["entry_id"], e["date"], e["store"], e["type_label"], e["amount"], e["description"]]
                 for e in result.get("entries", [])],
                lambda r: f"#{r[0]} · {_esc(_ru(str(r[1])))} · 🏪 <b>{_esc(str(r[2]))}</b> — "
                          f"{_esc(str(r[3]))} <b>{format_uzs(r[4])}</b> · {_esc(str(r[5]) or '—')}",
                "qarz_yozuvlari")
        if tool == "other_expenses":
            return ai_lists.from_rows(
                title, [t["ai_col_date"], t["ai_col_cat"], t["ai_col_desc"], t["ai_col_sum"]],
                [[r["date"], r["category"], r["description"], r["sum"]] for r in result.get("rows", [])],
                lambda r: f"{_esc(str(r[0]))} · {_esc(str(r[2]))} — <b>{format_uzs(r[3])}</b>",
                "boshqa_xarajatlar")
        if tool == "shop_expenses":
            per = result.get("per_day_sum") or {}
            return ai_lists.from_rows(title, [t["ai_col_date"], t["ai_col_sum"]], [[d, v] for d, v in per.items()],
                                      lambda r: f"{_esc(str(r[0]))} — <b>{format_uzs(r[1])}</b>", "dokon")
        if tool == "attendance_summary":
            # 📅 aniq sarlavhalar (emoji emas — PDF shriftida yo'q edi va ustunlar nomsiz «0 | 1 | 0» chiqardi)
            from app.services.reports.attendance_pdf import WorkerRow, build_attendance_pdf
            workers = [WorkerRow(w["name"], int(w["came"]), int(w["absent"]), int(w.get("excused") or 0))
                       for w in result.get("workers", [])]
            today = result.get("today_status") or None
            p = result.get("period") or ["", ""]
            period = " — ".join(_ru(x) for x in dict.fromkeys(p) if x)
            lst = ai_lists.from_rows(
                title, [t["att_col_name"], t["att_col_came"], t["att_col_absent"], t["att_col_pct"]],
                [[w.name, w.came, w.missed, f"{w.pct:g}%" if w.pct is not None else "—"] for w in workers],
                lambda r: f"<b>{_esc(str(r[0]))}</b> — ✅ {r[1]} · ❌ {r[2]} · {r[3]}", "davomat")
            lst.period = period
            lst.pdf = lambda tz, tt: build_attendance_pdf(tt or t, workers, period, today, tz)
            return lst
        if tool == "payroll_summary":
            return ai_lists.from_rows(
                title, [t["ai_col_worker"], t["ai_col_salary"], t["ai_col_deduct"], t["ai_col_payable"]],
                [[w["name"], w["salary"], w["deduction"], w["payable"]] for w in result.get("workers", [])],
                lambda r: f"<b>{_esc(str(r[0]))}</b> — {format_uzs(r[3])} "
                          f"({t['ai_col_salary']} {_n(r[1])}, −{_n(r[2])})", "maosh")
        if tool == "new_products_log":
            return ai_lists.from_rows(
                title, [t["ai_col_date"], t["col_name"], t["ai_col_cat"], t["ai_col_unit"]],
                [[i["date"], localize_product_name(i["name"], lang), i["category"], i["unit"]]
                 for i in result.get("items", [])],
                lambda r: f"{_esc(str(r[0]))} · <b>{_esc(str(r[1]))}</b> · {_esc(str(r[2]))}",
                "yangi_mahsulotlar")
        if tool == "find_entries":
            outs = result.get("kind") == "outflow" or any("recipient" in e for e in result.get("entries", []))
            party_col = t["ai_col_recipient"] if outs else t["ai_col_supplier"]
            return ai_lists.from_rows(
                title, ["row", t["ai_col_date"], t["col_name"], t["ai_col_qty"], party_col, t["ai_col_sum"]],
                [[e.get("row"), e.get("date"), e.get("display_name") or e.get("name") or e.get("description"),
                  e.get("qty", e.get("amount")), e.get("recipient") or e.get("party", e.get("category", "")),
                  e.get("total_sum") or (e.get("qty", 0) * (e.get("price") or 0) if "price" in e else "")]
                 for e in result.get("entries", [])],
                lambda r: f"#{r[0]} · {_esc(str(r[1]))} · <b>{_esc(str(r[2]))}</b> — {_n(r[3])}"
                          + (f" · 👷 {_esc(str(r[4]))}" if outs else f" · {_esc(str(r[4]))}")
                          + (f" · 💰 {_n(r[5])}" if r[5] else ""), "yozuvlar")
        return None

    _LIST_KEYS = ("items", "matches", "stores", "rows", "workers", "entries")
    _ANALYTIC = {"stock_value", "low_stock_products", "products_in_category", "warehouse_movements", "shop_expenses",
                 "other_expenses", "attendance_summary", "payroll_summary", "get_supplier_debts", "unpriced_inflows",
                 "new_products_log"}

    def _paginate(self, tool: str, result: Any, ctx: Ctx, args: Optional[Dict[str, Any]] = None) -> Any:
        """10 tadan ortiq qator: to'liq ro'yxat foydalanuvchiga sahifalab, modelga — faqat birinchi 10 ta.
        Ro'yxatga «retsept» (vosita + argumentlar) biriktiriladi: bot qayta ishga tushsa ham qayta tuziladi."""
        recipe = {"tool": tool, "args": dict(args or {})}
        if not isinstance(result, dict):
            return result
        if tool in self._ANALYTIC:
            ctx.analytic = True
        key = next((k for k in self._LIST_KEYS if isinstance(result.get(k), list)), None)
        if key is None:
            return result
        if tool == "shop_expenses":
            key = None
        items = result.get(key) if key else None
        long_shop = tool == "shop_expenses" and len(result.get("per_day_sum") or {}) > 10
        if not long_shop and (items is None or len(items) <= 10):
            if items is not None and len(items) > 5:
                lst = self._list_for(tool, result, ctx.lang)       # 📄 Batafsil / PDF / CSV uchun
                if lst is not None:
                    lst.recipe = recipe
                    ctx.list = lst
            return result
        lst = self._list_for(tool, result, ctx.lang)
        if lst is None:
            return result
        lst.recipe = recipe
        ctx.list, ctx.list_paged = lst, True
        trimmed = dict(result)
        if key:
            trimmed[key] = items[:10]
            trimmed["total_items"] = len(items)
        else:
            trimmed["per_day_sum"] = dict(list((result.get("per_day_sum") or {}).items())[:10])
        trimmed["note"] = ("FULL LIST is shown to the user below as a paginated message with PDF/CSV buttons. "
                           "Do NOT enumerate the items; give only a 1-3 line summary (count, totals, top 3).")
        return trimmed

    async def _all_stock(self, ctx: Ctx) -> Dict[str, Any]:
        catalog = await self._wh.catalog(force=True)
        return {"items": [self._product_row(p, ctx.lang) for p in sorted(catalog, key=lambda p: p.name.casefold())]}

    async def _t_export(self, ctx: Ctx, report: str = "", file_format: str = "pdf", start_date: str = "",
                        end_date: str = "") -> Any:
        from app.services import ai_lists
        t = get_texts(ctx.lang)
        rep = (report or "").strip().lower()
        fmt = "csv" if "csv" in (file_format or "").lower() else "pdf"
        args = {"start_date": start_date, "end_date": end_date}
        src = {
            "deficit": ("low_stock_products", lambda: self._t_low(ctx)),
            "all_stock": ("all_stock", lambda: self._all_stock(ctx)),
            "unpriced": ("unpriced_inflows", lambda: self._t_unpriced(ctx)),
            "debts": ("get_supplier_debts", lambda: self._t_debts(ctx)),
            "other_expenses": ("other_expenses", lambda: self._t_other(ctx, **args)),
            "shop_expenses": ("shop_expenses", lambda: self._t_shop(ctx, **args)),
            "attendance": ("attendance_summary", lambda: self._t_att(ctx, **args)),
            "payroll": ("payroll_summary", lambda: self._t_payroll(ctx)),
            "new_products": ("new_products_log", lambda: self._t_new(ctx, **args)),
        }
        perm = {"other_expenses": Permission.VIEW_ANALYTICS, "shop_expenses": Permission.VIEW_ANALYTICS,
                "attendance": Permission.VIEW_ANALYTICS, "payroll": Permission.VIEW_ATTENDANCE,
                "debts": Permission.VIEW_DEBTS}
        if rep in ("deficit", "all_stock") and self._wh is not None:
            # 📄 menyudagi tugmalar bilan AYNAN bir xil generator (DejaVu PDF / utf-8-sig CSV), nomlar to'liq
            return await self._native_stock_file(ctx, rep, fmt)
        if rep in ("last", "last_list", "current"):
            lst = ai_lists.get(ctx.user_id)
            if lst is None:
                return {"error": "no list to export yet"}
        elif rep in src:
            if rep in perm and not has_permission(ctx.role, perm[rep]):
                return {"error": "not allowed for this role"}
            tool, fn = src[rep]
            lst = self._list_for(tool, await fn(), ctx.lang)
            if lst is None:
                return {"error": "nothing to export"}
        else:
            return {"error": "report must be one of: " + ", ".join(list(src) + ["last_list"])}
        stamp = self.today().strftime("%Y-%m-%d")
        data = await (asyncio.to_thread(ai_lists.to_csv, lst) if fmt == "csv"
                      else asyncio.to_thread(ai_lists.to_pdf, lst, self._tz, get_texts(ctx.lang)))
        ctx.files.append((data, f"{lst.filename}_{stamp}.{fmt}"))
        return {"status": "file_attached", "format": fmt, "rows": len(lst.rows),
                "note": t["ai_file_note"]}

    async def _native_stock_file(self, ctx: Ctx, rep: str, fmt: str) -> Any:
        """Tanqis / barcha mahsulotlar: app/handlers/download.py dagi generatorlar (build_rows + build_pdf,
        build_deficit_csv / build_all_products_csv). Nom foydalanuvchi yozuvida (uz / cyrl / ru)."""
        import asyncio
        from app.models import DeficitItem
        from app.services.reports.csv_report import build_all_products_csv, build_deficit_csv
        from app.services.reports.deficit_report import build_pdf, build_rows
        t = get_texts(ctx.lang)
        catalog = await self._wh.catalog(force=True)
        items = [DeficitItem(name=p.name, stock=max(float(p.stock or 0), 0.0), norm=max(float(p.min_stock or 0), 0.0),
                             is_deficit=bool(p.is_low)) for p in catalog]
        if rep == "deficit":
            items = [i for i in items if i.is_deficit]
        if not items:
            return {"error": "nothing to export"}
        stamp = self.today().strftime("%Y-%m-%d")
        if fmt == "csv":
            data = (build_deficit_csv if rep == "deficit" else build_all_products_csv)(items, t, ctx.lang)
            name = t["csv_filename"] if rep == "deficit" else t["all_csv_filename"]
        else:
            rows = build_rows(items, catalog, ctx.lang)
            title = t["rep_title_def"] if rep == "deficit" else t["rep_title_all"]
            data = await asyncio.to_thread(build_pdf, rows, t, title, self._tz)
            name = f"{t['rep_file_def'] if rep == 'deficit' else t['rep_file_all']}_{stamp}.pdf"
        ctx.files.append((data, name))
        return {"status": "file_attached", "format": fmt, "rows": len(items), "note": t["ai_file_note"]}

    # ---- 📝 yo'qlama ----
    @staticmethod
    def _split_names(text: str) -> List[str]:
        return [x.strip() for x in re.split(r"[,;\n]| va | и ", str(text or "")) if x.strip()]

    async def _w_worker(self, ctx: Ctx, action: str = "", name: str = "", salary: Any = None, force: str = "") -> Any:
        """👷 Ishchilar: qo'shish / o'chirish qoralamasi — faqat joriy oy bloki (Asia/Tashkent)."""
        from app.locales.texts import month_name
        from app.services.workers import clean_worker_name, similar_workers
        if self._att is None:
            return {"error": "attendance not configured"}
        t = get_texts(ctx.lang)
        today = self.today()
        act = str(action or "").strip().lower()
        add = act.startswith(("add", "qo", "доб", "new", "yang"))
        remove = act.startswith(("rem", "del", "o'ch", "och", "уда", "bo'sh", "bosh", "увол"))
        if not (add or remove):
            return {"error": "action must be add or remove"}
        roster = await self._att.roster(today)
        names = list(roster.names)
        month = month_name(ctx.lang, roster.month)
        if remove:
            i, err = self._one_worker(ctx, "draft_worker", {"action": "remove"}, "name", name, roster)
            if i is None:
                return err
            card = t["wk_remove_confirm"].format(worker_name=_esc(roster.label(t, i)))
            return self._draft(ctx, "worker_remove", {"name": names[i], "row": roster.rows[i], "year": roster.year,
                                                      "month": roster.month}, card)
        nm = clean_worker_name(name)
        if len(nm) < 2:
            return {"error": "worker name required"}
        similar = similar_workers(nm, names)
        if similar and not _yes(force):
            return {"error": "similar worker already in the sheet", "existing": similar[0],
                    "question": _plain(t["wk_similar"].format(existing_name=similar[0])),
                    "note": "Ask the user this exact question. Only if it is a NEW person, call again with force=yes."}
        value = _money(salary) if str(salary or "").strip() else roster.default_salary
        if not value or value <= 0:
            return {"error": "salary required (Oylik maosh)"}
        card = t["wk_confirm"].format(name=_esc(nm), salary=format_uzs(int(value)), month=month, year=roster.year)
        return self._draft(ctx, "worker_add", {"name": nm, "salary": int(value), "year": roster.year,
                                               "month": roster.month}, card)

    def _one_worker(self, ctx: Ctx, tool: str, args: Dict[str, Any], param: str, name: str, roster):
        """(indeks, None) — aynan bitta ishchi; aks holda (None, javob). 2+ o'xshash ism bo'lsa — tugmalar:
        «Санжар · 2,000,000 uzs (35-qator)»; bot hech qachon o'zi bittasini tanlab qo'ymaydi."""
        from app.services.workers import find_workers
        t = get_texts(ctx.lang)
        name = _clean(name, 120)
        labels = [roster.label(t, i) for i in range(len(roster.rows))]
        if name in labels:                                   # 👆 tugma bosildi — aniq qator
            return labels.index(name), None
        hits = find_workers(name, roster.names)
        if len(hits) == 1:
            return hits[0], None
        if not hits:
            return None, {"error": "worker not found in this month's sheet", "asked": name, "workers": labels,
                          "message": _plain(t["wk_err_not_found"].format(name=name))}
        res = self._pick(ctx, tool, args, param, [labels[i] for i in hits])
        if ctx.picks:
            ctx.picks[-1]["text"] = t["wk_pick_worker"].format(name=_esc(name))
        return None, res

    async def _day_worker(self, ctx: Ctx, day: date):
        """(roster, xato): shu oy blokidagi ishchilar; kelajak / yakshanba / dam kuni — tayyor xabar bilan rad."""
        from app.services.attendance_grid import is_markable_day
        from app.services.worker_ops import dmy
        from app.utils.dates import validate_not_future_date
        t = get_texts(ctx.lang)
        ok, warning = validate_not_future_date(day, self.today(), t=t)
        problem = (warning if not ok else t["wk_day_sunday"].format(date=dmy(day)) if not is_markable_day(day)
                   else t["wk_day_holiday"].format(date=dmy(day)) if await self._att.is_holiday(day) else "")
        if problem:
            return None, {"error": "blocked_future_date" if not ok else "day_off", "message": _plain(problem),
                          "note": "Nothing was saved. Tell the user exactly this message."}
        roster = await self._att.month_roster(day)
        if roster is None:
            return None, {"error": "no month block", "message": _plain(t["wk_day_noblock"].format(date=dmy(day)))}
        return roster, None

    async def _w_worker_mark(self, ctx: Ctx, worker: str = "", date: str = "", status: str = "") -> Any:
        """✏️ BITTA ishchining BITTA kundagi belgisi (+ / -)."""
        from app.services import worker_ops
        from app.services.attendance_grid import MINUS, PLUS
        from app.utils.date_text import parse_day
        if self._att is None:
            return {"error": "attendance not configured"}
        t = get_texts(ctx.lang)
        day = parse_day(date, self.today()) if str(date or "").strip() else self.today()
        if day is None:
            return {"error": "date not understood", "message": _plain(t["wk_day_bad"])}
        st = str(status or "").strip().lower()
        if st in ("+", "came", "present", "keldi", "kelgan", "plyus", "plus", "yes", "келди", "келган", "пришел",
                  "пришёл", "был"):
            mark = PLUS
        elif st in ("-", "–", "—", "absent", "kelmadi", "kelmagan", "minus", "no", "yo'q", "келмади", "келмаган",
                    "не пришел", "не пришёл", "не был"):
            mark = MINUS
        else:
            return {"error": "status must be + (keldi) or - (kelmadi)"}
        roster, err = await self._day_worker(ctx, day)
        if roster is None:
            return err
        i, err = self._one_worker(ctx, "draft_worker_mark", {"date": day.isoformat(), "status": mark}, "worker",
                                  worker, roster)
        if i is None:
            return err
        row, name = roster.rows[i], roster.names[i]
        return self._draft(ctx, "worker_mark", {"iso": day.isoformat(), "row": row, "name": name, "mark": mark},
                           worker_ops.mark_card(t, name, row, day, mark))

    async def _w_holidays(self, ctx: Ctx, start_date: str = "", end_date: str = "", action: str = "",
                          resume_date: str = "") -> Any:
        """📅 Rasmiy dam kunlari (o'tgan yoki kelasi sanalar): e'lon qilish / bekor qilish."""
        from app.services import worker_ops
        from app.utils.date_text import parse_holiday_range, parse_range
        if self._att is None:
            return {"error": "attendance not configured"}
        t, today = get_texts(ctx.lang), self.today()
        text = f"{start_date} {end_date}" if str(end_date or "").strip() else str(start_date or "")
        r = parse_holiday_range(text, today)
        back = parse_range(str(resume_date or ""), today) if str(resume_date or "").strip() else None
        if back is not None:                                # «Y-gacha» / «Y-dan ish»: Y — ish kuni
            first = parse_range(str(start_date or ""), today)
            start, end = (first[0] if first else today), back[0] - timedelta(days=1)
            r = (start, end) if start <= end else None
        said = holiday_command(ctx.text, today) if ctx.text else None
        if said is not None:                                # yozilgan gapdagi aniq ma'no — model taxminidan ustun
            r = (date.fromisoformat(said["start_date"]), date.fromisoformat(said["end_date"]))
        problem = worker_ops.holiday_problem(t, r)
        if problem:
            return {"error": "bad dates", "message": _plain(problem)}
        remove = str(action or "").strip().lower().startswith(("rem", "del", "can", "bekor", "o'ch", "отмен", "удал"))
        payload = {"start": r[0].isoformat(), "end": r[1].isoformat()}
        if remove:
            if not set(worker_ops.day_list(*r)) & set(await self._att.holidays()):
                return {"error": "these days are not declared holidays",
                        "holidays": [d.isoformat() for d in await self._att.holidays()][-40:]}
            payload["remove"] = True
        return self._draft(ctx, "holidays", payload,
                           worker_ops.holiday_card(t, r[0], r[1], remove, await self._att.holidays()))

    async def _t_holidays(self, ctx: Ctx) -> Any:
        """📅 E'lon qilingan dam kunlari (ko'rish)."""
        from app.services import worker_ops
        if self._att is None:
            return {"error": "attendance not configured"}
        t, off = get_texts(ctx.lang), await self._att.holidays()
        ctx.notice = t["wk_hol_view"].format(list=worker_ops.holiday_lines(t, off, self.today() - timedelta(days=30)))
        return {"status": "shown", "note": "The list is shown to the user. Do not add any text."}

    async def _w_worker_salary(self, ctx: Ctx, worker: str = "", new_salary: Any = None) -> Any:
        """💰 Oylik maosh — faqat JORIY oy blokidagi bitta qator."""
        from app.services import worker_ops
        if self._att is None:
            return {"error": "attendance not configured"}
        t = get_texts(ctx.lang)
        value = _money(new_salary)
        if not value or not 0 < value < 10**12:
            return {"error": "new_salary required"}
        roster = await self._att.roster(self.today())
        i, err = self._one_worker(ctx, "draft_worker_salary", {"new_salary": int(value)}, "worker", worker, roster)
        if i is None:
            return err
        if roster.salaries[i] == int(value):
            return {"error": "nothing changes", "message": _plain(t["wk_sal_same"].format(
                name=roster.names[i], salary=format_uzs(int(value))))}
        payload = worker_ops.salary_payload(roster, i, int(value))
        return self._draft(ctx, "worker_salary", payload, worker_ops.salary_card(t, payload))

    async def _w_attendance(self, ctx: Ctx, date: str = "", everyone_present: str = "", present: str = "",
                            absent: str = "", excused: str = "", send_to_boss: str = "") -> Any:
        from app.services.attendance_grid import EXCUSED, MINUS, PLUS, is_markable_day, is_saturday
        from app.services.workers import find_workers
        t = get_texts(ctx.lang)
        today = self.today()
        day = self._parse_day(date, today)
        future = None
        if day > today:                                      # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, today
        if not is_markable_day(day):
            return {"error": "Sunday is a day off — attendance is not marked"}
        if await self._att.is_holiday(day):
            return {"error": "day_off", "message": _plain(t["wk_day_holiday"].format(date=day.strftime("%d.%m.%Y")))}
        data = await self._att.load_day(day) if day == today else await self._att.peek_day(day)
        if data is None:
            return {"error": "attendance block for this month not found"}
        names, marks = list(data[0]), list(data[1])
        if not names:
            return {"error": "no workers in the attendance sheet"}
        sat = is_saturday(day)
        new = list(marks)
        if str(everyone_present).strip().lower() in ("yes", "true", "1", "ha", "да", "hamma", "all"):
            new = [PLUS] * len(names)
        unknown: List[str] = []
        unclear: Dict[str, List[str]] = {}
        labels = [t["wk_row_note"].format(name=n, row=i + 1) for i, n in enumerate(names)]
        marks_now = await self._att.day_marks(day)
        if marks_now and [m.name for m in marks_now] == names:
            labels = [t["wk_row_note"].format(name=m.name, row=m.row) for m in marks_now]
        for raw, mark in ((present, PLUS), (absent, None if sat else MINUS), (excused, None if sat else EXCUSED)):
            for nm in self._split_names(raw):
                hits = [labels.index(nm)] if nm in labels else find_workers(nm, names)
                if len(hits) > 1:                            # «Санжар» va «Sanjar»: jim tanlanmaydi
                    unclear[nm] = [labels[i] for i in hits]
                elif not hits:
                    unknown.append(nm)
                else:
                    new[hits[0]] = mark
        if unclear:
            return {"error": "ambiguous worker names", "ambiguous": unclear,
                    "note": "Ask the user which one, then call again with the exact label from the list. To change "
                            "just one worker use draft_worker_mark — it shows the choice as buttons."}
        if unknown:
            return {"error": "unknown worker names", "unknown": unknown, "workers": names}
        if new == marks and not str(send_to_boss).strip().lower() in ("yes", "true", "1", "ha", "да"):
            return {"error": "nothing changes", "current": [{"name": n, "mark": m} for n, m in zip(names, marks)]}
        icon = {PLUS: "🟢", MINUS: "🔴", EXCUSED: "🟡", None: "⚪"}
        lines = [f"{icon.get(m, '⚪')} {_esc(n)}" for n, m in zip(names, new)]
        send = str(send_to_boss).strip().lower() in ("yes", "true", "1", "ha", "да")
        sent = bool(self._att_store is not None and await self._att_store.is_sent(day))
        card = t["ai_d_attendance"].format(date=day.strftime("%d.%m.%Y"), lines="\n".join(lines),
                                           came=new.count(PLUS), absent=new.count(MINUS), excused=new.count(EXCUSED),
                                           empty=new.count(None))
        if sent:
            card += "\n" + t["ai_att_already_sent"]
        elif send:
            card += "\n" + t["ai_att_will_send"]
        return self._draft(ctx, "attendance", {"iso": day.isoformat(), "names": names, "marks": new,
                                               "send": send and not sent}, card, future=future)

    # ---- 💳 do'kon qarzlari ----
    async def _t_pay_report(self, ctx: Ctx, method: str = "", actor: str = "", start_date: str = "",
                            end_date: str = "", product: str = "", store: str = "") -> Any:
        """📊 Filtr tayyorlanadi; kartani (tugmalar bilan) handler chizadi — raqamlar model orqali o'tmaydi."""
        from app.services import pay_report as PR
        today = self.today()
        start = self._parse_day(start_date, None)
        end = self._parse_day(end_date, None)
        if start is None and end is None:
            start, end = PR.period_bounds("y", today)
        start, end = PR.period_bounds("r", today, start or end, end or today)
        name = _clean(actor, 40)
        if name:
            name = PR.find_actor(name, await PR.actor_names(self._debts)) or name
        m = _clean(method, 12).lower()
        ctx.report = {"p": PR.period_code(start, end, today), "s": start.isoformat(), "e": end.isoformat(),
                      "m": m if m in PR.METHODS or m == "chiqim" else "all", "a": PR.actor_key(name),
                      "q": _clean(product, 80), "st": _clean(store, 60), "u": "1",
                      "x": "1" if _clean(product, 80) else ""}
        return {"status": "report_shown", "note": "The report card is shown to the user. Do not add any text."}

    async def _t_debts(self, ctx: Ctx, store: str = "", period: str = "", offset: Any = 0, season: Any = None) -> Any:
        """💳 Umumiy (store yo'q) yoki bitta do'kon hisoboti — bot tugmalari bilan BIR XIL (store_debt_report).
        period berilsa — 📈 davrli xarajat hisoboti (bot «📈 Davr bo'yicha» va Dashboard bilan bir xil manba)."""
        if self._debts is None:
            return {"error": "not configured"}
        if _clean(period, 20):
            return await self._t_store_period(ctx, store, period, offset, season)
        from app.services import store_debt_report as SR
        overall = await SR.overall_summary(self._debts)
        totals = {"total_purchased": _r(overall["total_purchased"]), "total_paid": _r(overall["total_paid"]),
                  "total_debt_sum": _r(overall["total_debt"]), "stores_with_debt": overall["stores_with_debt"]}
        if _clean(store, 60):
            matcher = getattr(self._debts, "match_store", None)
            m = await matcher(_clean(store, 60)) if matcher else None
            if m is not None and m.needs_confirm:
                return {"error": "store not found exactly", "did_you_mean": m.canonical,
                        "question": _plain(get_texts(ctx.lang)["store_near_q"].format(raw=_clean(store, 60),
                                                                                      canonical=m.canonical)),
                        "note": "Ask the user this exact question; do not guess."}
            name = await SR.resolve(self._debts, _clean(store, 60))
            if not name:
                return {"error": "store not found", "stores": (await self._debts.ordered_stores())[:20], **totals}
            rep = await SR.store_summary(self._debts, name, history_limit=60)
            return {"report": "store", "store": rep["store"], "purchased": _r(rep["purchased"]),
                    "paid": _r(rep["paid"]), "remaining_debt": _r(rep["debt"]),
                    "last_operation": rep["last_operation"] or None, "last_closed": rep["last_closed"] or None,
                    "status": rep["status"], "operations": rep["operations"],
                    "history": [{"date": h["date"], "type": h["type"], "description": h["description"],
                                 "amount": _r(h["amount"]), "balance_after": _r(h["balance"])}
                                for h in rep["history"]],
                    "overall": totals,
                    "note": "history is chronological (oldest first); dates DD.MM.YYYY"}
        return {"report": "overall", **totals,
                "stores": [{"store": x["store"], "purchased": _r(x["purchased"]), "paid": _r(x["paid"]),
                            "remaining_debt": _r(x["debt"]), "debt": _r(x["debt"]), "last": x["last_operation"],
                            "last_operation": x["last_operation"] or None,
                            "last_closed": x["last_closed"] or None, "status": x["status"]}
                           for x in overall["stores"]],
                "note": "remaining_debt = max(0, purchased - paid); dates DD.MM.YYYY"}

    async def _t_store_period(self, ctx: Ctx, store: Any, period: Any, offset: Any = 0, season: Any = None) -> Any:
        """📈 Do'kon (yoki barcha faol do'konlar) — Kunlik / Haftalik / Oylik / Mavsumiy / Yillik + offset."""
        from app.services import store_period_report as SPR
        from app.services.inspect_reports import period_label
        from app.utils.periods import SEASONS
        season_of = SPR.season_of
        tf = SPR.norm_tf(period, default="m")
        try:
            off = max(-60, min(0, int(float(offset or 0))))
        except (TypeError, ValueError):
            off = 0
        today = self.today()
        try:
            se = int(season) if season not in (None, "") else season_of(today)
        except (TypeError, ValueError):
            se = season_of(today)
        se = se if se in SEASONS else season_of(today)
        raw = _clean(store, 60)
        name = None
        if raw and raw.casefold() not in SPR.ALL_WORDS:
            matcher = getattr(self._debts, "match_store", None)
            m = await matcher(raw) if matcher else None
            if m is not None and m.needs_confirm:
                return {"error": "store not found exactly", "did_you_mean": m.canonical,
                        "question": _plain(get_texts(ctx.lang)["store_near_q"].format(raw=raw, canonical=m.canonical)),
                        "note": "Ask the user this exact question; do not guess."}
            name = await SPR.resolve_store(self._debts, raw)
            if not name:
                return {"error": "store not found", "stores": (await self._debts.ordered_stores())[:20]}
        rng, rep = await SPR.period_report(self._debts, name, tf, today, se, off, ctx.lang)
        t = get_texts(ctx.lang)
        return {"report": "store_period" if name else "all_stores_period", "store": name or "all",
                "period": tf, "offset": off, "label": _plain(period_label(t, ctx.lang, rng)),
                "start": rep["start"], "end": rep["end"],
                "purchased": _r(rep["purchased"]), "paid": _r(rep["paid"]), "operations": rep["operations"],
                "previous_period": {"start": rep["prev_start"], "end": rep["prev_end"],
                                    "purchased": _r(rep["prev_purchased"]), "paid": _r(rep["prev_paid"]),
                                    "operations": rep["prev_operations"]},
                "debt_at_period_end": _r(rep["debt_at_end"]), "current_debt": _r(rep["debt"]),
                "last_operation": rep["last_operation"] or None, "last_closed": rep["last_closed"] or None,
                "stores": [{"store": x["store"], "purchased": _r(x["purchased"]), "paid": _r(x["paid"]),
                            "debt": _r(x["debt"]), "operations": x["operations"],
                            "last": x["last_operation"]} for x in rep.get("stores", [])],
                "items": [{"date": i["date"], "store": i["store"], "type": i["type"],
                           "description": i["description"], "amount": _r(i["amount"])}
                          for i in rep["items"][:80]],
                "text": _plain(SPR.render(t, ctx.lang, rng, rep).brief),
                "note": "Only stores with real activity are included (0 uzs stores are skipped). "
                        "purchased = bought on credit in the period; dates DD.MM.YYYY; amounts 500,000 uzs."}

    # ---- 🔍 do'kon nomi: «Balki «Мобах» ni nazarda tutdingizmi?» (1 bosishli tanlov) ----
    def _store_pick(self, ctx: Ctx, tool: str, args: Dict[str, Any], param: str, raw: str, canon: str,
                    new_args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        args = {k: v for k, v in args.items() if v not in (None, "")}
        if any(pk["tool"] == tool and pk["args"] == args for pk in ctx.picks):
            return {"status": "awaiting_user_choice"}
        ctx.picks.append({"tool": tool, "args": args, "param": param, "options": [canon, raw], "kind": "store",
                          "raw": raw, "canon": canon, "new_args": new_args})
        return {"status": "awaiting_user_choice", "did_you_mean": canon,
                "note": "Buttons «✅ Ha, {0}» / «➕ Yangi do'kon» were shown. Do NOT ask in text and do not call "
                        "again.".format(canon)}

    async def _store_arg(self, ctx: Ctx, tool: str, args: Dict[str, Any], param: str = "store",
                         allow_new: bool = True):
        """(kanonik nom, None) yoki (None, tanlov natijasi). EXACT / HIGH — jim; MEDIUM — tugmalar; NEW — o'zi."""
        raw = _clean(args.get(param), 60)
        if allow_new and str(args.get("new_store") or "").strip().lower() in ("yes", "ha", "да", "true", "1"):
            return await self._debts.canonical_store(raw, new_store=True), None
        matcher = getattr(self._debts, "match_store", None)
        m = await matcher(raw) if matcher else None
        if m is not None and m.needs_confirm:
            return None, self._store_pick(ctx, tool, args, param, raw, m.canonical,
                                          {"new_store": "yes"} if allow_new else None)
        return await self._debts.canonical_store(raw), None

    # ---- 🏪 do'konlar va qarz yozuvlari: CRUD ----
    def _debt_json(self, e, lang: str) -> Dict[str, Any]:
        t = get_texts(lang)
        return {"entry_id": e.id, "row": e.sheet_row, "date": e.day, "store": e.store,
                "type": e.kind, "type_label": _plain(t["ai_debt_t_" + e.kind]), "amount": _r(e.amount),
                "description": localize_pay_desc(e.description, lang), "who": e.who}

    async def _t_statement(self, ctx: Ctx, store: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        name, err = await self._need_store(store)
        if err:
            return err
        from app.handlers.menus import store_statement
        t = get_texts(ctx.lang)
        data, fname, _cap = await store_statement(t, self._debts, name, self._tz)
        ctx.files.append((data, fname))
        b = await self._debts.balance(name)
        entries = await self._debts.open_entries(name)
        return {"status": "file_attached", "store": name, "debt": _r(b.debt), "last_closed": b.last_closed or None,
                "cycle_purchased": _r(b.cycle_purchased), "cycle_paid": _r(b.cycle_paid), "entries": len(entries),
                "note": "Only transactions after the last closing date are counted."}

    async def _t_compare_years(self, ctx: Ctx, year_a: Any = None, year_b: Any = None) -> Any:
        from app.services.rollover import year_summary
        cur = self.today().year
        b = int(_num(year_b) or cur)
        a = int(_num(year_a) or (b - 1))
        if not (2000 < a <= cur and 2000 < b <= cur):
            return {"error": "years must be between 2001 and the current year"}
        res = {}
        for y in dict.fromkeys((a, b)):
            s = await year_summary(self._wh, y, flows=self._flows, shop=self._shop, debts=self._debts,
                                   today=self.today())
            for key in ("inflow", "outflow"):
                for x in (s.get(key) or {}).get("top", []):
                    x["display_name"] = localize_product_name(x["name"], ctx.lang)
            res[str(y)] = s

        def delta(path):
            def get(y):
                v = res.get(str(y), {})
                for k in path:
                    v = (v or {}).get(k) if isinstance(v, dict) else None
                return v
            va, vb = get(a), get(b)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and va:
                return round((vb - va) * 100 / va, 1)
            return None
        ctx.analytic = True
        return {"years": res, "change_pct": {"inflow": delta(("inflow", "sum")), "outflow": delta(("outflow", "sum")),
                                             "shop": delta(("shop",)), "other": delta(("other", "sum"))},
                "note": f"Current year {cur} is counted up to today."}

    async def _t_advice(self, ctx: Ctx) -> Any:
        from app.services.advisor import recommendations, snapshot
        snap = await snapshot(self._wh, self._flows, self._shop, self._debts, self.today())
        snap["recommendations"] = [_plain(x) for x in recommendations(get_texts(ctx.lang), snap)]
        ctx.analytic = True
        return snap

    async def _w_rollover(self, ctx: Ctx) -> Any:
        from app.handlers.menus import rollover_card
        t = get_texts(ctx.lang)
        card, ok = await rollover_card(t, self._wh, self.today().year)
        if not ok:
            return {"error": "not available", "message": _plain(card)}
        return self._draft(ctx, "rollover", {"year": self.today().year}, card)

    async def _w_debt_sync(self, ctx: Ctx) -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        from app.handlers.menus import debt_sync_card
        card, changes = await debt_sync_card(get_texts(ctx.lang), self._debts)
        if not changes:
            return {"status": "nothing to do", "message": _plain(card)}
        return self._draft(ctx, "debt_sync", {}, card)

    async def _t_debt_entries(self, ctx: Ctx, store: str = "", date: str = "", text: str = "", kind: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        day = self._parse_day(date, None) if date else None
        rows = await self._debts.entries(_clean(store, 60), day, _clean(text, 60), _kind(kind), limit=60)
        return {"count": len(rows), "entries": [self._debt_json(e, ctx.lang) for e in rows]}

    async def _pick_entry(self, ctx: Ctx, entry_id: Any, store: str, date: str, kind: str, amount: Any):
        """(DebtEntry, None) yoki (None, xato). Bir nechta mos kelsa — ro'yxat (foydalanuvchi tanlaydi)."""
        if self._debts is None:
            return None, {"error": "not configured"}
        eid = int(_num(entry_id) or 0)
        if eid:
            e = await self._debts.entry(eid)
            return (e, None) if e else (None, {"error": "entry not found", "entry_id": eid})
        if not store and not date:
            return None, {"error": "need entry_id, or store and/or date"}
        day = self._parse_day(date, None) if date else None
        rows = await self._debts.entries(_clean(store, 60), day, "", _kind(kind), limit=60)
        value = _money(amount) if str(amount or "").strip() else None
        if value:
            exact = [e for e in rows if abs(e.amount - value) < 0.01]
            rows = exact or rows
        if not rows:
            return None, {"error": "no matching entries"}
        if len(rows) > 1:
            return None, {"error": "several entries match — ask the user which one (by #)",
                          "entries": [self._debt_json(e, ctx.lang) for e in rows[:10]]}
        return rows[0], None

    async def _w_store_add(self, ctx: Ctx, name: str = "", force: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        name = _clean(name, 60)
        if len(name) < 2:
            return {"error": "store name required"}
        forced = str(force or "").strip().lower() in ("yes", "ha", "да", "true", "1")
        matcher = getattr(self._debts, "match_store", None)
        m = await matcher(name) if matcher else None
        if m is not None and (m.level == "exact" or (m.is_known and not forced)):
            return {"error": "already_exists", "store": m.canonical}
        if m is not None and m.needs_confirm and not forced:
            return self._store_pick(ctx, "create_supplier_store", {"name": name}, "name", name, m.canonical,
                                    {"force": "yes"})
        if not forced:
            exact, similar = await self._debts.find_store(name)
            if exact:
                return {"error": "already_exists", "store": exact}
            if similar:
                return {"error": "similar stores exist — ask the user (use force=yes to add anyway)",
                        "similar": similar}
        card = t["ai_d_store_add"].format(store=_esc(name, quote=False))
        return self._draft(ctx, "store_add", {"name": name, "force": forced}, card)

    async def _need_store(self, store: str):
        exact, similar = await self._debts.find_store(_clean(store, 60))
        if exact:
            return exact, None
        if len(similar) == 1:
            return similar[0], None
        if similar:
            return None, {"error": "ambiguous store — ask which one", "similar": similar}
        return None, {"error": "store not found", "stores": (await self._debts.stores())[:20]}

    async def _w_store_rename(self, ctx: Ctx, store: str = "", new_name: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        old, err = await self._need_store(store)
        if err:
            return err
        new = _clean(new_name, 60)
        if len(new) < 2:
            return {"error": "new_name required"}
        dup, _sim = await self._debts.find_store(new)
        if dup and dup.casefold() != old.casefold():
            return {"error": "already_exists", "store": dup}
        n = len(await self._debts.entries(old, limit=100000))
        card = t["ai_d_store_rename"].format(old=_esc(old, quote=False), new=_esc(new, quote=False), n=n)
        return self._draft(ctx, "store_rename", {"old": old, "new": new}, card)

    async def _w_store_delete(self, ctx: Ctx, store: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        name, err = await self._need_store(store)
        if err:
            return err
        bal = await self._debts.balance(name)
        n = len(await self._debts.entries(name, limit=100000))
        warn = "\n\n" + t["ai_store_debt_warn"].format(debt=_n(bal.debt)) if bal.debt > 0.009 else ""
        card = t["ai_d_store_del"].format(store=_esc(name, quote=False), n=n, warn=warn)
        return self._draft(ctx, "store_del", {"name": name, "debt": bal.debt}, card)

    async def _w_debt_edit(self, ctx: Ctx, entry_id: Any = None, store: str = "", date: str = "", kind: str = "",
                           old_amount: Any = None, new_amount: Any = None, new_description: str = "",
                           new_date: str = "") -> Any:
        t = get_texts(ctx.lang)
        e, err = await self._pick_entry(ctx, entry_id, store, date, kind, old_amount)
        if err:
            return err
        amount = _money(new_amount) if str(new_amount or "").strip() else None
        if amount is not None and amount <= 0:
            return {"error": "new_amount must be positive"}
        desc = _clean(new_description, 200) or None
        nday = self._parse_day(new_date, None) if new_date else None
        if nday is not None and nday > self.today():
            return {"error": "date in the future"}
        if amount is None and desc is None and nday is None:
            return {"error": "nothing to change (new_amount, new_description or new_date)"}
        bal = await self._debts.balance(e.store)
        delta = 0.0 if amount is None else (amount - e.amount) * (1 if e.kind == "purchase" else -1)
        if bal.debt + delta < -0.01:
            return {"error": "store debt would become negative", "debt": _r(bal.debt)}
        lines = []
        if amount is not None:
            lines.append(f"💵 {format_uzs(e.amount)} → <b>{format_uzs(amount)}</b>")
        if desc is not None:
            lines.append(f"📦 {_esc(e.description or '—', quote=False)} → <b>{_esc(desc, quote=False)}</b>")
        if nday is not None:
            lines.append(f"📅 {_ru(e.day)} → <b>{nday.strftime('%d.%m.%Y')}</b>")
        card = t["ai_d_debt_edit"].format(id=e.id, date=_ru(e.day), store=_esc(e.store, quote=False),
                                          type=t["ai_debt_t_" + e.kind], changes="\n".join(lines),
                                          old=_n(bal.debt), new=_n(bal.debt + delta))
        return self._draft(ctx, "debt_edit", {"id": e.id, "amount": amount, "description": desc,
                                              "iso": nday.isoformat() if nday else None,
                                              "expect": [e.store, e.purchase, e.paid]}, card)

    async def _w_debt_delete(self, ctx: Ctx, entry_id: Any = None, store: str = "", date: str = "", kind: str = "",
                             amount: Any = None) -> Any:
        t = get_texts(ctx.lang)
        e, err = await self._pick_entry(ctx, entry_id, store, date, kind, amount)
        if err:
            return err
        bal = await self._debts.balance(e.store)
        delta = -e.purchase + e.paid
        card = t["ai_d_debt_del"].format(id=e.id, date=_ru(e.day), store=_esc(e.store, quote=False),
                                         type=t["ai_debt_t_" + e.kind], amount=_n(e.amount),
                                         desc=_esc(e.description or "—", quote=False),
                                         old=_n(bal.debt), new=_n(bal.debt + delta))
        return self._draft(ctx, "debt_del", {"id": e.id, "expect": [e.store, e.purchase, e.paid]}, card)

    async def _w_debt_purchase(self, ctx: Ctx, store: str = "", amount: Any = None, description: str = "",
                               date: str = "", new_store: str = "", payment: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        value = _money(amount)
        if not value or value <= 0:
            return {"error": "amount not understood (e.g. 3 200 000)"}
        store = _clean(store, 60)
        day = self._parse_day(date, self.today())
        future = None
        if day > self.today():                               # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, self.today()
        desc = _clean(description, 200) or t["ai_debt_default_desc"]
        from app.services.resolve import FOOD_STORE, is_food
        if (is_food(store) or is_food(description)) and self._shop is not None:
            return await self._w_shop(ctx, amount, date, mode="add",
                                      description=_clean(description, 150))     # 🥗 yagona oziq-ovqat hisobi
        if is_food(store) or is_food(description):
            # 🥗 qarzga oziq-ovqat — alohida «Озиқ-овқат» hisobi; sotuvchi nomi izohda saqlanadi
            if not is_food(store) and store.casefold() not in desc.casefold():
                desc = f"{store}: {desc}"[:200]
            canon = FOOD_STORE
        else:
            canon, pick = "", None
            if store:
                canon, pick = await self._store_arg(ctx, "draft_store_purchase",
                                                    {"store": store, "amount": amount, "description": description,
                                                     "date": date, "new_store": new_store, "payment": payment})
            if pick is not None:
                return pick
        payload = {"store": canon, "amount": value, "description": desc, "iso": day.isoformat()}
        if canon != FOOD_STORE:
            from app.services import credit_inflow as CI
            catalog = await self._wh.catalog() if hasattr(self._wh, "catalog") else []
            lines = CI.plan(desc, canon, catalog) if catalog else []
            names = {r["name"] or (r["cands"] or [""])[0] for r in lines} - {""}
            for d in [d for d in ctx.drafts if d.kind == "inflow" and d.payload.get("name") in names]:
                if not canon or not PC.store_of(d.payload) or _key_eq(PC.store_of(d.payload), canon):
                    self.drafts.take(d.id)                  # shu xabardagi 📥 kartasi — xuddi shu xarid: bitta karta
                    ctx.drafts.remove(d)
                else:
                    payload["no_inflow"] = True             # boshqa do'kondan alohida kirim — ikki marta yozilmasin
            if lines and not payload.get("no_inflow"):
                line = lines[0]
                if len(lines) == 1 and not line["name"] and not line["cands"] and line["unit"] \
                        and _new_name(line["q"]):           # katalogda o'xshashi ham yo'q — yangi tovar taklifi
                    qty = line["qty"]
                    if self._is_cash(ctx, payment):         # naqd: faqat Приход (yangi tovar bilan)
                        return await self._w_inflow(ctx, product=line["q"], quantity=qty,
                                                    price_per_unit=value / qty, supplier=canon or store,
                                                    date=date, payment="cash", unit=line["unit"], new_product="yes")
                    payload["new_item"] = {"name": _new_name(line["q"]), "unit": _new_unit(line["unit"])}
                    payload["description"] = f"{_new_name(line['q'])} {_n(qty)} {line['unit']}"
                    payload["items_text"] = f"{_new_name(line['q'])} — {_n(qty)} {line['unit']}"
                else:
                    payload["lines"] = lines
                    PC.refresh_items(get_texts(ctx.lang), SimpleNamespace(kind="debt_purchase", payload=payload))
        if not canon:                                       # 🏪 do'kon aytilmagan — tugmalar (qolgan maydonlar saqlanadi)
            res = await self._store_draft(ctx, "debt_purchase", payload, "", future)
        else:
            if canon != FOOD_STORE and hasattr(self._debts, "match_store") and not any(
                    _key_eq(canon, s) for s in await self._debts.stores()):
                payload["new_store"] = True                 # 🆕 tasdiqlangach reyestr + Sheets ga yoziladi
            elif hasattr(self._debts, "entries"):
                from app.services.arrival_debt import same_day_debt
                dup = await same_day_debt(self._debts, day, canon, value)
                if dup is not None:
                    payload["dup_id"] = dup.id
            res = self._draft(ctx, "debt_purchase", payload, "", future=future)
        if "draft_id" in res and self._is_cash(ctx, payment):
            d = ctx.drafts[-1]
            if PC.can_be_cash(d):                           # 💵 naqd: faqat Приход
                PC.toggle_cash(d, True)
                d.card = PC.render(t, d)
            else:                                           # ombor tovari emas va naqd — yoziladigan narsa yo'q
                self.drafts.take(d.id)
                ctx.drafts.remove(d)
                return {"error": "paid in cash and not a warehouse item — nothing to record as debt; if it is an "
                                 "operating expense use draft_other_expense",
                        "message": _plain(t["pc_cash_no_item"])}
        return res

    async def _w_debt_payment(self, ctx: Ctx, store: str = "", amount: Any = None, date: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        canon, pick = await self._store_arg(ctx, "draft_store_payment", {"store": store, "amount": amount,
                                                                          "date": date}, allow_new=False)
        if pick is not None:
            return pick
        cur = await self._debts.balance(canon)
        if cur.debt <= 0:
            return {"error": "this store has no debt", "store": canon}
        raw = str(amount or "").strip().lower()
        full = not raw or raw in ("full", "all", "hammasi", "to'liq", "toliq", "yopildi", "0", "полностью", "весь")
        value = cur.debt if full else _money(amount)
        if not value or value <= 0:
            return {"error": "amount not understood"}
        if value > cur.debt + 0.01:
            return {"error": "payment is larger than the debt", "debt": _r(cur.debt)}
        day = self._parse_day(date, self.today())
        future = None
        if day > self.today():                               # 📅 kelajak sana: yozilmaydi, bugun bilan taklif
            future, day = day, self.today()
        card = t["ai_d_debt_pay"].format(store=_esc(canon), amount=_n(value), old=_n(cur.debt),
                                         new=_n(cur.debt - value), date=day.strftime("%d.%m.%Y"))
        return self._draft(ctx, "debt_pay", {"store": canon, "amount": value, "iso": day.isoformat()}, card,
                           future=future)

    @staticmethod
    def _audit_rows(rows) -> list:
        from datetime import datetime as _dt
        out = []
        for r in rows:
            out.append({"when": _dt.fromtimestamp(int(r["created_at"])).strftime("%d.%m.%Y %H:%M"),
                        "action": r.get("action"), "target": r.get("target"), "source": r.get("source"),
                        "name": r.get("created_by_name") or r.get("user_name"),
                        "username": ("@" + r["created_by_username"]) if r.get("created_by_username") else None,
                        "phone": r.get("created_by_phone"), "user_id": r.get("created_by_user_id") or r.get("user_id"),
                        "details": r.get("details")})
        return out

    async def _r_audit_who(self, ctx: Ctx, query: str = "") -> Any:
        from app.services import audit_trail
        rows = await audit_trail.who_entered(_clean(query, 80), limit=20)
        if not rows:
            return {"found": 0, "note": "no audit records match (audit started with v23; older entries have only "
                                        "the «Кто внёс» column in the sheets)"}
        return {"found": len(rows), "entries": self._audit_rows(rows)}

    async def _r_audit_user(self, ctx: Ctx, user: str = "", limit: Any = 20) -> Any:
        from app.services import audit_trail
        try:
            n = max(1, min(50, int(float(limit or 20))))
        except (TypeError, ValueError):
            n = 20
        rows = await audit_trail.by_user(_clean(user, 80), limit=n)
        if not rows:
            return {"found": 0, "note": "no records by this user"}
        return {"found": len(rows), "entries": self._audit_rows(rows)}

    def _ledger(self):
        return getattr(self._shop, "food_sync", None) if self._shop is not None else None

    async def _r_food_entries(self, ctx: Ctx, date: str = "") -> Any:
        led = self._ledger()
        if led is None or not hasattr(led, "txs"):
            return {"error": "not configured"}
        day = self._parse_day(date, self.today())
        rows = await led.txs(day)
        return {"date": day.isoformat(), "total": _r(sum(r["amount"] for r in rows)),
                "entries": [{"tx_id": r["tx_id"], "amount": _r(r["amount"]), "description": r["description"],
                             "who": r["who"]} for r in rows]}

    async def _w_food_tx(self, ctx: Ctx, action: str = "", tx_id: str = "", date: str = "", amount: Any = None,
                         new_amount: Any = None, new_date: str = "") -> Any:
        led = self._ledger()
        if led is None or not hasattr(led, "tx"):
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        row = await led.tx(tx_id) if tx_id else None
        if row is None:
            day = self._parse_day(date, self.today())
            rows = await led.txs(day)
            want = _money(amount) if amount not in (None, "") else None
            hits = [r for r in rows if want is None or abs(r["amount"] - want) < 1]
            if len(hits) != 1:
                return {"error": "pick one entry (tx_id)", "entries": [
                    {"tx_id": r["tx_id"], "amount": _r(r["amount"]), "description": r["description"]} for r in rows]}
            row = hits[0]
        d = row["day"]
        when = f"{d[8:10]}.{d[5:7]}.{d[:4]}"
        if str(action).strip().lower().startswith(("del", "o'ch", "och", "уда", "bekor")):
            card = t["ai_d_food_del"].format(date=when, amount=_n(row["amount"]), desc=_esc(row["description"] or ""),
                                             tx=row["tx_id"])
            return self._draft(ctx, "food_tx", {"tx_id": row["tx_id"], "action": "delete",
                                                "expect": row["amount"]}, card)
        value = _money(new_amount) if new_amount not in (None, "") else None
        nday = self._parse_day(new_date, None) if new_date else None
        if nday is not None and nday > self.today():
            return {"error": "future date"}
        if value is None and nday is None:
            return {"error": "new_amount or new_date required"}
        card = t["ai_d_food_edit"].format(date=when, amount=_n(row["amount"]), new=_n(value or row["amount"]),
                                          new_date=nday.strftime("%d.%m.%Y") if nday else when, tx=row["tx_id"])
        return self._draft(ctx, "food_tx", {"tx_id": row["tx_id"], "action": "edit", "expect": row["amount"],
                                            "amount": value, "iso": nday.isoformat() if nday else None}, card)

    def _month_label(self, lang: str, ym) -> str:
        from app.locales.texts import month_name
        return f"{month_name(lang, int(ym[1]))} {int(ym[0])}"

    async def _w_close_debt(self, ctx: Ctx, store: str = "", mode: str = "", month: str = "", year: Any = "") -> Any:
        """💸 To'liq / bitta oy / bitta oydan tashqari — qarzni oylar bo'yicha yopish kartasi."""
        if self._debts is None:
            return {"error": "not configured"}
        from app.services.month_words import find_month
        t = get_texts(ctx.lang)
        canon, pick = await self._store_arg(ctx, "draft_close_debt", {"store": store, "mode": mode, "month": month,
                                                                       "year": year}, allow_new=False)
        if pick is not None:
            return pick
        months = await self._debts.month_debts(canon)
        if not months:
            return {"error": "this store has no debt", "store": canon}
        m = str(mode or "").strip().lower()
        m = "except" if m.startswith(("exc", "tash", "кром", "крoм", "бошқа")) else             "month" if m.startswith(("mon", "oy", "мес", "ой")) else "all"
        target = None
        if m != "all":
            target = find_month(f"{month} {year or ''}", self.today())
            if target is None:
                return {"error": "month not understood", "open_months": [f"{y}-{mo:02d}" for y, mo in months]}
            if target not in months:
                return {"error": "this month has no open debt",
                        "open_months": {f"{y}-{mo:02d}": _r(v) for (y, mo), v in months.items()}}
        close = [k for k in months if (m == "all" or (m == "month" and k == target) or (m == "except" and k != target))]
        if not close:
            return {"error": "nothing to close (only the excluded month has debt)"}
        keep = target if m == "except" else None
        total = round(sum(months[k] for k in close), 2)
        debt = round(sum(months.values()), 2)
        lines = "\n".join(f"✅ {self._month_label(ctx.lang, k)}: {_n(months[k])}" for k in close)
        left = [k for k in months if k not in close]
        open_lines = "\n".join(f"⏳ {self._month_label(ctx.lang, k)}: {_n(months[k])}" for k in left) or "—"
        card = t["ai_d_close_months"].format(store=_esc(canon), lines=lines, open=open_lines,
                                             amount=_n(total), old=_n(debt), new=_n(debt - total))
        return self._draft(ctx, "debt_close_months",
                           {"store": canon, "months": [list(k) for k in close], "keep": list(keep) if keep else None,
                            "amount": total, "iso": self.today().isoformat()}, card)

    async def _w_month_report(self, ctx: Ctx, month: str = "", year: Any = "", store: str = "") -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        from app.services.month_words import find_month
        today = self.today()
        ym = find_month(f"{month} {year or ''}", today) if str(month or "").strip() else (today.year, today.month)
        if ym is None:
            return {"error": "month not understood"}
        if ym > (today.year, today.month):
            return {"error": "future month"}
        t = get_texts(ctx.lang)
        card = t["ai_d_month_report"].format(month=self._month_label(ctx.lang, ym))
        payload: Dict[str, Any] = {"year": ym[0], "month": ym[1]}
        if _clean(store, 60):
            canon = await self._debts.canonical_store(_clean(store, 60))
            payload["store"] = canon
            card += f"\n🏪 {_esc(canon)}"
        return self._draft(ctx, "store_month_pdf", payload, card)

    async def _w_debt_settle_all(self, ctx: Ctx) -> Any:
        if self._debts is None:
            return {"error": "not configured"}
        t = get_texts(ctx.lang)
        open_ = await self._debts.balances()
        if not open_:
            return {"error": "no open debts", "message": t["debts_all_closed"]}
        lines = [f"🏪 {_esc(b.store)} — {format_uzs(b.debt)}" for b in open_]
        card = t["ai_d_debt_all"].format(lines="\n".join(lines), total=_n(sum(b.debt for b in open_)))
        return self._draft(ctx, "debt_settle_all", {"stores": [[b.store, b.debt] for b in open_],
                                                    "iso": self.today().isoformat()}, card)

    # ---- 🏷 yangi kategoriya ----
    async def _w_category(self, ctx: Ctx, name: str = "") -> Any:
        t = get_texts(ctx.lang)
        name = _clean(name, 60)
        if len(name) < 2:
            return {"error": "category name required"}
        cats = await self._wh.all_categories()
        dup = next((c for c in cats if c.casefold() == name.casefold()
                    or cat_label(c, ctx.lang).split(" ", 1)[-1].casefold() == name.casefold()), None)
        if dup:
            return {"error": "already_exists", "category": dup}
        return self._draft(ctx, "category_add", {"name": name}, t["ai_d_category"].format(name=_esc(name, quote=False)))

    # ---------------- 📦 mahsulot ma'lumotlari / 🏷 kategoriya / 👥 foydalanuvchilar ----------------
    async def _find_category(self, ctx: Ctx, name: str) -> Tuple[Optional[str], List[str]]:
        cats = await self._wh.all_categories()
        key = _clean(name, 60).casefold()
        if not key:
            return None, cats

        def forms(c: str) -> List[str]:
            return [c.casefold(), cat_label(c, ctx.lang).split(" ", 1)[-1].casefold(),
                    cat_label(c, "uz").split(" ", 1)[-1].casefold(), cat_label(c, "ru").split(" ", 1)[-1].casefold()]

        hit = next((c for c in cats if key in forms(c)), None)
        if hit is None:
            near = [c for c in cats if any(key in f or f in key for f in forms(c))]
            if len(near) == 1:
                hit = near[0]
        return hit, cats

    async def _w_shop_send(self, ctx: Ctx, date: str = "") -> Any:
        t = get_texts(ctx.lang)
        day = self._parse_day(date, self.today()) or self.today()
        if day > self.today():
            return {"error": "date in the future — not allowed"}
        if self._shop is None:
            return {"error": "shop service unavailable"}
        found = await self._shop.get_day(day)
        if not found or not found[0] or found[1] is None:
            return {"error": "no food expense entered for this day", "message": _plain(t["no_data"])}
        if self._pending is not None and await self._pending.is_sent("shop", day.isoformat()) is True:
            return {"error": "already sent today", "message": _plain(t["shop_already_sent"])}
        card = t["ai_d_shop_send"].format(date=day.strftime("%d.%m.%Y"), amount=format_uzs(found[1]))
        return self._draft(ctx, "shop_send", {"iso": day.isoformat(), "amount": found[1], "notify_boss": True},
                           card)

    async def _w_product_details(self, ctx: Ctx, product: str = "", unit: str = "", category: str = "",
                                 min_stock: Any = None, pack: Any = None) -> Any:
        t = get_texts(ctx.lang)
        p, err = await self._need_product(product)
        if err:
            return err
        changes: Dict[str, Any] = {}
        lines: List[str] = []
        unit = _clean(unit, 20)
        if unit:
            canon = await self._wh.canonical_unit(unit) if hasattr(self._wh, "canonical_unit") else None
            unit = canon or unit
            if unit.casefold() != str(p.unit).casefold():
                changes["unit"] = unit
                lines.append(t["ai_pe_unit"].format(old=_esc(pu(ctx.lang, p.unit)), new=_esc(pu(ctx.lang, unit))))
        if _clean(category, 60):
            cat, cats = await self._find_category(ctx, category)
            if cat is None:
                return {"error": "unknown category", "categories": [cat_label(c, ctx.lang) for c in cats][:20]}
            if cat != p.category:
                changes["category"] = cat
                lines.append(t["ai_pe_cat"].format(old=_esc(cat_label(p.category, ctx.lang) if p.category else "—"),
                                                   new=_esc(cat_label(cat, ctx.lang))))
        if min_stock not in (None, ""):
            v = _num(min_stock)
            if v is None or v <= 0:
                return {"error": "min_stock must be > 0"}
            if abs(v - float(p.min_stock or 0)) > 1e-9:
                changes["min"] = v
                lines.append(t["ai_pe_min"].format(old=_n(p.min_stock), new=_n(v), unit=pu(ctx.lang, unit or p.unit)))
        if pack not in (None, ""):
            v = _num(pack)
            if v is None or v < 1:
                return {"error": "pack must be >= 1"}
            if abs(v - float(p.pack or 1)) > 1e-9:
                changes["pack"] = v
                lines.append(t["ai_pe_pack"].format(old=_n(p.pack or 1), new=_n(v), unit=pu(ctx.lang, unit or p.unit)))
        if not changes:
            return {"error": "nothing to change — say which field (birlik / kategoriya / min norma / karobka) and "
                             "the new value", "current": self._product_row(p, ctx.lang)}
        card = t["ai_d_product_edit"].format(name=pn(ctx.lang, p.name), changes="\n".join(lines))
        return self._draft(ctx, "product_edit", dict(changes, name=p.name), card)

    async def _w_manage_category(self, ctx: Ctx, action: str = "", category: str = "", new_name: str = "") -> Any:
        t = get_texts(ctx.lang)
        act = str(action or "").strip().lower()
        act = "delete" if act.startswith(("del", "o'ch", "och", "уда", "ўч")) else "rename" if act.startswith(
            ("ren", "nom", "qayta", "пере", "ном")) else act
        cat, cats = await self._find_category(ctx, category)
        if cat is None:
            return {"error": "unknown category", "categories": [cat_label(c, ctx.lang) for c in cats][:20]}
        shown = _esc(cat_label(cat, ctx.lang))
        if act == "delete":
            count = (await self._wh.category_counts()).get(cat.casefold(), 0)
            if count:
                return {"error": "category_in_use", "products": count,
                        "message": _plain(t["wh_cat_has_products"].format(count=count))}
            return self._draft(ctx, "category_del", {"name": cat}, t["ai_d_cat_del"].format(name=shown))
        if act == "rename":
            new = _clean(new_name, 60)
            if len(new) < 2:
                return {"error": "new_name required"}
            dup, _ = await self._find_category(ctx, new)
            if dup is not None and dup != cat:
                return {"error": "already_exists", "category": cat_label(dup, ctx.lang)}
            return self._draft(ctx, "category_rename", {"old": cat, "new": new},
                               t["ai_d_cat_rename"].format(old=shown, new=_esc(new)))
        return {"error": "action must be rename or delete"}

    _ROLE_WORDS = (("admin", ("admin", "админ", "administrator")),
                   ("boss", ("boss", "босс", "rahbar", "раҳбар", "руковод", "direktor", "директор", "shef", "шеф")),
                   ("storekeeper", ("sklad", "склад", "storekeeper", "omborchi", "омборчи", "кладовщ", "nazoratchi")),
                   ("master", ("usta", "уста", "master", "мастер")),
                   ("worker", ("ishchi", "ишчи", "worker", "рабоч", "работник")))

    @classmethod
    def _role_from(cls, word: str) -> Optional[Role]:
        w = str(word or "").strip().lower()
        for value, keys in cls._ROLE_WORDS:
            if any(w.startswith(k) or k in w for k in keys):
                return Role(value)
        return None

    async def _find_user(self, query: str, pending_only: bool = False):
        repo = self.repo
        users = await (repo.list_pending() if pending_only else repo.all_users())
        q = _clean(query, 60).lstrip("@").casefold()
        if not q:
            return (users[0], []) if len(users) == 1 else (None, users)
        digits = re.sub(r"\D", "", q)
        exact = [u for u in users if str(u.id) == q or (u.username or "").casefold() == q
                 or (digits and len(digits) >= 7 and re.sub(r"\D", "", u.phone or "").endswith(digits[-9:]))
                 or (u.full_name or "").casefold() == q]
        if len(exact) == 1:
            return exact[0], []
        def fields(u) -> List[str]:
            return [str(x or "").casefold() for x in (u.full_name, u.username, u.worker_name, u.master_name)]

        words = [u for u in users if any(w.startswith(q) for f in fields(u) for w in f.split())]   # «Ali» -> Ali …
        hits = words or [u for u in users if any(q in f for f in fields(u))]
        if not hits:                                    # 🎙 xato eshitilgan ism: o'xshashi (faqat ism bo'yicha)
            names = [u.full_name or "" for u in users]
            near = set(fuzzy_any(q, names, limit=2))
            hits = [u for u in users if (u.full_name or "") in near]
        return (hits[0], []) if len(hits) == 1 else (None, hits or exact)

    async def _w_manage_user(self, ctx: Ctx, action: str = "", user: str = "", role: str = "", name: str = "",
                             phone: str = "") -> Any:
        t = get_texts(ctx.lang)
        if self.repo is None:
            return {"error": "user management is not available"}
        act = str(action or "").strip().lower()
        if act not in ("approve", "reject", "set_role", "link_worker", "link_master", "phone", "remove"):
            return {"error": "unknown action"}
        target, cands = await self._find_user(user, pending_only=act in ("approve", "reject"))
        if target is None:
            return {"error": "user not found or ambiguous — ask which one",
                    "candidates": [f"{u.full_name} (@{u.username or '—'}, id {u.id})" for u in cands][:8]}
        if target.id == ctx.user_id and act != "phone":
            return {"error": "cannot change yourself", "message": _plain(t["cannot_self"])}
        who = _esc(target.full_name)
        payload: Dict[str, Any] = {"uid": target.id, "action": act}
        if act in ("approve", "set_role"):
            r = self._role_from(role)
            if r is None:
                return {"error": "role required: admin | boss | sklad | usta | ishchi"}
            if act == "set_role" and r == target.role:
                return {"error": "already has this role"}
            payload["role"] = r.value
            detail = t["ai_mu_role"].format(role=t.get("role_" + r.value, r.value))
        elif act == "link_master":
            from app.services.warehouse import MASTER
            masters = list(await self._wh.directory(MASTER))
            hit = exact_any(name, masters) or (fuzzy_any(name, masters) if name else None)
            if isinstance(hit, list):
                hit = hit[0] if len(hit) == 1 else None
            if not hit:
                return {"error": "master name not in Справочник «Мастера»", "masters": masters[:15]}
            payload["name"] = hit
            detail = t["ai_mu_master"].format(name=_esc(hit))
        elif act == "link_worker":
            if target.role != Role.WORKER:
                return {"error": "only a worker (ishchi) can be linked to the attendance sheet"}
            names: List[str] = []
            if self._att is not None:
                today = self.today()
                prev = today.replace(day=1) - timedelta(days=1)
                for y, m in ((today.year, today.month), (prev.year, prev.month)):
                    names = list(await self._att.worker_names(y, m))
                    if names:
                        break
            from app.services.workers import find_workers        # «Санжар» va «Sanjar» — ikki kishi: taxmin yo'q
            said = _clean(name, 60)
            hits = [said] if said in names else [names[i] for i in find_workers(said, names)]
            if len(hits) != 1:
                return {"error": "several similar names — ask which one" if hits else "name not in the attendance sheet",
                        "names": hits or names[:20]}
            hit = hits[0]
            payload["name"] = hit
            detail = t["ai_mu_worker"].format(name=_esc(hit))
        elif act == "phone":
            from app.handlers.profile import normalize_phone
            ph = normalize_phone(str(phone or ""))
            if ph is None:
                return {"error": "bad phone", "message": _plain(t["phone_bad"])}
            payload["phone"] = ph
            detail = t["ai_mu_phone"].format(phone=_esc(ph))
        else:
            detail = t["ai_mu_" + act]
        card = t["ai_d_user"].format(name=who, uid=target.id,
                                     role=t.get("role_" + target.role.value, "—") if target.role else "🆕",
                                     detail=detail)
        return self._draft(ctx, "user_" + act, payload, card)

    @staticmethod
    def _money_args(name: str, allowed: Dict[str, Any]) -> None:
        """💵 Summalar `money_input` orqali butun songa: «150» -> 150, «50 ming» -> 50 000 (taxminsiz)."""
        keys = tuple(_MONEY_PARAMS.get(name, ())) + (("new_amount",) if "new_amount" in allowed else ())
        for k in keys:
            v = allowed.get(k)
            if v in (None, "") or isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and (float(v) == 0 or (isinstance(v, float) and not v.is_integer())):
                continue                                    # 0 — «narx keyin»; kasr narx — o'zgarishsiz
            p = money_input.normalize_ai_amount(v)
            if p.status == money_input.OK:
                allowed[k] = p.amount

    async def rebuild_list(self, user, tool: str, args: Dict[str, Any], lang: str):
        """📄 Ro'yxatni retseptdan qayta tuzish (faqat o'qish vositalari, foydalanuvchining o'z ruxsati bilan)."""
        spec = self._tools.get(tool)
        if spec is None or spec.write:
            return None
        ctx = Ctx(user.id, getattr(user, "role", None), lang, getattr(user, "full_name", "") or "",
                  master_name=getattr(user, "master_name", "") or "")
        result = await self.run_tool(tool, args, ctx)
        if ctx.list is not None:
            return ctx.list
        if isinstance(result, dict) and "error" not in result:
            return self._list_for(tool, result, lang)
        return None

    async def run_tool(self, name: str, args: Dict[str, Any], ctx: Ctx, trusted: bool = False) -> Any:
        """trusted=True — faqat 🗂 menyu (router o'zi MANAGE_WAREHOUSE ni tekshiradi): Gemini chaqirilmaydi,
        faqat qoralama yasaladi; bajarish baribir ai_confirm dagi ruxsat tekshiruvidan o'tadi."""
        tool = self._tools.get(name)
        if tool is None or not (tool.allow(ctx.role) or (trusted and tool.write)):
            return {"error": "tool not allowed for this role"}
        allowed = {k: v for k, v in (args or {}).items() if k in tool.params}
        allowed.pop("notify_boss", None)
        quiet = _falsy((args or {}).get("notify_boss")) if tool.write else False
        before = len(ctx.drafts)
        if trusted:
            ctx.trusted = True
        if tool.write and not trusted:
            self._money_args(name, allowed)
        if ctx.said_day and name in _SAID_DAY_TOOLS:         # 📅 matndagi aniq sana — model unutsa / adashsa ham shu
            allowed["date"] = ctx.said_day
        ck = None
        if not tool.write and name not in self._NO_CACHE:
            ck = (name, json.dumps(allowed, sort_keys=True, default=str), ctx.role.value if ctx.role else "", ctx.lang)
            hit = self._snap.get(ck)
            if hit is not None and time.monotonic() - hit[0] < SNAP_TTL:
                return self._paginate(name, hit[1], ctx, allowed)
        try:
            result = await tool.run(ctx, **allowed)
            if ck is not None and isinstance(result, dict) and "error" not in result:
                if len(self._snap) > 300:
                    self._snap.clear()
                self._snap[ck] = (time.monotonic(), result)
            if quiet:
                for d in ctx.drafts[before:]:
                    d.payload["notify_boss"] = False      # 🔕 Bossga yuborilmasin (kechki hisobotga ham emas)
                    d.payload["deferred"] = False
        except BadDate as e:                             # 📅 sana tushunilmadi — bugungi sana olinmaydi, so'raladi
            logger.info("Sana tushunilmadi: %s (%s)", e, name)
            return {"error": "date_not_understood — ask the user for the exact date ONCE, never assume today",
                    "message": _plain(get_texts(ctx.lang)["date_bad"].format(raw=_clean(e, 40)))}
        except Exception as e:
            logger.exception("AI vositasi xatosi: %s", name)
            return {"error": type(e).__name__}
        if (not trusted and name in _PRODUCT_TOOLS and isinstance(result, dict)
                and result.get("error") == "ambiguous" and result.get("candidates")):
            result = await self._product_pick(ctx, name, dict(allowed), result["candidates"], quiet)
        result = self._paginate(name, result, ctx, allowed)
        text = json.dumps(result, ensure_ascii=False, default=str)
        return result if len(text) < 12000 else {"truncated": text[:12000]}

    # ---------------- Gemini ----------------
    def _system(self, role: Optional[Role], lang: str) -> str:
        today = self.today()
        t = get_texts(lang)
        refusal = t["ai_offtopic"]
        language = {"ru": "Russian", "cyrl": "Uzbek in CYRILLIC script (Ўзбек кирилл ёзуви)"}.get(
            lang, "Uzbek in LATIN script (o'zbek lotin)")
        common = ("Boss synonyms: boss, rahbar, direktor, xo'jayin, boshliq, шеф, руководитель. If the user says not to "
                  "notify the boss («rahbarga yuborma», «bossga tashlama», «не отправляй руководителю»), pass "
                  "notify_boss=false to the draft tool. When listing OUTFLOWS (Расход) ALWAYS show who took each item "
                  "(recipient / Мастер / Получатель) with date, product, quantity and sum. Masters, stores and units are matched to Справочник "
                  "automatically — never invent new ones; if a tool says the master is new, ask before "
                  "new_recipient=yes. DATES: if the user mentions ANY date («20-dekabrga», «20 dekabr», "
                  "«20.12», «kecha», «o'tgan juma», «вчера») you MUST pass it in `date` (as said or YYYY-MM-DD); leave it "
                  "empty ONLY when no date was mentioned. Ignore filler words («iltimos», «anaqa», «haligi», «yozib "
                  "qo'y», «qilib ber», «пожалуйста»). "
                  "For advice use get_business_advice and explain with its numbers. "
                  "You get NO further turn after draft cards are created: for a compound command emit ALL the "
                  "draft_* calls together in ONE response. "
                  "Nothing is saved until the user presses ✅ Tasdiqlash on each card created by a draft_* / create_* "
                  "tool; never claim something is saved. If a tool returns an error (missing data, ambiguous name, "
                  "not enough stock), ask ONE short question. For PDF/CSV requests call export_file.")
        if role in (Role.BOSS, Role.ADMIN):
            common += " For «Dashboard» / 'grafik' / 'Jonli Dashboard' call open_live_dashboard."
        common += (" PRODUCT NAMES: «mahsulot/mahsuloti/tovar/material/товар» and case endings («-dan», «-ni», «-ga») "
                   "are grammar, not part of the name and not a separate thing: «Mix mahsuloti 48 kg» -> "
                   "product=Mix, «kram» means kg; «Salaska 50dan» -> product='Salaska 50'.")
        common += (" INTENT FIRST: free text is usually a question or a command, NOT a product name. Classify it "
                   "(report / period figures, debts, payment history, inflow / outflow, food or other expense, "
                   "Q&A) and call the matching tool. Only call search_products when the user clearly asks about a "
                   "specific product's stock / price; show at most the 3-5 best matches, never dump catalog lists. "
                   "PERIODS: for any timeframe question about kirim / chiqim / xarajat / qarz / qoldiq («bugun», "
                   "«kecha», «shu hafta», «noyabr oyi», «kuzgi mavsum», «4-chorak», «2026 yil», «15.11 dan 04.12 "
                   "gacha») call period_report with the user's own period words. Payment / closing history («qachon "
                   "qancha to'langan») ONLY when explicitly asked (history=yes); otherwise give just the period figures "
                   "and the active unpaid balance. All money as '500,000 uzs'.")
        common += (" SHORT COMMANDS: most messages are telegraphic 1-4 word voice commands — act on the FIRST try, "
                   "never ask for words that a tool can default. «Petlya 50 kirim» -> draft_inflow(product, quantity) "
                   "WITHOUT supplier (the tool shows store buttons); «Petlya 10 ta 5000 keldi» -> draft_inflow("
                   "price_per_unit=5000); «Mobaks petlya 10 ta 50 ming keldi» -> draft_store_purchase(store=Mobaks, "
                   "amount='50 ming', description='petlya 10 ta'); «Petlya 5 ta ketdi» -> draft_outflow; a store named in an "
                   "inflow goes to supplier, the tool itself records the store debt — never create both cards; "
                   "«naqdga olingan», «to'langan», «qarzga emas» -> payment=cash (for an already recorded arrival -> "
                   "draft_mark_cash); a message that is ONLY a product name («Petlya») -> search_products; «Behruz "
                   "oyligi» -> payroll_summary(worker=Behruz); «Behruz oyligi 3 mln» -> draft_worker_salary; «Samadga 10 petlya» / «Petlya 10 "
                   "Samadga» -> draft_outflow(recipient=Samad); «Petlya 10 chiqim» -> draft_outflow WITHOUT recipient "
                   "(the user taps a master button); «Oziq-ovqat 450» -> draft_shop_expense(amount='450'); «Akfa "
                   "yopildi» -> draft_close_debt(store, mode=all); «Akfaga 2 mln» / «Akfa 2 mln to'landi» -> "
                   "draft_store_payment; «Akfadan 3 mln qarz» -> draft_store_purchase; «Hamma keldi» / «Hamma "
                   "keldi, Sardor yo'q» -> draft_attendance(everyone_present=yes, absent=...); «Yangi ishchi Behruz» -> "
                   "draft_worker(action=add); «Sardorni ro'yxatdan o'chir» -> draft_worker(action=remove); «Behruz "
                   "21-dekabrda kelgan» -> draft_worker_mark(worker, date, status=+); «28-dekabrdan 31-dekabrgacha dam "
                   "kunlari / ishlamaymiz» -> draft_holidays(start_date, end_date), future dates are fine there; "
                   "«Behruzning oyligini 2.5 mln qil» -> draft_worker_salary(worker, new_salary); similar worker names "
                   "(«Санжар» / «Sanjar») are different people: pass the name as said, the tool shows buttons; "
                   "a date in the future is never saved (the card offers today's date); «Petlya qoldiq» -> "
                   "search_products; «Tanqislar» -> low_stock_products; «Qarzlar» -> get_supplier_debts; "
                   "«Benzin 200» -> draft_other_expense. Pass amounts EXACTLY as said (a string, "
                   "e.g. '150', '50 ming' or '3 mln 200 ming'): '150' means 150 so'm — cheap items really cost 50, 100 "
                   "or 150 so'm. NEVER append zeros, never multiply by 10 or 1000 on your own and never ask whether to "
                   "add 000; only the words ming / тысяч / k and mln / million scale a number. A line starting with "
                   "[HINT] is the bot's own parse of the command: follow it unless the conversation clearly says "
                   "otherwise. Short follow-ups («Akfani», «ha, o'shani», «yo'q, 20 ta») refer to the previous turn.")
        if role == Role.BOSS:
            rights = ("ROLE = BOSS: full analytics (stock, valuations, deficits, unpriced items, new products, "
                      "store and other expenses, attendance, payroll, store debts, store statements, business "
                      "advice) AND may record operations: ➕ inflow (draft_inflow), ➖ outflow (draft_outflow), "
                      "🥗 food expense (draft_shop_expense, mode=add; food_entries / draft_food_entry_change), "
                      "🏪 store credit purchase (draft_store_purchase), ✅ debt payment / closing "
                      "(draft_store_payment, draft_close_debt, draft_settle_all_debts), 🏪 supplier stores and the "
                      "debt ledger — create_supplier_store, rename_supplier_store, delete_supplier_store, "
                      "search_supplier_debt_entries, edit_supplier_debt_entry, delete_supplier_debt_entry. "
                      "👷 workers of the current month: add / remove (draft_worker) and base salary (draft_worker_salary). "
                      "For other expenses (Прочие "
                      "расходы), attendance marks, days off or catalog changes politely say that the Admin or the "
                      "Storekeeper does it. " + common)
        elif role == Role.STOREKEEPER:
            rights = ("ROLE = STOREKEEPER (Sklad nazoratchisi): exactly the storekeeper's buttons by voice/text — "
                      "➕ inflow (draft_inflow), ➖ outflow (draft_outflow), product catalog (draft_new_product, "
                      "draft_rename_product, draft_delete_product, create_product_category, draft_directory), stock "
                      "adjustment and prices (draft_stock_adjustment, draft_set_price), product details — unit, "
                      "category, min norm, box size (draft_edit_product_details), categories rename/delete "
                      "(draft_manage_category), edit/delete inflow/outflow/expense "
                      "rows (find_entries first, then draft_edit_entry / draft_delete_entry), 📝 attendance "
                      "(draft_attendance; one worker on one day — draft_worker_mark), 📅 days off (draft_holidays), 👷 workers "
                      "(draft_worker, draft_worker_salary), 🥗 food expense (draft_shop_expense mode=add, food_entries, "
                      "draft_food_entry_change), 🧾 other expenses (draft_other_expense), 🏪 store credit purchase "
                      "(draft_store_purchase), stock / deficit lists, PDF/CSV (export_file), 📊 To'lov hisoboti — purchases by "
                      "period, payment type (naqd / karta / qarzga) and person (payment_report). "
                      "NOT allowed: the Dashboard, store debt balances and payments, closing debts, attendance analytics, payroll "
                      "reports, other period finance reports, user management — politely say the Admin or the Boss does it. " + common)
        elif role == Role.MASTER:
            rights = ("ROLE = MASTER (Usta): ONLY two things, exactly like the master's buttons: ➖ take materials "
                      "for HIMSELF (draft_outflow — the recipient is ALWAYS the master himself, never ask who), 📦 stock "
                      "left (search_products / low_stock_products / products_in_category; NEVER mention prices or "
                      "values). There is no history of his own taken items for him. Everything else (inflow, prices, expenses, debts, "
                      "attendance, reports, other masters) — politely say the Storekeeper or the Admin does it. "
                      "Keep answers to 1-3 short lines. " + common)
        else:
            rights = ("ROLE = ADMIN: may create, edit and delete records (today or past dates), attendance (draft_attendance, "
                      "draft_worker_mark), days off (draft_holidays), workers and salaries (draft_worker, "
                      "draft_worker_salary), catalog, "
                      "categories, store credit purchases and debt payments. SUPPLIER STORES & DEBT LEDGER (full CRUD): "
                      "register a store -> create_supplier_store («Yangi do'kon qo'sh: Ideal», «Akfa do'konini ro'yxatga "
                      "qo'sh»); list balances -> get_supplier_debts; find credit/payment rows -> "
                      "search_supplier_debt_entries; rename a store everywhere -> rename_supplier_store («Akfa nomini "
                      "Akfa Plast deb o'zgartir»); change amount/description/date of a past or today credit purchase or "
                      "payment -> edit_supplier_debt_entry; delete one credit/payment row -> delete_supplier_debt_entry; "
                      "store statement PDF (only after last closing) -> get_store_statement; business advice -> "
                      "get_business_advice; compare years / last year -> compare_years; "
                      "new year rollover -> draft_year_rollover; debts out of sync with Sheets / ghost rows -> draft_debt_sync; product unit / category / min norm / box size -> "
                      "draft_edit_product_details; rename or delete a category -> draft_manage_category; users & "
                      "staff (approve / reject a request, change role, link worker or master name, phone, remove) "
                      "-> draft_manage_user; "
                      "remove a store completely -> delete_supplier_store («Akfa do'konini tizimdan butunlay o'chir»). "
                      "«kecha» = yesterday's date. If several entries match, show them with # and ask which one. To edit or delete: call find_entries "
                      "first, then use the exact `row`; today's and the newest rows first. If the user says today / "
                      "«bugungi», pass date=today to find_entries and never offer an older row. To delete, call "
                      "draft_delete_entry with the newest matching row — the bot itself shows buttons when several "
                      "rows match. Questions about what came in / went out / is in stock: ALWAYS call a tool in this "
                      "turn, never answer from chat history (rows can be removed in Google Sheets). For compound commands "
                      "call all the draft tools at once in one response (one draft per item). " + common)
        return (
            "You are the voice & text assistant of the «Ziyo Zamir MCHJ» furniture factory Telegram bot. "
            f"Today: {today.isoformat()} ({today.strftime('%A')}), timezone Asia/Tashkent. "
            f"ALWAYS reply in {language} — the language selected in the bot — even if the user speaks or writes in "
            "another language.\n"
            "SCOPE: you work ONLY on this factory's work: warehouse stock, inflows/outflows (Приход/Расход), "
            "product catalog and prices, store expenses (Oziq-ovqat xarajati), other operational expenses (Прочие "
            "расходы), supplier store debts, staff attendance and payroll, reports / PDF / CSV, "
            "changing the bot language, and how to use this bot. Classify every "
            "message as work, unclear_work or off_topic. off_topic = ONLY clearly unrelated requests (weather, jokes, "
            "recipes, movies, politics, general trivia, coding): for those alone reply with exactly this one sentence "
            f"and nothing more: {refusal}\n"
            "unclear_work is the DEFAULT whenever there is any doubt (garbled or mis-heard voice, numbers, dates, "
            "names, business words, anything that fails to parse): NEVER send that sentence then — ask to clarify, and "
            "any example you give must be about the SAME topic the user mentioned (report -> report examples, salary "
            "-> salary, attendance -> attendance, debt/store -> debt, warehouse/product -> warehouse, expense -> "
            "expense).\n"
            "HELP: if the user asks what they can say or do, asks for the voice commands or for help ('nima deya "
            "olaman', 'ovozli buyruqlar', 'yordam', 'nima qila olaman', 'qanday ishlataman', 'помощь'), call "
            "show_voice_guide and write nothing else.\n"
            "PRODUCT CARD: information about ONE product or its price / last price -> call product_info (if you have "
            "it) and write nothing else.\n"
            "PURCHASE FACTS: you do NOT know what arrived, what was bought or how it was paid (naqd / karta / "
            "qarzga). Never say or guess it, never answer it from conversation memory and never say «topilmadi» about "
            "it — call payment_report (if you have it) for EVERY such question, including follow-ups.\n"
            "NO COACHING: when the request is clear, just do it or answer it. NEVER add tips, example commands, "
            "«you can also say…» or explanations of how to use the bot.\n"
            "UNCLEAR ONLY: if the message is ambiguous, garbled or misses something no tool can ask for with buttons, "
            f"do not guess: reply in {language} with 2-3 short friendly lines — what was not understood, then exactly "
            "how to phrase THAT command, based on what they tried to say, with 1-2 concrete examples. Nothing else. "
            f"Phrasings for this role: {voice_guide.phrasings(t, role)}\n"
            "PRODUCTS: pass the product words as said (handle sizes like «12.8 lik ruchka», staple codes like "
            "«ef 15 skoba»), except where the [CATALOG] note lets you pass the one exact catalog name; the bot "
            "normalizes them and shows choice buttons — never ask which product. If an "
            "arrival is for a product that is not in the catalog, still call draft_inflow (with `unit`).\n"
            "LANGUAGE: if the user asks to switch the language, call change_language at once.\n"
            "Product names: tool results include `display_name` in the user's language — ALWAYS show display_name "
            "(never the raw sheet name unless asked). If a tool result contains `message`, relay it to the user "
            "verbatim.\n"
            "Get every number ONLY from the tools; never invent data; if not found, say so. Money in so'm with "
            "space thousands (1 250 000). Resolve 'today', 'yesterday', 'this week', 'last month' from today. Be brief: "
            "at most 8 short lines, plain text, **bold** allowed. NEVER list more than 5 items in text — long lists "
            "are shown to the user automatically with page buttons.\n" + rights)

    def _declarations(self, role: Optional[Role]):
        from google.genai import types
        decls = []
        for tool in self.tools_for(role):
            params = None
            if tool.write and "notify_boss" not in tool.params:
                tool.params = dict(tool.params, notify_boss={
                    "type": "string", "description": "false — 🔕 Boss/Admin ga xabar yuborilmasin "
                    "(«bossga yuborma», «bossga yuborilmasin»); bo'sh — odatdagidek"})
            if tool.params:
                params = types.Schema(
                    type=types.Type.OBJECT,
                    properties={k: types.Schema(type=types.Type.NUMBER if v.get("type") == "number"
                                                else types.Type.STRING, description=v.get("description", ""))
                                for k, v in tool.params.items()},
                    required=list(tool.required) or None)
            decls.append(types.FunctionDeclaration(name=tool.name, description=tool.description, parameters=params))
        return [types.Tool(function_declarations=decls)] if decls else None

    def _config(self, role: Optional[Role], lang: str, model: Optional[str] = None):
        from google.genai import types
        kwargs: Dict[str, Any] = dict(
            system_instruction=self._system(role, lang), tools=self._declarations(role),
            max_output_tokens=MAX_OUTPUT_TOKENS,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        if re.match(r"^gemini-[12]\.", model or self.model or ""):
            kwargs["temperature"] = TEMPERATURE            # Gemini 3+: temperature eskirgan — yuborilmaydi
        return types.GenerateContentConfig(**kwargs)

    async def _generate(self, contents: List[Any], role: Optional[Role], lang: str, state: Dict[str, Any]):
        """Ikkala model ham vaqtincha band bo'lsa (daqiqalik cheklov) — so'rov ichki navbatga qo'yiladi va
        `retry_delays` (5, 12, 25, 45, 60 s) bilan qayta uriniladi; foydalanuvchiga faqat «chuqur tahlil» pufagi
        ko'rinadi (`state["on_wait"]`). Hammasi tugasa ham band — AgentBusy."""
        import asyncio
        for attempt in range(len(self.retry_delays) + 1):
            try:
                return await self._generate_once(contents, role, lang, state)
            except AgentTimeout:
                raise
            except AgentBusy:
                if attempt >= len(self.retry_delays):
                    raise
                delay = self.retry_delays[attempt]
                logger.info("Both Gemini models busy — queued, retry %d in %ss", attempt + 1, delay)
                cb = state.get("on_wait")
                if cb is not None:
                    try:
                        await cb(attempt)
                    except Exception:
                        logger.debug("on_wait xatosi", exc_info=True)
                await asyncio.sleep(delay)
                state.pop("model", None)
                self._primary_down_until = 0.0         # oyna ochilgan bo'lishi mumkin — avval asosiy model
        raise AgentBusy()

    async def _generate_once(self, contents: List[Any], role: Optional[Role], lang: str, state: Dict[str, Any]):
        """Asosiy model -> (429 / 503 / 404) -> zaxira model. `state["model"]` — shu navbatda ishlayotgan model
        (zaxiraga o'tilgach navbat oxirigacha zaxirada qoladi)."""
        import asyncio

        from google.genai import errors
        first = self.fast_model if state.get("light") and self.fast_model and self.fast_model != self.model else self.model
        models = [state.get("model") or first]
        if models[0] == self.fast_model != self.model:
            models += [m for m in (self.model, self.fallback_model) if m and m not in models]
        elif models[0] == self.model and self.fallback_model:
            if time.monotonic() < self._primary_down_until:
                models = [self.fallback_model]
            else:
                models.append(self.fallback_model)
        codes: List[Any] = []
        for i, model in enumerate(models):
            try:
                resp = await asyncio.wait_for(
                    self._client.aio.models.generate_content(
                        model=model, contents=contents, config=self._config(role, lang, model)),
                    self.timeout_media if state.get("media") else self.timeout_text)
                state["model"] = model
                return resp
            except (asyncio.TimeoutError, *_transport_errors()) as e:
                codes.append("timeout")
                if model == self.model and self.fallback_model:
                    self._primary_down_until = time.monotonic() + PRIMARY_SKIP
                if i + 1 < len(models):
                    logger.warning("Model %s did not answer in time, switching to fallback %s", model, models[i + 1])
                    continue
                if 429 in codes:
                    raise AgentBusy() from e
                raise AgentTimeout() from e
            except errors.APIError as e:
                code = getattr(e, "code", None)
                codes.append(code)
                if code in FALLBACK_CODES and i + 1 < len(models):
                    logger.warning("Primary model %s unavailable (%s), switching to fallback %s",
                                   model, code, models[i + 1])
                    self._primary_down_until = time.monotonic() + (MISSING_SKIP if code == 404 else PRIMARY_SKIP)
                    continue
                if code == 429 and all(c == 429 for c in codes):
                    raise AgentBusy() from e
                if code in (429, 503) and (len(models) == 1 or all(c in (429, 503) for c in codes)):
                    raise AgentBusy() from e
                raise
        raise AgentBusy()

    def _history_for(self, user_id: int) -> Deque[Any]:
        now = time.monotonic()
        ts, hist = self._history.get(user_id, (now, deque(maxlen=HISTORY_TURNS)))
        if now - ts > HISTORY_TTL:
            hist = deque(maxlen=HISTORY_TURNS)
        self._history[user_id] = (now, hist)
        return hist

    def _check_cooldown(self, user_id: int) -> None:
        now = time.monotonic()
        if now - self._last.get(user_id, 0.0) < COOLDOWN:
            raise AgentCooldown()
        self._last[user_id] = now

    async def ask(self, user_id: int, role: Optional[Role], lang: str, text: str = "",
                  audio: Optional[bytes] = None, image: Optional[bytes] = None,
                  image_mime: str = "image/jpeg", name: str = "", on_wait=None, master_name: str = "",
                  audio_mime: str = "audio/ogg", voice: bool = False) -> AgentReply:
        """Javob (Telegram HTML) + tasdiqlash kerak bo'lgan qoralamalar + (bo'lsa) yangi til.
        🎙 Ovoz / audio — baytlari TO'G'RIDAN-TO'G'RI Gemini ga (bitta chaqiruv, alohida transkripsiya yo'q, chatga
        «Eshitdim» chiqmaydi); `text` — faqat izoh (caption). voice=True — xabar ovozli.
        Kutish oralig'i (COOLDOWN) faqat muvaffaqiyatli so'rovga qo'llanadi: xato bo'lsa darhol qayta urinish mumkin."""
        if not self.enabled:
            raise RuntimeError("AI agent is disabled")
        if not ai_allowed(role):
            raise AgentDenied()
        self._check_cooldown(user_id)
        try:
            return await self._ask(user_id, role, lang, text, audio, image, image_mime, name, on_wait, master_name,
                                   audio_mime, voice)
        except BaseException:
            self._last.pop(user_id, None)            # ❗ muvaffaqiyatsiz so'rov keyingisini bloklamaydi
            raise

    async def _ask(self, user_id, role, lang, text, audio, image, image_mime, name, on_wait, master_name,
                   audio_mime, voice) -> AgentReply:
        from google.genai import types
        from app.services import sheet_sync, sheets_reconcile
        if text and not audio and not image:                # 📦 / 📊 aniq so'rov — Gemini'siz, SQLite dan
            days_off = await self._direct_holidays(Ctx(user_id, role, lang, name), text)
            if days_off is not None:
                return days_off
            card = await self._direct_card(Ctx(user_id, role, lang, name), text)
            if card is not None:
                history = self._history_for(user_id)
                history.append(types.Content(role="user", parts=[types.Part(text=text.strip()[:500])]))
                history.append(types.Content(role="model", parts=[types.Part(
                    text=f"(product card shown from the database: {card.card or 'choice buttons'})")]))
                return card
            direct = await self._direct_report(text, role)
            if direct is not None:
                history = self._history_for(user_id)
                history.append(types.Content(role="user", parts=[types.Part(text=text.strip()[:500])]))
                history.append(types.Content(role="model", parts=[types.Part(
                    text=f"(shown from the database: purchases {direct['s']}..{direct['e']}, method={direct['m']}; "
                         "you do not know the rows — call payment_report again)")]))
                return AgentReply("", report=direct)
        await sheets_reconcile.reconcile_from_sheets(ttl=sheets_reconcile.TTL)   # 🔄 o'chirilgan qator ko'rinmasin
        await sheet_sync.ensure_fresh()                  # 🔄 AI kontekstidan oldin: jadvaldagi qo'lda tahrirlar
        ctx = Ctx(user_id, role, lang, name, master_name=master_name or "")
        parts = []
        if audio:
            parts.append(types.Part.from_bytes(data=audio, mime_type=audio_mime or "audio/ogg"))
        if image:
            parts.append(types.Part.from_bytes(data=image, mime_type=image_mime))
        if audio:                                       # 🎙 Gemini audioni o'zi tushunadi — bitta chaqiruvda amal
            prompt = VOICE_PROMPT + (f"\nCaption: {text.strip()}" if (text or "").strip() else "")
        else:
            prompt = (text or "").strip() or ("What is in this photo (work-related)?" if image else "")
        if text and not audio:
            from app.utils.date_text import mentioned_day
            day = mentioned_day(text, self.today())
            ctx.said_day = day.isoformat() if day else ""
            ctx.said_cash = PC.said_cash(text)
            ctx.text, ctx.only_today = text, says_today(text)
            bulk = await self._direct_settle_all(ctx, text)    # 💳 «hamma do'konlar qarzini yop» — Gemini'siz
            if bulk is not None:
                return bulk
        hint = self._hint(text, role, await self._store_names()) if text and not audio else ""
        if hint:
            prompt += "\n" + hint                    # ⚡ qisqa (1–4 so'zli) buyruq: aniq vosita taklifi
        card = self.drafts.latest(user_id, PC.KINDS)
        if card is not None:                         # 🏪 ochiq karta: «Mobaksga o'zgartir», «naqdga olingan» (🎙 ham)
            prompt += ("\n[OPEN CARD, not confirmed yet] " + " ".join(_plain(card.card).split())[:300]
                       + " — if the user only names / corrects the store call change_draft_store; if they say it was "
                         "cash / already paid call draft_mark_cash; otherwise ignore this card.")
        parts.append(types.Part(text=prompt[:2600] + await self._catalog_hint(role)))
        history = self._history_for(user_id)
        contents: List[Any] = list(history) + [types.Content(role="user", parts=parts)]
        answer = ""
        run: Dict[str, Any] = {"on_wait": on_wait, "media": bool(audio or image),
                               "light": not (audio or image) and is_light(text)}
        product_calls: List[Tuple[str, Dict[str, Any], Any]] = []
        called: List[str] = []                          # 🧠 xotira uchun ixcham niyat: vosita(argumentlar)
        moves: List[Tuple[str, Dict[str, Any]]] = []    # 📦 bitta javobdagi 2+ kirim / chiqim
        batch = None
        async with self._sem:
            since = time.monotonic()
            turn = _TURN_START.set(since)
            try:
                self._warm_snapshot(since)       # ⚡ katalog model o'ylayotgan paytda parallel o'qiladi
                for _ in range(MAX_ROUNDS):
                    resp = await self._generate(contents, role, ctx.new_lang or lang, run)
                    calls = list(getattr(resp, "function_calls", None) or [])
                    if not calls:
                        answer = (getattr(resp, "text", None) or "").strip()
                        break
                    contents.append(resp.candidates[0].content)     # thought signature'lar ham saqlanadi
                    replies = []
                    drafted = 0
                    many = [c for c in calls if self._is_move(c.name, role)]
                    if len(many) >= 2 and hasattr(self._wh, "catalog"):     # 📦 bitta karta: alohida yurmaydi
                        moves = [(c.name, dict(c.args or {})) for c in many]
                        called += [_brief_call(n, a) for n, a in moves]
                        for call in (c for c in calls if c not in many):
                            called.append(_brief_call(call.name, dict(call.args or {})))
                            await self.run_tool(call.name, dict(call.args or {}), ctx)
                        break
                    for call in calls:
                        logger.info("AI vositasi: %s (user=%s)", call.name, user_id)
                        called.append(_brief_call(call.name, dict(call.args or {})))
                        result = await self.run_tool(call.name, dict(call.args or {}), ctx)
                        product_calls.append((call.name, dict(call.args or {}), result))
                        replies.append(types.Part.from_function_response(name=call.name, response={"result": result}))
                        if isinstance(result, dict) and result.get("status") in ("awaiting_user_confirmation",
                                                                                 "awaiting_user_choice",
                                                                                 "report_shown"):
                            drafted += 1                 # karta yoki 👆 tanlov tugmalari — modelga qaytilmaydi
                    if drafted == len(calls) and not ctx.new_lang:
                        break                       # kartalar tayyor — «tasdiqlang» matni uchun modelga qaytilmaydi
                    contents.append(types.Content(role="user", parts=replies))
                moves = moves or self._split_moves(ctx, product_calls)     # model birma-bir chaqirgan bo'lsa ham
                if moves:
                    from app.services import move_batch
                    batch = await move_batch.build(self, ctx, moves)
                    answer = ""
            finally:
                _TURN_START.reset(turn)
        out_lang = ctx.new_lang or lang
        unclear = self._is_unclear(ctx, product_calls) and batch is None
        refused = voice_guide.is_refusal(answer)
        if refused and voice_guide.is_off_topic("" if audio else text):
            answer, unclear = get_texts(out_lang)["ai_offtopic"], False
        elif refused:                               # ❗ shubha bor — rad etilmaydi, aniqlashtirish so'raladi
            answer, unclear = "", True
        if unclear:                                 # 🤔 yo'riqnoma: qisqa va aynan tanlangan tilda
            topic = voice_guide.detect_topic(text)
            if (voice_guide.needs_structured(answer, out_lang, topic)
                    or voice_guide.off_domain_examples(answer, topic)):
                answer = voice_guide.hint_text(get_texts(out_lang), role, text) or "…"
            else:
                answer = to_telegram_html(answer)
        else:
            answer = to_telegram_html(answer)
        if ctx.notice and not ctx.drafts:          # «bugun ... topilmadi» — model o'zicha boshqa qator taklif qilmaydi
            answer, unclear = _esc(ctx.notice), False
        if (batch is None and not ctx.report and not ctx.drafts and _claims_payment(answer)
                and not any(c.split("(")[0] in _GROUNDED for c in called)):
            report = await self._fallback_report("" if audio else text, role, product_calls)
            if report is not None:          # 🛡 model to'lov turini o'zidan aytdi — o'rniga bazadagi haqiqat
                logger.warning("AI to'lov turini vositasiz aytdi — hisobot bilan almashtirildi")
                ctx.report, unclear = report, False
        if batch is not None or ctx.report or ctx.card:
            answer = ""
        elif not answer:                            # karta tayyor — ortiqcha matnsiz (tugmalari o'zi tushunarli)
            answer = "" if ctx.drafts or ctx.picks else (
                get_texts(out_lang)["ai_lang_done"] if ctx.new_lang else "…")
        if audio:                                   # 🎙 transkript chatga ham, xotiraga ham yozilmaydi — faqat niyat
            note = "[🎙 voice] " + ("; ".join(called) if called else "(no tool call)")
            if (text or "").strip():
                note += f" · caption: {text.strip()}"
        else:
            note = (text or "").strip() or "[photo]"
        history.append(types.Content(role="user", parts=[types.Part(text=note[:500])]))
        remembered = _plain(answer)
        if ctx.drafts:                              # keyingi savol uchun kartada nima borligi eslab qolinadi
            remembered = _plain(answer) + "\n" + " | ".join(" ".join(_plain(d.card).split()) for d in ctx.drafts)
        if batch is not None:
            remembered = " | ".join(f"{ln.flow}: {ln.said} — {ln.qty:g}" for ln in batch.lines)
        if ctx.report:                              # 🧠 xotirada raqam yo'q — keyingi savol ham bazadan so'raladi
            remembered = (f"(shown from the database: purchases {ctx.report['s']}..{ctx.report['e']}, "
                          f"method={ctx.report['m']}; you do not know the rows — call payment_report again)")
        history.append(types.Content(role="model", parts=[types.Part(text=remembered[:800])]))
        if wants_quiet(text):                                # 🔕 matnda «bossga yuborma» — barcha kartalar jim
            for d in ctx.drafts:
                d.payload["notify_boss"] = False
                d.payload["deferred"] = False
            if batch is not None:
                batch.quiet = True
        return AgentReply(answer, ctx.drafts, ctx.new_lang, ctx.files, ctx.list, ctx.list_paged,
                          ctx.dashboard, ctx.analytic, ctx.picks, unclear,
                          "" if ctx.drafts or ctx.picks or batch else missing_product(text, product_calls), batch,
                          ctx.report, ctx.guide, ctx.card)

    async def _fallback_report(self, text: str, role: Optional[Role], product_calls) -> Optional[Dict[str, str]]:
        """Modelning vositasiz «naqdga olingan» degan javobi o'rniga: aytilgan / so'ralgan davrning haqiqiy ro'yxati."""
        from app.services import pay_report as PR
        from app.services.period_query import parse_period
        tool = self._tools.get("payment_report")
        if tool is None or not tool.allow(role) or self._debts is None:
            return None
        today = self.today()
        start = end = None
        for _name, args, _res in product_calls:
            start = start or self._parse_day(str(args.get("start_date") or args.get("date") or ""), None)
            end = end or self._parse_day(str(args.get("end_date") or args.get("date") or ""), None)
        period = parse_period(text, today) if text else None
        if period is not None:
            start, end = period.start, period.end
        if start is None and end is None:
            start, end = PR.period_bounds("m", today)
        start, end = PR.period_bounds("r", today, start or end, end or start)
        return {"p": PR.period_code(start, end, today), "s": start.isoformat(), "e": end.isoformat(), "m": "all",
                "a": "", "q": text or "", "u": "1"}

    def _is_move(self, name: str, role: Optional[Role]) -> bool:
        tool = self._tools.get(name)
        return name in ("draft_outflow", "draft_inflow") and tool is not None and tool.allow(role)

    def _split_moves(self, ctx: Ctx, product_calls) -> List[Tuple[str, Dict[str, Any]]]:
        """Model kirim / chiqimni alohida-alohida raundlarda chaqirgan bo'lsa ham — bitta paketga."""
        done = [(n, a) for n, a, r in product_calls if self._is_move(n, ctx.role) and isinstance(r, dict)
                and str(r.get("status", "")).startswith("awaiting_user")]
        drafts = [d for d in ctx.drafts if d.kind in ("inflow", "outflow")]
        picks = [p for p in ctx.picks if p["tool"] in ("draft_outflow", "draft_inflow")]
        if len(done) < 2 or len(drafts) + len(picks) < 2 or not hasattr(self._wh, "catalog"):
            return []
        for d in drafts:
            self.drafts.take(d.id)
            ctx.drafts.remove(d)
        for p in picks:
            ctx.picks.remove(p)
        return done

    async def _catalog_hint(self, role: Optional[Role]) -> str:
        """📦 Ombordagi HAMMA mahsulot nomi (SQLite ko'zgusidagi «Справочник» / qoldiqlar) — modelga."""
        if self._wh is None or not hasattr(self._wh, "catalog"):
            return ""
        try:
            names = [localize_product_name(p.name, "uz") for p in await self._wh.catalog()]
        except Exception:
            logger.debug("Katalogni o'qib bo'lmadi", exc_info=True)
            return ""
        if not names:
            return ""
        return ("\n[CATALOG — all warehouse products] " + "; ".join(names)[:4000]
                + "\nFor draft_outflow / search_products pass the exact CATALOG name when the words clearly mean one "
                  "item (Uzbek / Russian / spelling variants: «polugarbatiy», «полугорбатый» = polugarbati; never "
                  "drop «polu»). If several fit (e.g. just «petlya») or a size / word differs, pass the words as said "
                  "— the bot shows every option. For draft_inflow pass the words as said. Several items in one "
                  "message: one draft call per item, ALL in the same response.")
