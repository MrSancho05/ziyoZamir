from aiogram import Router

from app.handlers import (
    menus,
    admin,
    ai_confirm,
    ai_lists,
    attendance,
    analytics,
    deficit,
    download,
    fallback,
    history,
    language,
    master,
    money,
    my_attendance,
    other_expenses,
    profile,
    reports,
    roles,
    shop,
    start,
    top_products,
    warehouse,
)

router = Router(name="root")
router.include_routers(
    money.router,       # 💵 «000 qo'shilsinmi?» (barcha oqimlar uchun yagona)
    roles.router,       # 🎭 Rolni sinash / 🔙 Adminga qaytish / ❓ Yordam
    profile.router,     # 📱 telefonni tasdiqlash (request_contact) / Admin: telefonni tahrirlash
    master.router,      # 🧰 Usta: faqat 3 tugma va o'z chiqimi (boshqa bo'limlardan OLDIN)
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
    top_products.router,
    deficit.router,
    download.router,
    history.router,     # 🗂 Yozuvlarni tahrirlash / o'chirish (menyu)
    ai_confirm.router,  # ✍️ qoralamalar (AI va 🗂 menyu): ✅ Tasdiqlash / ❌ Bekor qilish
    ai_lists.router,    # 📄 AI ro'yxatlari: sahifalash, PDF / CSV, 📄 Batafsil
    fallback.router,  # doim eng oxirida
)
