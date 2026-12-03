from datetime import date, datetime, timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from app.core.permissions import Permission, Role
from app.filters.permission import HasPermission
from app.config import Settings
from app.keyboards.callbacks import AccessCb
from app.keyboards.inline import (
    confirm_delete_kb,
    link_names_kb,
    request_kb,
    user_card_kb,
    users_list_kb,
)
from app.keyboards.reply import main_menu_kb
from app.services.webapp_menu import sync_menu_button
from app.locales.texts import LANG_NAMES, all_texts, get_texts
from app.models import STATUS_PENDING, User
from app.services.access import safe_send
from app.services.attendance import AttendanceService
from app.storage.users import UserRepository

router = Router(name="admin")

# Bu routerdagi hamma narsa faqat adminlar uchun
router.message.filter(HasPermission(Permission.MANAGE_USERS))
router.callback_query.filter(HasPermission(Permission.MANAGE_USERS))


def _uname(t: dict[str, str], u: User) -> str:
    return f"@{escape(u.username)}" if u.username else t["no_username"]


def _card_text(t: dict[str, str], u: User) -> str:
    text = t["user_card"].format(
        name=escape(u.full_name), username=_uname(t, u), uid=u.id,
        role=t[f"role_{u.role.value}"],
    )
    if u.role == Role.WORKER:
        text += "\n" + t["card_worker_line"].format(name=escape(u.worker_name) if u.worker_name else "—")
    text += "\n" + t["card_phone_line"].format(phone=escape(u.phone) if u.phone else t["card_phone_none"])
    if u.role == Role.MASTER:
        text += "\n" + t["card_master_line"].format(name=escape(u.master_name) if u.master_name else "—")
    return text


def _request_text(t: dict[str, str], u: User) -> str:
    return t["admin_request"].format(
        name=escape(u.full_name), username=_uname(t, u), uid=u.id,
        lang=LANG_NAMES.get(u.lang, u.lang),
    )


async def _list_view(t: dict[str, str], repo: UserRepository):
    pending = await repo.list_pending()
    active = await repo.list_active()
    return t["users_title"], users_list_kb(t, pending, active)


@router.message(F.text.in_(all_texts("btn_users")))
async def users_menu(message: Message, t: dict[str, str], repo: UserRepository) -> None:
    text, kb = await _list_view(t, repo)
    await message.answer(text, reply_markup=kb)


@router.callback_query(AccessCb.filter(F.action == "list"))
async def back_to_list(callback: CallbackQuery, t: dict[str, str], repo: UserRepository) -> None:
    text, kb = await _list_view(t, repo)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "open"))
async def open_user(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                    user: User, repo: UserRepository) -> None:
    target = await repo.get(callback_data.uid)
    if target is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return

    if target.status == STATUS_PENDING:
        await callback.message.edit_text(
            _request_text(t, target), reply_markup=request_kb(t, target.id, with_back=True)
        )
    else:
        await callback.message.edit_text(
            _card_text(t, target),
            reply_markup=user_card_kb(t, target, is_self=target.id == user.id),
        )
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "approve"))
async def approve(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                  repo: UserRepository, bot: Bot) -> None:
    target = await repo.get(callback_data.uid)
    if target is None or target.status != STATUS_PENDING:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    try:
        role = Role(callback_data.role)
    except ValueError:
        await callback.answer()
        return

    await repo.activate(target.id, role)
    await callback.message.edit_text(
        t["approved_text"].format(name=escape(target.full_name), role=t[f"role_{role.value}"])
    )
    await callback.answer()

    ut = get_texts(target.lang)
    await safe_send(
        bot, target.id,
        ut["role_assigned_user"].format(role=ut[f"role_{role.value}"]),
        reply_markup=main_menu_kb(ut, role),
    )
    await sync_menu_button(bot, await repo.get(target.id))


@router.callback_query(AccessCb.filter(F.action == "reject"))
async def reject(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                 repo: UserRepository) -> None:
    target = await repo.get(callback_data.uid)
    if target is None or target.status != STATUS_PENDING:
        await callback.answer(t["already_processed"], show_alert=True)
        return

    await repo.delete(target.id)
    await callback.message.edit_text(t["rejected_text"].format(name=escape(target.full_name)))
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "set"))
async def change_role(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                      user: User, repo: UserRepository, bot: Bot, warehouse=None) -> None:
    target = await repo.get(callback_data.uid)
    if target is None or target.role is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    if target.id == user.id:
        await callback.answer(t["cannot_self"], show_alert=True)
        return
    try:
        role = Role(callback_data.role)
    except ValueError:
        await callback.answer()
        return
    if role == target.role:
        await callback.answer()
        return

    await repo.set_role(target.id, role)
    updated = await repo.get(target.id)
    if warehouse is not None:
        from app.services.warehouse import sync_responsible
        await sync_responsible(warehouse, repo)                 # 👥 Справочник «Ответственные»
    await callback.message.edit_text(
        _card_text(t, updated), reply_markup=user_card_kb(t, updated, is_self=False)
    )
    await callback.answer()

    ut = get_texts(target.lang)
    await safe_send(
        bot, target.id,
        ut["role_changed_user"].format(role=ut[f"role_{role.value}"]),
        reply_markup=main_menu_kb(ut, role),
    )
    await sync_menu_button(bot, updated)


@router.callback_query(AccessCb.filter(F.action == "del"))
async def ask_delete(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                     user: User, repo: UserRepository) -> None:
    target = await repo.get(callback_data.uid)
    if target is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    if target.id == user.id:
        await callback.answer(t["cannot_self"], show_alert=True)
        return

    await callback.message.edit_text(
        t["confirm_delete"].format(name=escape(target.full_name)),
        reply_markup=confirm_delete_kb(t, target.id),
    )
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "delok"))
async def delete_user(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                      user: User, repo: UserRepository, bot: Bot) -> None:
    target = await repo.get(callback_data.uid)
    if target is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    if target.id == user.id:
        await callback.answer(t["cannot_self"], show_alert=True)
        return

    await repo.delete(target.id)
    await callback.message.edit_text(t["deleted_text"].format(name=escape(target.full_name)))
    await callback.answer()

    ut = get_texts(target.lang)
    await safe_send(bot, target.id, ut["access_revoked_user"], reply_markup=ReplyKeyboardRemove())


# ---------------- 📱 telefon va 🧰 Usta profili ----------------
@router.callback_query(AccessCb.filter(F.action == "phone"))
async def ask_phone(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str], repo: UserRepository,
                    state: FSMContext) -> None:
    target = await repo.get(callback_data.uid)
    if target is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    from app.handlers.profile import PhoneEdit
    await state.set_state(PhoneEdit.waiting)
    await state.update_data(uid=target.id)
    await callback.message.answer(t["phone_admin_prompt"].format(
        name=escape(target.full_name), phone=escape(target.phone or "—")))
    await callback.answer()


async def _masters(warehouse) -> list[str]:
    from app.services.warehouse import MASTER
    try:
        return list(await warehouse.directory(MASTER)) if warehouse is not None else []
    except Exception:
        return []


@router.callback_query(AccessCb.filter(F.action == "mlink"))
async def show_master_list(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                           repo: UserRepository, warehouse=None) -> None:
    target = await repo.get(callback_data.uid)
    if target is None or target.role != Role.MASTER:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    names = await _masters(warehouse)
    if not names:
        await callback.answer(t["mlink_none"], show_alert=True)
        return
    await callback.message.edit_text(t["mlink_title"].format(name=escape(target.full_name)),
                                     reply_markup=link_names_kb(t, target.id, names, action="mset"))
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "mset"))
async def set_master_link(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str], user: User,
                          repo: UserRepository, warehouse=None) -> None:
    target = await repo.get(callback_data.uid)
    names = await _masters(warehouse)
    try:
        name = names[int(callback_data.role)]
    except (ValueError, IndexError):
        name = None
    if target is None or target.role != Role.MASTER or name is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    await repo.set_master_name(target.id, name)
    updated = await repo.get(target.id)
    await callback.message.edit_text(
        _card_text(t, updated), reply_markup=user_card_kb(t, updated, is_self=target.id == user.id))
    await callback.answer(t["mlink_done"].format(name=target.full_name, master=name))


# ---------------- ishchini yo'qlama jadvalidagi ism bilan bog'lash ----------------
async def _sheet_names(attendance: AttendanceService, today: date) -> list[str]:
    prev = today.replace(day=1) - timedelta(days=1)
    for year, month in ((today.year, today.month), (prev.year, prev.month)):
        names = await attendance.worker_names(year, month)
        if names:
            return names
    return []


@router.callback_query(AccessCb.filter(F.action == "link"))
async def show_link_list(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str],
                         repo: UserRepository, attendance: AttendanceService, settings: Settings) -> None:
    target = await repo.get(callback_data.uid)
    if target is None or target.role != Role.WORKER:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    names = await _sheet_names(attendance, datetime.now(settings.timezone).date())
    if not names:
        await callback.answer(t["link_none"], show_alert=True)
        return
    await callback.message.edit_text(
        t["link_title"].format(name=escape(target.full_name)), reply_markup=link_names_kb(t, target.id, names))
    await callback.answer()


@router.callback_query(AccessCb.filter(F.action == "linkset"))
async def set_link(callback: CallbackQuery, callback_data: AccessCb, t: dict[str, str], user: User,
                   repo: UserRepository, attendance: AttendanceService, settings: Settings) -> None:
    target = await repo.get(callback_data.uid)
    names = await _sheet_names(attendance, datetime.now(settings.timezone).date())
    try:
        name = names[int(callback_data.role)]
    except (ValueError, IndexError):
        name = None
    if target is None or target.role != Role.WORKER or name is None:
        await callback.answer(t["already_processed"], show_alert=True)
        return
    await repo.set_worker_name(target.id, name)
    updated = await repo.get(target.id)
    await callback.message.edit_text(
        _card_text(t, updated), reply_markup=user_card_kb(t, updated, is_self=target.id == user.id))
    await callback.answer(t["link_done"].format(name=target.full_name, sheet=name))
