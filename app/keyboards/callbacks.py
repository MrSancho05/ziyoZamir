from aiogram.filters.callback_data import CallbackData


class LangCb(CallbackData, prefix="lang"):
    code: str


class ProductCb(CallbackData, prefix="prod"):
    kind: str  # "menu" (Barcha / Tanqis tanlash) | "all" (barcha mahsulotlar) | "def" (tanqis mahsulotlar)


class PageCb(CallbackData, prefix="page"):
    page: int
    kind: str = "def"  # "all" | "def"


class MenuCb(CallbackData, prefix="menu"):
    action: str  # "download" | "back" | "noop"
    kind: str = "def"  # "all" | "def"


class DownloadCb(CallbackData, prefix="dl"):
    fmt: str  # "pdf" | "csv"
    kind: str = "def"  # "all" | "def"


class AccessCb(CallbackData, prefix="acc"):
    action: str  # list | open | approve | reject | set | del | delok
    uid: int = 0
    role: str = ""


class AttCb(CallbackData, prefix="att"):
    action: str  # t (toggle) | all | send | cancel | open | past | cal | day | menu | noop
    idx: int = 0


class ViewCb(CallbackData, prefix="view"):
    action: str  # today | week | month


class InspectCb(CallbackData, prefix="ins"):
    """Boss/Admin tahlili (davomat va do'kon xarajati): davr tanlash va "Batafsil" <-> "Qisqacha"."""
    kind: str          # att (davomat) | shop (do'kon xarajati)
    action: str        # menu (davr menyusi) | tf (davr tanlandi) | go (mavsum tanlandi) | tog (Batafsil <-> Qisqacha)
    tf: str = ""       # d (kunlik) | w (haftalik) | m (oylik) | s (mavsumiy) | y (yillik)
    season: int = 0    # 0 qish | 1 bahor | 2 yoz | 3 kuz (faqat tf == "s")
    mode: str = "b"    # tog: ko'rsatiladigan ko'rinish: b (qisqacha) | d (batafsil)
    ymd: int = 0       # tahlil olingan sana (YYYYMMDD): tugma keyin bosilsa ham davr o'zgarmasligi uchun


class ShopCb(CallbackData, prefix="shop"):
    action: str  # menu | open | past | cal | day | send | edit | adjmenu | adj | cancel | noop
    idx: int = 0


class MyCb(CallbackData, prefix="my"):
    action: str  # this | prev


class WhCb(CallbackData, prefix="wh"):
    """Sklad (Kirim / Chiqim / Mahsulotlar). i — ro'yxatdagi tartib raqami (holatda saqlangan ro'yxat bo'yicha)."""
    a: str          # amal: cat | cats | pg | p | new | mode | lp | who | whonew | skip | more | rm | dl | cart | save
                    #       cancel | pm | ncat | unit | pk1 | mn0 | ok | noop
    i: int = 0
    k: str = ""


class RepCb(CallbackData, prefix="rp"):
    """Boss/Admin hisobotlari: bitta xabarni joyida tahrirlash (Batafsil / Qisqacha / bo'limlar)."""
    k: str          # w (haftalik yig'ma) | m (oylik yig'ma) | fd (kunlik kirim/chiqim)
    p: str          # davr kaliti (masalan 2026-11-28)
    s: str = "brief"   # brief | detail | shop | wh | att


class DmCb(CallbackData, prefix="dg"):
    """💳 Qarz / 🏪 do'kon boshqaruvi (tugmalar): a — amal, i — do'kon indeksi, p — sahifa, e — yozuv id."""
    a: str
    i: int = -1
    p: int = 0
    e: int = 0


class AiCb(CallbackData, prefix="ai"):
    """🤖 AI qoralamasini tasdiqlash: a = ok | no | nb | td | cs (💵 naqd / 💳 qarz) | st (🏪 do'kon), d = draft_id;
    a = ch — «💵 Naqd edi» (yozilgandan keyin), d = qarz yozuvi raqami."""
    a: str
    d: str


class AiStCb(CallbackData, prefix="as"):
    """🏪 Kartadagi do'konni tanlash: d = draft_id, i — tugma tartib raqami (-1 — kartaga qaytish)."""
    d: str
    i: int


class AiPayCb(CallbackData, prefix="kp"):
    """💳 Qarzga / ✅ To'langan bosqichlari. d — draft_id (b=1 — paket id), i — tugma tartib raqami."""
    a: str
    d: str
    i: int = 0
    b: int = 0


class RpCb(CallbackData, prefix="pyr"):
    """📊 To'lov hisoboti: a = v (sahifa) | f (filtr) | fd | fm | fa | q | r | ok | x (orqaga) | n | pdf;
    p — davr kodi, m — to'lov turi, k — shaxs kaliti, s / e — oraliq (date.toordinal), h — qo'shimcha filtr
    kaliti (mahsulot, do'kon ...), g — sahifa."""
    a: str
    p: str = "m"
    m: str = "all"
    k: str = ""
    s: int = 0
    e: int = 0
    h: str = ""
    g: int = 0


class TpCb(CallbackData, prefix="tp"):
    """📑 Uzun javob sahifalari: k — sahifalar kaliti, p — sahifa."""
    k: str
    p: int = 0


class RowCb(CallbackData, prefix="rw"):
    """🗑 Bir nechta mos yozuvdan bittasini tanlash (qoralama id, tanlov raqami)."""
    d: str
    i: int


class MvCb(CallbackData, prefix="mv"):     # 📦 bitta xabardagi bir nechta mahsulot — bitta karta
    b: str
    a: str
    i: int = 0


class AiBatchCb(CallbackData, prefix="ab"):
    """📦 Bir ovozli xabardagi bir nechta karta: a = ok (✅ Hammasini tasdiqlash) | no (❌ Hammasini bekor), b = id."""
    a: str
    b: str


class AiPickCb(CallbackData, prefix="ak"):   # ❗ "ap" — AiPg (ro'yxat sahifalari) bilan to'qnashardi
    """👆 1 bosishli tanlov (masalan, oluvchi usta): k = tanlov kaliti, i = variant indeksi."""
    k: str
    i: int


class WkCb(CallbackData, prefix="wk"):
    """👷 Ishchilar: i — ishchining jadvaldagi QATOR raqami (ism emas), sana (YYYYMMDD) yoki ro'yxat indeksi.
    a = add | same | force | def | ok | rm | rmpick | rmok | sal | salp | mk | mkp | mkd | mkon | mkoff |
    hol | holadd | holx | menu | cancel."""
    a: str
    i: int = 0


class HiCb(CallbackData, prefix="hi"):
    """🗂 Yozuvlarni tahrirlash (menyu): a = menu | kind | row | ed | del, k = in | out | other | shop / maydon."""
    a: str
    k: str = ""
    i: int = 0


class AiPg(CallbackData, prefix="ap"):
    """📄 AI ro'yxati: a = pg | more | pdf | csv | noop, p = sahifa (0 dan), k = ro'yxat kaliti (bo'sh — oxirgisi).
    Faqat o'qish: bir martalik tasdiqlash (qoralama) bilan hech qanday aloqasi yo'q, muddati tugamaydi."""
    a: str
    p: int = 0
    k: str = ""


class VgCb(CallbackData, prefix="vg"):
    """🎤 Ovozli buyruqlar: c = bo'lim (wh | debt | wk | rep | ops), bo'sh — bosh karta."""
    c: str = ""


class LnCb(CallbackData, prefix="ln"):
    """🔗 Foydalanuvchini usta / ishchi ismiga bog'lash. a = ls (ro'yxat) | set | new | same | force | def | x;
    k = m (Мастера) | w (yo'qlama jadvali); p — sahifa; r — ishchining jadvaldagi QATORI; h — ism nazorat kodi."""
    a: str
    uid: int = 0
    k: str = "m"
    p: int = 0
    r: int = 0
    h: str = ""


class SmCb(CallbackData, prefix="sm"):
    """⚙️ Tanqislarni boshqarish: a = list | hid | item | s7 | s30 | mute | norm | on | close;
    k — mahsulot kalitining qisqa xeshi, i — sahifa."""
    a: str
    k: str = ""
    i: int = 0


class SyCb(CallbackData, prefix="sy"):
    """🔄 Sinxron holati (Admin): a = view | retry."""
    a: str


class CkCb(CallbackData, prefix="ck"):
    """🕕 Kechki savol (18:00): a = none — «Bugun yo'q»."""
    a: str


class HubCb(CallbackData, prefix="hb"):
    """🧸 Bo'limlar (hub): h = bo'lim (wh | fin | wk | mng | stock | help | me | info) — ochiladi;
    h = "do" | "go" — `a` amali bajariladi (go — yangi xabarda); h = "up" — `a` amali turgan bo'limga ⬅️ qaytiladi."""
    h: str
    a: str = ""
