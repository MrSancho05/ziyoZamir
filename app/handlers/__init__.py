from aiogram import Router

from app.handlers import (
    menus,
    move_batch,
    admin,
    ai_confirm,
    ai_lists,
    attendance,
    analytics,
    debt_manage,
    deficit,
    download,
    fallback,
    history,
    hubs,
    language,
    linking,
    master,
    my_attendance,
    other_expenses,
    pay_report,
    profile,
    quick,
    reports,
    roles,
    shop,
    start,
    stock_manage,
    voice,
    warehouse,
    workers,
)

router = Router(name="root")
router.include_routers(
    voice.router,       # 🎙 ovoz / audio — har qanday holatda AI agentga (FSM bekor qilinadi)
    hubs.router,        # 🧸 bo'limlar (usta / fallback dan oldin)
    quick.router,       # ↩️ Undo, 🕕 kechki savol, 🔄 sinxron holati
    roles.router,       # ❓ Yordam
    workers.router,     # 👷 Ishchilar: qo'shish / o'chirish (Boss, Admin, Sklad) — joriy oy bloki
    linking.router,     # 🔗 Usta / Ishchini jadvaldagi ismga bog'lash + ➕ yaratish (Admin)
    profile.router,     # 📱 telefonni tasdiqlash (request_contact) / Admin: telefonni tahrirlash
    stock_manage.router,  # ⚙️ Tanqislarni boshqarish (Skladchi, Admin, Boss)
    master.router,      # 🧰 Usta: faqat 3 tugma va o'z chiqimi (boshqa bo'limlardan OLDIN)
    debt_manage.router,   # 🏪 / 💳 tugmali CRUD (Boss, Admin) — AI siz
    pay_report.router,    # 📊 To'lov hisoboti (Skladchi va AI orqali)
    menus.router,       # 🧸 ⚙️ Qo'shimcha / 🛠 Boshqaruv / 📈 / 💳 / 📊 / 💰 / 📅
    reports.router,     # Boss/Admin hisobotlari: Batafsil <-> Qisqacha (joyida tahrirlash)
    warehouse.router,
    other_expenses.router,   # 🧾 Boshqa xarajatlar (sklad + admin)   # Kirim / Chiqim / Mahsulotlar (admin + sklad); ochiq jarayonni menyu/buyruqda yopadi
    start.router,
    language.router,
    admin.router,
    attendance.router,
    analytics.router,
    shop.router,
    my_attendance.router,
    deficit.router,
    download.router,
    history.router,     # 🗂 Yozuvlarni tahrirlash / o'chirish (menyu)
    move_batch.router,  # 📦 bitta xabardagi 2+ mahsulot — bitta karta
    ai_confirm.router,  # ✍️ qoralamalar (AI va 🗂 menyu): ✅ Tasdiqlash / ❌ Bekor qilish
    ai_lists.router,    # 📄 AI ro'yxatlari: sahifalash, PDF / CSV, 📄 Batafsil
    fallback.router,  # doim eng oxirida
)
