"""docs/AI_VOICE_GUIDE_UZ.md ni botdagi 🎤 kartalardan yig'adi.

    python scripts/build_voice_doc.py

Amallar matni — app/locales/voice_cards.py, qaysi rol nimani ko'rishi — app/services/voice_guide.py (CARDS).
Bu yerda faqat umumiy bo'limlar. Hujjat qo'lda tahrirlanmaydi: test fayl shu skript natijasiga tengligini tekshiradi."""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.permissions import Role  # noqa: E402
from app.locales.texts import get_texts  # noqa: E402
from app.services import voice_guide as VG  # noqa: E402

DOC = ROOT / "docs" / "AI_VOICE_GUIDE_UZ.md"
ROLES = ((Role.ADMIN, "👤 Admin"), (Role.BOSS, "📈 Boss"), (Role.STOREKEEPER, "📦 Sklad nazoratchisi (Skladchi)"),
         (Role.MASTER, "🧰 Usta"))

INTRO = """# Ziyo Zamir — 🎤 Ovozli buyruqlar qo'llanmasi

> Bu fayl botdagi «🎤 Ovozli buyruqlar» bo'limi bilan bir xil. Qo'lda tahrirlanmaydi:
> matn `app/locales/voice_cards.py` da, fayl `python scripts/build_voice_doc.py` bilan yangilanadi.

## Kim ovoz bilan gapira oladi

| Rol | Ovozli buyruq | Qisqacha |
|---|---|---|
| Admin | ✅ | ombor, do'kon qarzlari, xarajat, yo'qlama, hisobot, foydalanuvchilar |
| Boss | ✅ | hisobotlar, do'kon qarzlari, ombor, xarajat, ishchilar (kirim / chiqim yozuvini tahrirlamaydi) |
| Sklad nazoratchisi | ✅ | kirim, chiqim, ombor, xarajat, yo'qlama, to'lov hisoboti (do'kon qarzini to'lamaydi) |
| Usta | ✅ | faqat o'z nomiga mol olish va qoldiq (narxsiz) |
| Ishchi | ❌ | ovozli buyruq yo'q — «👤 Davomat & Oylik» va «📋 Tarix / Ma'lumot» tugmalari |

AI yordamchi `GEMINI_API_KEY` bo'lsagina ishlaydi.

## Qanday gapiriladi

- **«🎤 Ovozli buyruqlar»** tugmasi, `/voice_help` yoki «Nima deya olaman?» — qo'llanma ochiladi.

- Bosh ekranda faqat bo'lim tugmalari bor. Har sahifada ko'pi bilan 3 ta namuna.

- Mikrofonni bosib gapiring yoki yozing. Uzatilgan ovoz va audio fayl ham ishlaydi.

- **Ovoz o'zi hech narsa yozmaydi.** Yozuv tugma bosilgandan keyin saqlanadi.

- Menyu ochiq bo'lsa, ovozli buyruq uni yopadi.

- Tillar: o'zbek (lotin), ўзбек (кирилл), русский.

- «450» — 450 so'm. Ming bo'lsa «450 ming» deng.

- Saqlangandan keyin 30 soniya ichida «↩️ Bekor qilish» mumkin.

## Bossga xabar

| Holat | Bossga qachon boradi |
|---|---|
| Ovoz / matn bilan **bitta** kirim, chiqim, xarajat yoki qarz | 20:00 kechki hisobotda |
| Kartada «🔔 Bossga yuborish» bosilsa | darhol |
| «Bossga yuborma» deyilsa | umuman bormaydi |
| Bir nechta chiqim bitta karta bilan | darhol, bitta xabar |
"""

TAIL = """## Texnik eslatmalar (Admin)

**Yil varaqlari.** «Приход», «Расход», «Остатки и Расходы», «Прочие расходы», «Долги магазинам», «Баланс магазинов»
har yil uchun alohida («Приход 2026» ...); «Справочник» umumiy. 1-yanvar 00:05 da Bossga yillik PDF boradi, yangi yil
varaqlari yaratiladi, eskilari yashiriladi (o'chirilmaydi). Yangi yilga faqat qoldig'i > 0 va narxi > 0 mollar o'tadi.

**Qarz sikllari.** Qisman to'lovda qator sariq («🟡 Частичная оплата»); qarz to'liq yopilsa sikl qatorlari yashil
(«✅ Закрыт»). Yopilgan qarzning to'lov yozuvi o'chirilsa yoki kamaytirilsa, sikl qayta ochiladi.

**Справочник ustunlari:** `Ед. изм. | Мастера | Ответственные | Наименование товара (RU) | Наименование (UZ Lotin) |
Наименование (UZ Кирилл) | Поставщики`.

**Sozlamalar (.env):**

| O'zgaruvchi | Standart | Izoh |
|---|---|---|
| `GEMINI_API_KEY` | — | https://aistudio.google.com/apikey (kalit bo'lmasa AI o'chiq) |
| `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash` | `GEMINI_MODEL` berilgan bo'lsa — o'sha |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Asosiy model 429 / 503 / 404 bersa — shu model |
| `UNDO_SECONDS` | `30` | «↩️ Bekor qilish» tugmasi muddati (10–60 soniya) |
"""


def _md(text: str) -> str:
    """Telegram HTML -> Markdown."""
    text = re.sub(r"</?b>", "**", text)
    text = re.sub(r"</?i>", "_", text)
    return html.unescape(text)


def build() -> str:
    t = get_texts("uz")
    out = [INTRO]
    for role, title in ROLES:
        out.append(f"## {title}\n")
        for cat in VG.categories(role):
            out.append(f"### {_md(t['vg_cat_' + cat])}\n")
            for page in range(VG.pages(role, cat)):
                for block in VG.category_text(t, role, cat, page).split("\n\n")[1:]:
                    out.append(_md(block).replace("\n", "  \n") + "\n")
    out.append(TAIL)
    return "\n".join(out)


if __name__ == "__main__":
    DOC.write_text(build(), encoding="utf-8")
    print(f"Yozildi: {DOC.relative_to(ROOT)}")
