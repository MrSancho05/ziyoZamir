import asyncio
import logging
from datetime import datetime

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.config import load_settings
from app.handlers import router
from app.middlewares.access import AccessMiddleware
from app.services import sheets_reconcile
from app.services.access import check_admins_reachable
from app.services import cache_bus, workdays
from app.services.ai_agent import AIAgent
from app.services.stock_alerts import DeficitTracker, StockAlerts
from app.services.supplier_debts import SupplierDebtService
from app.storage.audit import AuditLog
from app.services.attendance import AttendanceService
from app.services.flows import FlowsService
from app.services.jobs import OpsScheduler
from app.services.scheduler import ReportScheduler
from app.services.reports.pdf import register_fonts
from app.services.shop import ShopService
from app.services.sheets import SheetsClient
from app.services.other_expenses import OtherExpensesService
from app.services.warehouse import WarehouseService
from app.services.web_server import DashboardService, EntryService, WebServer, create_app, make_authorizer
from app.keyboards.webapp import set_webapp_url
from app.services.webapp_menu import watch_webapp_url
from app.storage.attendance_store import AttendanceStore
from app.storage.holidays import HolidayStore
from app.storage.suppressions import SuppressionStore
from app.storage.categories import CategoryStore
from app.storage.norms import NormMemory
from app.storage.tracking import ProductLog, UnpricedStore
from app.storage.database import Database
from app.storage.memory import UserStore
from app.storage.flows_store import FlowStore
from app.storage.pending import PendingReports
from app.storage.report_cache import ReportCache
from app.storage.report_log import ReportLog
from app.storage.users import UserRepository


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    settings = load_settings()
    register_fonts(settings.fonts_dir)

    db = Database(settings.db_path)
    repo = UserRepository(db)
    await repo.ensure_admins(settings.admin_ids)

    sheets = SheetsClient(settings)
    store = UserStore()
    attendance = AttendanceService(sheets, settings.attendance_tab_format, settings.deduct_excused,
                                   holidays=HolidayStore(db))
    workdays.install(attendance, settings.timezone)        # 📅 dam kuni: fon xabarlari yuborilmaydi
    deferred: set = set()                                  # ish kunigacha kutayotgan xabarlar
    report_log = ReportLog(db)
    pending = PendingReports(db)
    att_store = AttendanceStore(db)
    shop = ShopService(sheets, settings.shop_tab_format)
    flow_tabs = {"inflow": settings.inflow_tab, "outflow": settings.outflow_tab}
    flows = FlowsService(sheets, FlowStore(db), flow_tabs)
    warehouse = WarehouseService(sheets, inventory_tab=settings.worksheet_name, inflow_tab=settings.inflow_tab,
                                 outflow_tab=settings.outflow_tab, directory_tab=settings.directory_tab,
                                 tz=settings.timezone)
    warehouse.cat_store = CategoryStore(db)            # umumiy kategoriyalar (6 ta standart bilan)
    await warehouse.cat_store.ensure_seeded()
    warehouse.norm_store = NormMemory(db)              # oxirgi Мин. остаток tavsiyalari
    warehouse.suppressions = SuppressionStore(db)      # 🔇 tanqis eslatmasidan yashirilganlar
    from app.services.product_catalog import KV, ProductRegistry
    warehouse.registry = ProductRegistry(db)           # 🗄 mahsulot = barqaror ID (nom — atribut)
    warehouse.product_log = ProductLog(db)             # 🆕 yangi mahsulotlar (Boss hisobotlari uchun)
    warehouse.unpriced_store = UnpricedStore(db)       # narxsiz kirimlar: eslatmalar va 12:00 nazorati
    warehouse.other = OtherExpensesService(sheets, settings.other_expenses_tab, settings.timezone)
    debts = SupplierDebtService(sheets, db, settings.timezone)
    # ⚡ SQLite-first: nusxa + sync_queue. Oldingi ishga tushishdan qolgan yozuvlar AVVAL Google ga yetkaziladi —
    # aks holda pastdagi solishtirish ularni «yo'q qator» deb ikkinchi marta yozib qo'yardi
    from app.services.mirror_tables import Projector
    mirror = sheets.attach(db)
    mirror.register(warehouse=warehouse, debts=debts, other=warehouse.other, shop=shop, attendance=attendance, flows=flows)
    await debts.ensure()
    mirror.project = Projector(db, warehouse, debts, attendance, warehouse.other, shop)
    try:
        await mirror.drain(60)
    except Exception:
        logging.exception("🔄 Navbatdagi yozuvlarni yuborib bo'lmadi (fonda davom etadi)")
    try:
        await warehouse.other.ensure_sheet()           # «Прочие расходы» varag'i yo'q bo'lsa yaratiladi
    except Exception:
        logging.exception("«%s» varag'ini tekshirib bo'lmadi", settings.other_expenses_tab)
    report_cache = ReportCache(db)
    try:
        # 📅 bir martalik: «Приход» -> «Приход 2026» va h.k. (formulalar havolalarini Google Sheets o'zi yangilaydi)
        from app.services.rollover import adopt_year_suffix
        await adopt_year_suffix(warehouse, datetime.now(settings.timezone).year)
    except Exception:
        logging.exception("Varaqlarni yil bilan nomlab bo'lmadi (bot eski nomlar bilan ishlaydi)")
    try:
        # yetishmagan ustunlar jadval OXIRIGA qo'shiladi (o'rtaga hech qachon); qayta ishga tushirish xavfsiz
        await warehouse.migrate_schema()
    except Exception:
        logging.exception("Jadval ustunlarini tekshirib bo'lmadi (bot ishlashda davom etadi)")
    try:
        # BIR MARTALIK (data/.spravochnik_cleaned_v1): Справочник tozalanadi va standart birliklar yoziladi,
        # avtomatik import qilingan harakatsiz tovarlar Остатки dan olinadi. Avval data/ ga zaxira nusxa.
        # Mahsulotlar endi faqat Остатки и Расходы dan o'qiladi; Справочник dan avto-import YO'Q.
        await warehouse.reset_directory_once(settings.db_path.parent)
    except Exception:
        logging.exception("Справочник ni tozalab bo'lmadi (keyingi ishga tushishda qayta urinadi)")

    try:
        # BIR MARTALIK: Dashboard «Material sarfi» uchun saqlangan Приход/Расход yozuvlari varaqdan qayta quriladi
        # (kasrli summalar avval ×10 000 gacha noto'g'ri o'qilgan; import qilingan tarix ham qo'shiladi)
        if not await db.fetchone("SELECT value FROM kv WHERE key = 'flows_rebuilt_v1'"):
            done = await flows.rebuild_history(datetime.now(settings.timezone).date())
            await db.execute("INSERT OR REPLACE INTO kv (key, value) VALUES ('flows_rebuilt_v1', '1')")
            logging.info("Приход/Расход tarixi qayta qurildi: %s", done)
    except Exception:
        logging.exception("Приход/Расход tarixini qayta qurib bo'lmadi (keyingi ishga tushishda qayta urinadi)")

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    from app.services.textfix import EntityFixMiddleware
    if EntityFixMiddleware is not None:               # 🧹 &#x27; / &amp;#x27; hech qachon foydalanuvchiga ko'rinmaydi
        bot.session.middleware(EntityFixMiddleware())

    await check_admins_reachable(bot, settings.admin_ids)

    # repo, store, sheets, settings handlerlarga nomi bo'yicha avtomatik uzatiladi
    # 💳 Do'konlarga qarzlar: «Долги магазинам» + «Баланс магазинов» (yo'q bo'lsa yaratiladi) + SQLite
    from app.services import audit_trail
    audit_trail.install(db)                            # 🧾 kim kiritdi: har bir operatsion yozuv
    from app.services import boss_ledger
    boss_ledger.install(db)                            # 🔁 Boss xabarlari dedup + 🌙 «Bossga yuborilmadi» daftari
    from app.services import ai_lists, pages, test_mode
    await test_mode.go_live(db)                        # 🟢 jonli rejim: eski bazadagi test holati ham o'chiriladi
    await ai_lists.install(db)                         # 📄 ro'yxat retseptlari: sahifalar / PDF / CSV muddatsiz
    await pages.install(db)                            # 📑 uzun javob sahifalari
    try:
        await debts.ensure_sheets()
    except Exception:
        logging.exception("Qarz varaqlarini tayyorlab bo'lmadi (keyingi yozishda qayta urinadi)")
    try:                                               # 🧹 ranglar jadval ichida, bo'sh «Column N», toza izohlar
        from app.services.sheet_cleanup import cleanup_debt_sheets
        await cleanup_debt_sheets(sheets)
    except Exception:
        logging.exception("🧹 Qarz varaqlarini tozalab bo'lmadi (keyingi ishga tushishda qayta)")
    try:                                               # 🔄 SQLite <-> Sheets: «arvoh» qatorlar, yo'q yozuvlar
        if not mirror.pending():
            await debts.reconcile_debts_with_sheets()
    except Exception:
        logging.exception("🔄 Qarzlarni Google Sheets bilan solishtirib bo'lmadi (Admin tugmasi bilan qayta)")
    warehouse.debts = debts
    debts.warehouse = warehouse                        # 🏪 Справочник «Поставщики» va Приход bilan sinxron
    try:                                               # 🏪 6 ta kanonik do'kon + «Mobaks» -> «Мобах» (idempotent)
        await debts.seed_canonical_stores()
    except Exception:
        logging.exception("🏪 Kanonik do'konlarni yozib bo'lmadi (keyingi ishga tushishda qayta)")
    try:                                               # 📅 «46,372 uzs» -> «16.12.2026» + sana ustunlari dd.MM.yyyy
        await debts.repair_store_balance_dates()
    except Exception:
        logging.exception("📅 Sana kataklarini tuzatib bo'lmadi")
    # 🛡 Zero-corruption: har ishga tushishda SHARTSIZ — barcha varaqlar ustun formatlari (sarlavha bo'yicha) va
    # «46,372 uzs» sanalar / matnli summalar tiklanadi (idempotent; formulalar tegilmaydi)
    from app.services.sheets import enforce_all_sheets_column_formats, repair_all_sheets_data_integrity
    await enforce_all_sheets_column_formats(sheets)
    await repair_all_sheets_data_integrity(sheets)
    if warehouse.other is not None:                    # 🥗 oziq-ovqat xarajati -> «Озиқ-овқат» qarzi
        from app.services.food_report import FoodMirror
        warehouse.other.food_mirror = FoodMirror(debts)
    from app.services.food_tx import FoodLedger
    food_ledger = FoodLedger(db, shop, debts, settings.timezone)   # 🥗 tx_id: Магазин + Note + Долги + Баланс
    food_ledger.bot, food_ledger.repo = bot, repo
    shop.food_sync = food_ledger
    warehouse.food_ledger = food_ledger
    try:
        from app.services.warehouse import sync_responsible
        await sync_responsible(warehouse, repo)        # 👥 Справочник «Ответственные» = faol Admin + Sklad
    except Exception:
        logging.exception("«Ответственные» ni yangilab bo'lmadi")

    # 📦 Sklad nazoratchisiga darhol PDF: ⚠️ yangi tanqis mahsulot va 🆕 yangi mahsulot (+ Admin nusxasi)
    stock_alerts = StockAlerts(bot, repo, settings.timezone, warehouse=warehouse, admin_ids=settings.admin_ids)
    warehouse.stock_alerts = stock_alerts            # 🚨 chiqimdan keyin darhol PDF
    warehouse.deficit_tracker = DeficitTracker()
    warehouse.deficit_tracker.listener = stock_alerts.queue_deficit   # ⏱ 3 daqiqa: bitta yangilangan PDF
    warehouse.on_new_product = stock_alerts.on_new_product
    # ⚡ shu yerdan boshlab barcha o'qish / yozish — SQLite nusxasida; Google Sheets fonda yangilanadi
    await mirror.start()
    mirror_task = asyncio.create_task(mirror.run_forever())
    # 🔄 Sheets da qo'lda o'chirilgan / o'zgartirilgan qatorlar (qarzlar ham): so'rov oldidan + har 5 daqiqada
    sheets_reconcile.install(sheets, debts, warehouse)
    reconcile_task = asyncio.create_task(sheets_reconcile.run())
    try:
        await warehouse.catalog(force=True)            # boshlang'ich tanqislar (xabarsiz eslab qolinadi)
        await warehouse.directory("product")           # 🌐 Справочник uz / кирилл nomlari
    except Exception:
        logging.exception("Katalogni oldindan o'qib bo'lmadi")

    # 🤖 AI yordamchi (Gemini): GEMINI_API_KEY bo'lmasa — o'chiq, bot avvalgidek ishlaydi
    ai_agent = None
    if settings.gemini_api_key:
        try:
            ai_agent = AIAgent(settings.gemini_api_key, settings.gemini_model, settings.timezone, warehouse=warehouse,
                               flows=flows, shop=shop, attendance=attendance, pending=pending,
                               fallback_model=settings.gemini_fallback_model, fast_model=settings.gemini_fast_model,
                               debts=debts, att_store=att_store, repo=repo)
            logging.info("AI yordamchi yoqildi: %s (zaxira: %s)", settings.gemini_model, settings.gemini_fallback_model)
        except Exception:
            logging.exception("AI yordamchini ishga tushirib bo'lmadi (bot usiz ishlaydi)")
    else:
        logging.info("AI yordamchi o'chiq: .env da GEMINI_API_KEY yo'q")

    audit_log = AuditLog(db)
    dp = Dispatcher(repo=repo, store=store, sheets=sheets, settings=settings, attendance=attendance,
                    shop=shop, pending=pending, att_store=att_store, flows=flows,
                    warehouse=warehouse, report_cache=report_cache, ai_agent=ai_agent, audit=audit_log,
                    debts=debts)

    # outer_middleware: handler topilmasa ham ishlaydi, shuning uchun
    # ruxsatsiz odam hech qaysi xabar bilan o'tib keta olmaydi
    access = AccessMiddleware(repo, store)       # store: 🎭 Rolni sinash
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    # 🔄 eskirgan pastki klaviatura — keyingi xabarda /start siz yangilanadi (AccessMiddleware dan keyin)
    from app.services.keyboard_refresh import KeyboardRefreshMiddleware
    dp.message.outer_middleware(KeyboardRefreshMiddleware(repo))
    from app.services.early_answer import AnswerGuard, EarlyAnswer
    early = EarlyAnswer()                              # ⚡ sekin amalda ham tugma darhol «yengil»
    dp.callback_query.outer_middleware(early)
    bot.session.middleware(AnswerGuard(early))
    from app.services import undo
    from app.storage.usage import UsageStore
    undo.install(db, settings.undo_seconds, warehouse=warehouse, debts=debts, shop=shop, attendance=attendance,
                 att_store=att_store, ledger=food_ledger, sheets=sheets, flows=flows, settings=settings)
    warehouse.usage = UsageStore(db)

    dp.include_router(router)

    logging.info("Bot ishga tushdi")
    # 📊 Jonli Dashboard tugmalari: hisobotlar yuborilishidan OLDIN yoqiladi
    if not set_webapp_url(settings.webapp_url):
        logging.warning("📊 Faol Dashboard manzili yo'q (WEBAPP_URL https:// bo'lishi kerak yoki data/webapp_url.txt): "
                        "tugmalar ko'rsatilmaydi")
    else:
        from app.config import get_active_webapp_url
        logging.info("📊 Dashboard manzili: %s", get_active_webapp_url(settings.webapp_url))
    scheduler = ReportScheduler(bot, repo, report_log, attendance, settings.timezone,
                                reminder_at=settings.attendance_reminder_at,
                                deadline_at=settings.attendance_deadline_at)
    scheduler_task = asyncio.create_task(scheduler.run())

    async def _backup(now) -> None:                    # 💾 data/ — .gitignore da; faqat Admin chatiga
        from app.services import backup
        chats = [settings.backup_chat_id] if settings.backup_chat_id else sorted(settings.admin_ids)
        if await workdays.is_non_working_day(now.date(), attendance):
            chats = []                                 # 📅 dam kuni: nusxa olinadi, xabar yuborilmaydi
        await backup.run(bot, db, chats, settings.db_path.parent / "backups", now, settings.backup_keep)

    ops = OpsScheduler(
        bot=bot, repo=repo, log=report_log, pending=pending, attendance=attendance, shop=shop, flows=flows,
        tz=settings.timezone, report_hour=settings.report_hour,
        shop_reminder_at=settings.shop_reminder_at, shop_deadline_at=settings.shop_deadline_at,
        attendance_deadline_at=settings.attendance_deadline_at, attendance_send_at=settings.attendance_send_at,
        flows_report_at=settings.flows_report_at, activity_check_at=settings.activity_check_at,
        auto_send_minutes=settings.auto_send_minutes, flow_tabs=flow_tabs, att_store=att_store,
        warehouse=warehouse, report_cache=report_cache, flows_reminder_at=settings.flows_reminder_at,
        digest_at=settings.digest_at, summary_at=settings.summary_at,
        unpriced_first_minutes=settings.unpriced_first_minutes, unpriced_warn_at=settings.unpriced_warn_at,
        unpriced_deadline_at=settings.unpriced_deadline_at, checkin_at=settings.checkin_at,
        backup_at=settings.backup_at, backup=_backup)
    ops_task = asyncio.create_task(ops.run())

    # 📊 Jonli Dashboard: polling bilan bir jarayonda (aiohttp). Port band bo'lsa ham bot ishlayveradi
    dashboard = DashboardService(shop=shop, flows=flows, attendance=attendance, warehouse=warehouse,
                                 tz=settings.timezone)
    dashboard.debts = debts                          # 💳 do'konlarga qarz KPI
    dashboard.food = food_ledger                     # 🥗 «Магазин» kataklari — faol oziq-ovqat qarzi
    # ➕ Dashboard ichidan kiritish: botdagi «✅ Tasdiqlash» bilan bir xil yo'l (ai_confirm.execute)
    dashboard.ops = EntryService(warehouse=warehouse, flows=flows, shop=shop, pending=pending, settings=settings,
                                 bot=bot, repo=repo, debts=debts, attendance=attendance, att_store=att_store,
                                 audit=audit_log)
    # 3 qatlamli kesh: har qanday yozishdan keyin ombor, «Прочие расходы» va Dashboard birga tozalanadi
    cache_bus.register(warehouse.reset_caches)
    cache_bus.register(warehouse.other.reset_cache)
    cache_bus.register(dashboard.clear)
    from app.services import sheet_sync as _sheet_sync
    cache_bus.register(_sheet_sync.invalidate)         # 🔄 sheets_cache: keyingi o'qish darhol yangi
    # 🔄 Google Sheets dagi qo'lda tahrirlar (har 15 s, bitta batchGet): keshlar + qo'lda o'zgartirilgan nomlar
    from app.services.sheet_sync import SheetSync
    from app.services.product_catalog import migrate_catalog

    def _sheet_changed() -> None:
        warehouse.reset_caches()
        cache_bus.invalidate_all()
        sheets_reconcile.changed()                     # qarz daftari ham darhol solishtiriladi
    mirror.on_change = _sheet_changed                  # ✏️ qo'lda tahrir / yangi varaq: keshlar darhol yangilanadi

    async def _sync_failed(text: str) -> None:
        from app.services.sync_health import alert_admins

        async def later() -> None:
            while await workdays.quiet_today():              # 📅 dam kuni: ish kuni boshlanguncha kutiladi
                await asyncio.sleep(900)
            await alert_admins(bot, repo, settings.admin_ids, text)
        if await workdays.quiet_today():
            deferred.add(asyncio.create_task(later()))
        else:
            await later()
    mirror.on_failure = _sync_failed                   # 🔴 faqat Admin

    async def _catalog_then_sync() -> None:
        async with sheets.direct():                    # tuzilma ishlari — Google Sheets ning o'zida, oxirida bitta o'qish
            await _structure_jobs()
        await SheetSync(warehouse).run()

    async def _structure_jobs() -> None:
        # 📅 «Davomat {yil}» / «Магазин {yil}»: yo'q bo'lsa yaratiladi, o'tgan yilniki yashiriladi (xato — logda)
        from app.services import rollover
        await rollover.ensure_year_books(attendance, shop, datetime.now(settings.timezone).year)
        try:                                         # 📦 kanonik 66 mahsulot (bir marta, kv bayrog'i)
            await migrate_catalog(warehouse, warehouse.registry, KV(db))
        except Exception:
            logging.exception("📦 Kanonik katalog migratsiyasi bajarilmadi (keyingi ishga tushishda qayta)")
        try:                                         # 🧹 «Статус» ustuni turi + bir martalik tozalash
            from app.services import data_fix
            await sheets.run(data_fix.fix_status_columns_sync, sheets.spreadsheet)
        except Exception:
            logging.exception("«Статус» ustuni turini tuzatib bo'lmadi")
        try:                                         # 💵 «Баланс магазинов»: ustun turi formatni bosib ketmasin
            from app.services import data_fix
            await sheets.run(data_fix.fix_balance_format_sync, sheets.spreadsheet)
        except Exception:
            logging.exception("💵 «Баланс магазинов» formatini tuzatib bo'lmadi")
        try:
            from app.services import data_fix
            await data_fix.run_cleanup(warehouse, KV(db), db)
        except Exception:
            logging.exception("🧹 Ma'lumot tozalash bajarilmadi (keyingi ishga tushishda qayta)")
        try:                                         # 💵 barcha pul ustunlari `#,##0" uzs"` (idempotent, formulalar saqlanadi)
            from app.services import sheet_format
            await sheet_format.retrofit(warehouse)
        except Exception:
            logging.exception("💵 Pul formatini qo'llab bo'lmadi")
        await enforce_all_sheets_column_formats(sheets)   # 🛡 sxema formatlari — oxirgi so'z (DATE / QTY / TEXT)

    sync_task = asyncio.create_task(_catalog_then_sync())
    # 🥗 eski nomlar -> «Озиқ-овқат» (bir marta) + «Магазин» kataklari -> «Долги / Баланс магазинов» (har 30 s)
    from app.services.food_unify import FoodSheetSync
    food_task = asyncio.create_task(FoodSheetSync(shop, food_ledger, warehouse.other, debts, settings.timezone).run())
    web_server = WebServer(create_app(dashboard, make_authorizer(settings.bot_token, repo)),
                           settings.webapp_host, settings.webapp_port, sheets=sheets)
    set_webapp_url(settings.webapp_url)              # zaxira qiymat; faol manzil — get_active_webapp_url()
    # chap pastki "Menu" tugmasi: Boss/Admin — 📊 Dashboard, boshqalar — oddiy menyu (fonda, startni kechiktirmaydi).
    # 🔄 data/webapp_url.txt / .env dagi WEBAPP_URL o'zgarsa (Cloudflare tunnel) — tugmalar avtomatik yangilanadi
    menu_task = asyncio.create_task(watch_webapp_url(bot, repo))
    try:
        await web_server.start()
    except OSError:
        logging.exception("Dashboard serverini %s:%d da ishga tushirib bo'lmadi", settings.webapp_host,
                          settings.webapp_port)
    # ✅ hammasi ishga tushdi: yangi commit bo'lsa — Admin / Boss ga bitta xabar (o'sha commit bilan qayta ishga
    # tushish — jim). Xato ishga tushishni to'xtatmaydi.
    from app.services.deploy_notice import notify_admins_of_update
    try:
        await notify_admins_of_update(bot, db, settings, repo)
    except Exception:
        logging.warning("✅ Yangilanish xabarini yuborib bo'lmadi", exc_info=True)
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        ops_task.cancel()
        sync_task.cancel()
        food_task.cancel()
        reconcile_task.cancel()
        if menu_task is not None:
            menu_task.cancel()
        await web_server.stop()
        try:                                             # yozuvlar SQLite da xavfsiz; imkon bo'lsa hozir yetkaziladi
            await asyncio.wait_for(mirror.drain(10), 15)
        except Exception:
            logging.warning("🔄 Navbat keyingi ishga tushishda davom etadi", exc_info=True)
        mirror_task.cancel()
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
