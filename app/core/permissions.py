from enum import Enum


class Role(str, Enum):
    ADMIN = "admin"
    BOSS = "boss"
    STOREKEEPER = "storekeeper"
    MASTER = "master"            # 👷 Usta: faqat qoldiqlar va 📤 Chiqim
    WORKER = "worker"


class Permission(str, Enum):
    VIEW_DEFICIT = "view_deficit"
    DOWNLOAD_REPORTS = "download_reports"
    MANAGE_USERS = "manage_users"
    MARK_ATTENDANCE = "mark_attendance"
    VIEW_ATTENDANCE = "view_attendance"
    MARK_EXPENSES = "mark_expenses"
    VIEW_OWN_ATTENDANCE = "view_own_attendance"
    VIEW_EXPENSES = "view_expenses"
    VIEW_ANALYTICS = "view_analytics"         # 🔎 Davomat tahlili / 📈 Xarajat tahlili: FAQAT Boss
    MANAGE_WAREHOUSE = "manage_warehouse"     # Kirim / Chiqim / Mahsulotlar: FAQAT admin va sklad nazoratchisi
    MAKE_OUTFLOW = "make_outflow"             # 📤 Chiqim: admin, sklad nazoratchisi va usta
    USE_AI = "use_ai"                         # 🤖 AI yordamchi (matn / ovoz): admin, boss, sklad, usta — o'z ruxsatlari doirasida
    VIEW_DEBTS = "view_debts"                 # 💳 do'konlarga qarzlar: ko'rish
    MANAGE_DEBTS = "manage_debts"             # 💳 qarzni to'lash / yopish
    RECORD_OPS = "record_ops"                 # 📥 Kirim / 📤 Chiqim / 🏪 Do'kon qarzi yozish (Boss ham)
    MANAGE_WORKERS = "manage_workers"         # 👷 Ishchilar: yo'qlama jadvaliga qo'shish / o'chirish (Admin, Boss, Sklad)


# Rollar tartibi (ro'yxatlarda shu tartibda ko'rsatiladi)
ROLE_ORDER: tuple[Role, ...] = (Role.ADMIN, Role.BOSS, Role.STOREKEEPER, Role.MASTER, Role.WORKER)

# Yangi funksional qo'shilsa: Permission ga yangi qiymat qo'shing
# va kerakli rollarga shu yerda bering.
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ADMIN: frozenset({
        Permission.VIEW_DEFICIT,
        Permission.DOWNLOAD_REPORTS,
        Permission.MANAGE_USERS,
        Permission.MARK_ATTENDANCE,
        Permission.VIEW_ATTENDANCE,
        Permission.VIEW_EXPENSES,
        Permission.MARK_EXPENSES,
        Permission.MANAGE_WAREHOUSE,
        Permission.MAKE_OUTFLOW,
        Permission.USE_AI,
        Permission.VIEW_DEBTS,
        Permission.MANAGE_DEBTS,
        Permission.RECORD_OPS,
        Permission.MANAGE_WORKERS,
    }),
    # 👔 Boss: tahlil + 📥 Kirim, 📤 Chiqim, 🥗 Oziq-ovqat, 🏪 Do'kon qarzi, ✅ Qarz yopish (tugma va AI orqali)
    Role.BOSS: frozenset({
        Permission.VIEW_ANALYTICS,
        Permission.VIEW_DEFICIT,
        Permission.DOWNLOAD_REPORTS,
        Permission.VIEW_ATTENDANCE,
        Permission.VIEW_EXPENSES,
        Permission.USE_AI,
        Permission.VIEW_DEBTS,
        Permission.MANAGE_DEBTS,
        Permission.MARK_EXPENSES,
        Permission.MAKE_OUTFLOW,
        Permission.RECORD_OPS,
        Permission.MANAGE_WORKERS,
    }),
    Role.STOREKEEPER: frozenset({
        Permission.VIEW_DEFICIT,
        Permission.DOWNLOAD_REPORTS,
        Permission.MARK_ATTENDANCE,
        Permission.MARK_EXPENSES,
        Permission.MANAGE_WAREHOUSE,
        Permission.MAKE_OUTFLOW,
        Permission.RECORD_OPS,
        Permission.USE_AI,                    # 🤖 ovoz / matn — faqat sklad tugmalaridagi amallar
        Permission.MANAGE_WORKERS,
    }),
    # 👷 Usta: qoldiq va tanqislarni ko'radi (narxsiz), 📤 Chiqim qiladi. Kirim, narxlar, katalog, xarajatlar,
    # tahrirlash / o'chirish va Boss hisobotlari — YOPIQ
    Role.MASTER: frozenset({
        Permission.VIEW_DEFICIT,
        Permission.MAKE_OUTFLOW,
        Permission.USE_AI,                    # 🤖 ovoz / matn: 📤 o'zi uchun chiqim, 📦 qoldiq (narxsiz), 📋 o'z chiqimlari
    }),
    Role.WORKER: frozenset({
        Permission.VIEW_DEFICIT,
        Permission.VIEW_OWN_ATTENDANCE,
    }),
}


def has_permission(role: Role | None, permission: Permission) -> bool:
    return role is not None and permission in ROLE_PERMISSIONS.get(role, frozenset())
