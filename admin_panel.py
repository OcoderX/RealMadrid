# pyright: reportArgumentType=false
from __future__ import annotations

import json
from datetime import datetime
import aiohttp
import asyncio
from typing import Optional

from aiogram import Bot, Dispatcher, types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
from flood_control import (
    safe_answer_callback,
    safe_edit_text,
    safe_send_message,
    safe_send_photo,
    safe_send_poll,
)
from regist import (
    ROLE_MODERATOR,
    ROLE_SUPER_ADMIN,
    ROLE_USER,
    create_broadcast,
    get_broadcast,
    get_role,
    get_setting,
    get_stats,
    get_analytics,
    is_banned,
    list_users,
    list_due_broadcasts,
    list_user_ids_by_segment,
    mark_broadcast_done,
    search_users,
    set_approval_status,
    set_ban,
    set_role,
    set_setting,
    set_subscription,
    list_broadcasts,
    update_broadcast,
    delete_user,
)


AP_PREFIX = "ap:"
USERS_PER_PAGE = 4


class AdminStates(StatesGroup):
    user_search = State()
    broadcast_segment = State()
    broadcast_schedule = State()
    broadcast_content = State()
    broadcast_photo_caption = State()
    broadcast_buttons = State()
    broadcast_poll_question = State()
    broadcast_poll_options = State()
    match_note = State()
    match_extra_opponent = State()
    match_extra_league = State()
    match_extra_datetime = State()
    role_set = State()
    set_motm = State()


def _effective_role(tg_id: int) -> str:
    if tg_id in getattr(config, "SUPER_ADMIN_IDS", {config.ADMIN_ID}):
        return ROLE_SUPER_ADMIN
    return get_role(tg_id)


def _is_admin(tg_id: int) -> bool:
    return _effective_role(tg_id) in (ROLE_SUPER_ADMIN, ROLE_MODERATOR)


def _main_menu(role: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("👥 Users", callback_data=f"{AP_PREFIX}users"),
        InlineKeyboardButton("📢 Broadcast", callback_data=f"{AP_PREFIX}bc"),
    )
    kb.add(
        InlineKeyboardButton("⚽ Match", callback_data=f"{AP_PREFIX}match"),
        InlineKeyboardButton("📊 Statistika", callback_data=f"{AP_PREFIX}stats"),
    )
    if role == ROLE_SUPER_ADMIN:
        kb.add(InlineKeyboardButton("🧩 Rollar", callback_data=f"{AP_PREFIX}roles"))
    kb.add(InlineKeyboardButton("✖️ Yopish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _back_kb(target: str = "home") -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}{target}"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _users_menu(role: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("🔎 Qidirish", callback_data=f"{AP_PREFIX}users:search"),
        InlineKeyboardButton("📊 Statistika", callback_data=f"{AP_PREFIX}stats"),
    )
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}home"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _users_list_kb(rows: list, page: int, total: int, role: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=1)

    for tg_id, first_name, username, approval_status, banned, last_seen in rows:
        name = (first_name or "User").strip()
        uname = (username or "").strip()
        label = f"{name} ({'@' + uname if uname else 'no username'})"
        if len(label) > 60:
            label = label[:57] + "..."
        kb.add(InlineKeyboardButton(label, callback_data=f"{AP_PREFIX}u:view:{tg_id}:{page}"))

    # Pagination
    max_page = (max(total - 1, 0)) // USERS_PER_PAGE
    nav = InlineKeyboardMarkup(row_width=2)
    prev_page = page - 1
    next_page = page + 1
    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton("⬅️ Oldingi", callback_data=f"{AP_PREFIX}users:p:{prev_page}"))
    if page < max_page:
        nav_buttons.append(InlineKeyboardButton("➡️ Keyingi", callback_data=f"{AP_PREFIX}users:p:{next_page}"))
    if nav_buttons:
        kb.row(*nav_buttons)

    kb.row(
        InlineKeyboardButton("🔎 Qidirish", callback_data=f"{AP_PREFIX}users:search"),
        InlineKeyboardButton("📊 Statistika", callback_data=f"{AP_PREFIX}stats"),
    )
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}home"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _broadcast_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("➕ Yangi", callback_data=f"{AP_PREFIX}bc:new"),
        InlineKeyboardButton("⏳ Scheduled", callback_data=f"{AP_PREFIX}bc:list"),
    )
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}home"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _segment_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("👥 Barchasi", callback_data=f"{AP_PREFIX}bc:seg:all"),
        InlineKeyboardButton("✅ Aktivlar", callback_data=f"{AP_PREFIX}bc:seg:active"),
    )
    kb.add(
        InlineKeyboardButton("🗓 7 kun aktiv", callback_data=f"{AP_PREFIX}bc:seg:active_7d"),
        InlineKeyboardButton("🛠 Modlar", callback_data=f"{AP_PREFIX}bc:seg:mods"),
    )
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _schedule_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("🚀 Hozir", callback_data=f"{AP_PREFIX}bc:when:now"),
        InlineKeyboardButton("🕒 Vaqt tanlash", callback_data=f"{AP_PREFIX}bc:when:manual"),
    )
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _content_type_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✍️ Matn/Rasm", callback_data=f"{AP_PREFIX}bc:type:regular"),
        InlineKeyboardButton("📊 So'rovnoma", callback_data=f"{AP_PREFIX}bc:type:poll"),
    )
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _confirm_kb(broadcast_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✅ Yuborish", callback_data=f"{AP_PREFIX}bc:send:{broadcast_id}"),
        InlineKeyboardButton("❌ Bekor", callback_data=f"{AP_PREFIX}bc:cancel:{broadcast_id}"),
    )
    return kb


def _match_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("📝 Qo‘shimcha matn", callback_data=f"{AP_PREFIX}match:note"),
        InlineKeyboardButton("🏆 MOTM o'rnatish", callback_data=f"{AP_PREFIX}match:motm"),
        InlineKeyboardButton("🛠 Manual qo‘shimcha", callback_data=f"{AP_PREFIX}match:extra"),
        InlineKeyboardButton("🧹 Keshni tozalash", callback_data=f"{AP_PREFIX}match:clear_cache"),
    )
    kb.add(
        InlineKeyboardButton("🧹 Note tozalash", callback_data=f"{AP_PREFIX}match:note:clear"),
        InlineKeyboardButton("🧹 Manual tozalash", callback_data=f"{AP_PREFIX}match:extra:clear"),
    )
    kb.add(InlineKeyboardButton("⏰ Reminder", callback_data=f"{AP_PREFIX}match:rem"))
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}home"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _reminder_kb(enabled: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(
        InlineKeyboardButton(
            "✅ Yoqilgan" if enabled else "⛔ O‘chirilgan",
            callback_data=f"{AP_PREFIX}match:rem:toggle",
        )
    )
    kb.add(
        InlineKeyboardButton("24h", callback_data=f"{AP_PREFIX}match:rem:24"),
        InlineKeyboardButton("12h", callback_data=f"{AP_PREFIX}match:rem:12"),
        InlineKeyboardButton("1h", callback_data=f"{AP_PREFIX}match:rem:1"),
    )
    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=f"{AP_PREFIX}match"))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _user_actions_kb(
    tg_id: int,
    role: str,
    approval_status: Optional[str],
    banned: bool,
    back_cb: str = f"{AP_PREFIX}users",
    target_role: Optional[str] = None,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    approved = (approval_status or "approved") == "approved"
    kb.add(
        InlineKeyboardButton(
            f"🟢 Xizmat ruxsati: ON" if approved else "🔴 Xizmat ruxsati: OFF",
            callback_data=f"{AP_PREFIX}u:toggle_approval:{tg_id}",
        )
    )
    if banned:
        kb.add(InlineKeyboardButton("✅ Unban", callback_data=f"{AP_PREFIX}u:unban:{tg_id}"))
    else:
        kb.add(InlineKeyboardButton("🚫 Ban", callback_data=f"{AP_PREFIX}u:ban:{tg_id}"))
    kb.add(InlineKeyboardButton("🔕 Majburiy unsub", callback_data=f"{AP_PREFIX}u:unsub:{tg_id}"))

    if role == ROLE_SUPER_ADMIN:
        tr = (target_role or ROLE_USER).strip() or ROLE_USER
        kb.add(
            InlineKeyboardButton(
                f"👤 Status: moderator" if tr == ROLE_MODERATOR else "👤 Status: user",
                callback_data=f"{AP_PREFIX}u:toggle_role:{tg_id}",
            )
        )
        kb.add(InlineKeyboardButton("🗑 Userni o‘chirish", callback_data=f"{AP_PREFIX}u:delete:{tg_id}"))

    kb.add(InlineKeyboardButton("⬅️ Orqaga", callback_data=back_cb))
    kb.add(InlineKeyboardButton("✖️ Bekor qilish", callback_data=f"{AP_PREFIX}close"))
    return kb


def _confirm_action_kb(action: str, tg_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✅ Ha", callback_data=f"{AP_PREFIX}do:{action}:{tg_id}"),
        InlineKeyboardButton("❌ Yo‘q", callback_data=f"{AP_PREFIX}users"),
    )
    return kb


async def broadcast_scheduler_loop(bot: Bot):
    while True:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        due = list_due_broadcasts(now_str)
        for broadcast_id, segment, payload_json in due:
            try:
                payload = json.loads(payload_json)
            except Exception:
                mark_broadcast_done(broadcast_id, "failed")
                continue

            user_ids = list_user_ids_by_segment(segment)
            ok_count = 0
            fail_count = 0

            for uid in user_ids:
                try:
                    kb = _build_broadcast_keyboard(broadcast_id, payload.get("buttons") or [])
                    if payload.get("type") == "photo":
                        photo_id = payload.get("photo_file_id")
                        if not photo_id:
                            fail_count += 1
                            continue
                        res = await safe_send_photo(
                            bot,
                            uid,
                            photo_id,
                            caption=payload.get("text") or "",
                            reply_markup=kb,
                            tag=f"broadcast:{broadcast_id}",
                        )
                    elif payload.get("type") == "poll":
                        res = await safe_send_poll(
                            bot,
                            uid,
                            question=payload.get("question", "So'rovnoma"),
                            options=payload.get("options", []),
                            reply_markup=kb,
                            tag=f"broadcast:{broadcast_id}",
                        )
                    else:  # text
                        res = await safe_send_message(
                            bot,
                            uid,
                            payload.get("text") or "",
                            reply_markup=kb,
                            tag=f"broadcast:{broadcast_id}",
                        )
                    if res is None:
                        fail_count += 1
                    else:
                        ok_count += 1
                except Exception as e:
                    print(f"Broadcast send error to {uid}: {e}")
                    fail_count += 1

            mark_broadcast_done(broadcast_id, "sent")
            try:
                await safe_send_message(
                    bot,
                    int(payload.get("created_by") or config.ADMIN_ID),
                    f"📢 Broadcast #{broadcast_id} yuborildi. ✅{ok_count} ❌{fail_count}",
                    tag="broadcast:report",
                )
            except Exception:
                pass

        await asyncio.sleep(3)


def _build_broadcast_keyboard(broadcast_id: int, buttons: list[dict]) -> Optional[InlineKeyboardMarkup]:
    if not buttons:
        return None
    kb = InlineKeyboardMarkup(row_width=2)
    for b in buttons:
        text = b.get("text") or "Button"
        kind = b.get("kind") or "url"
        if kind == "callback":
            btn_id = b.get("id") or "1"
            kb.add(InlineKeyboardButton(text=text, callback_data=f"bc:{broadcast_id}:{btn_id}"))
        else:
            url = b.get("url") or "https://t.me/"
            kb.add(InlineKeyboardButton(text=text, url=url))
    return kb


def register_admin(dp: Dispatcher, bot: Bot):
    @dp.message_handler(commands=["admin"], state="*")
    async def admin_cmd(message: types.Message, state: FSMContext):
        tg_id = message.from_user.id
        role = _effective_role(tg_id)
        if not _is_admin(tg_id):
            await message.answer("⛔ Sizda admin ruxsat yo‘q.")
            return
        try:
            await state.finish()
        except Exception:
            pass
        await message.answer(f"🎛 Admin Panel ({role})", reply_markup=_main_menu(role))

    @dp.message_handler(commands=["apdebug_on"])
    async def apdebug_on_cmd(message: types.Message):
        if not _is_admin(message.from_user.id):
            return
        set_setting("ap_debug", "1")
        await message.answer("✅ Admin panel debug ON")

    @dp.message_handler(commands=["apdebug_off"])
    async def apdebug_off_cmd(message: types.Message):
        if not _is_admin(message.from_user.id):
            return
        set_setting("ap_debug", "0")
        await message.answer("✅ Admin panel debug OFF")

    @dp.callback_query_handler(lambda c: c.data and c.data.startswith(AP_PREFIX), state="*")
    async def admin_panel_router(callback_query: types.CallbackQuery, state: FSMContext):
        async def _safe_show(text: str, reply_markup: Optional[InlineKeyboardMarkup] = None, parse_mode: Optional[str] = None, tag: str = "ap:show"):
            try:
                await safe_edit_text(callback_query.message, text, reply_markup=reply_markup, parse_mode=parse_mode, tag=tag)
            except Exception:
                try:
                    await safe_send_message(
                        bot,
                        callback_query.from_user.id,
                        text,
                        reply_markup=reply_markup,
                        parse_mode=parse_mode,
                        tag=f"{tag}_fallback" if tag else "ap:show_fallback",
                    )
                except Exception:
                    pass

        try:
            await safe_answer_callback(callback_query)
        except Exception:
            pass

        tg_id = callback_query.from_user.id
        role = _effective_role(tg_id)
        if not _is_admin(tg_id):
            try:
                await safe_answer_callback(callback_query, "Admin emas", show_alert=True)
            except Exception:
                pass
            return

        data = callback_query.data or ""
        if str(get_setting("ap_debug", "0")) == "1":
            try:
                await safe_send_message(bot, config.ADMIN_ID, f"DBG ap: {data}", tag="ap:debug")
            except Exception:
                pass

        if data == f"{AP_PREFIX}close":
            await state.finish()
            try:
                await callback_query.message.edit_reply_markup()
            except Exception:
                try:
                    await safe_send_message(bot, tg_id, "Yopildi", tag="ap:close")
                except Exception:
                    pass
            await safe_answer_callback(callback_query, "Yopildi")
            return

        if data in (f"{AP_PREFIX}home", f"{AP_PREFIX}back"):
            await state.finish()
            await _safe_show(f"🎛 Admin Panel ({role})", reply_markup=_main_menu(role))
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}users":
            await state.finish()
            page = 0
            try:
                total, rows = list_users(page=page, per_page=USERS_PER_PAGE)
                text = f"👥 Users bo‘limi\nSahifa: {page+1} / {max(((total-1)//USERS_PER_PAGE)+1, 1)}\nJami: {total}"
                await _safe_show(text, reply_markup=_users_list_kb(rows, page, total, role))
            except Exception as e:
                await _safe_show(
                    f"❗ Users ro‘yxatini olishda xatolik: {e}\n\n"
                    "Botni qayta ishga tushiring (`python bot.py`) va qayta urinib ko‘ring.",
                    reply_markup=_users_menu(role),
                )
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}users:p:"):
            await state.finish()
            try:
                page = int(data.split(":")[-1])
            except Exception:
                page = 0
            try:
                total, rows = list_users(page=page, per_page=USERS_PER_PAGE)
                text = f"👥 Users bo‘limi\nSahifa: {page+1} / {max(((total-1)//USERS_PER_PAGE)+1, 1)}\nJami: {total}"
                await _safe_show(text, reply_markup=_users_list_kb(rows, page, total, role))
            except Exception as e:
                await _safe_show(
                    f"❗ Users ro‘yxatini olishda xatolik: {e}\n\n"
                    "Botni qayta ishga tushiring (`python bot.py`) va qayta urinib ko‘ring.",
                    reply_markup=_users_menu(role),
                )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}users:search":
            await AdminStates.user_search.set()
            await _safe_show(
                "🔎 Qidirish: `tg_id` yoki `@username` yozing.",
                parse_mode="Markdown",
                reply_markup=_back_kb("users"),
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}bc":
            await state.finish()
            await safe_edit_text(callback_query.message, "📢 Broadcast", reply_markup=_broadcast_menu(), tag="ap:bc")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}bc:new":
            await AdminStates.broadcast_segment.set()
            await state.update_data(bc={})
            await safe_edit_text(callback_query.message, "Segment tanlang:", reply_markup=_segment_kb(), tag="ap:bc_seg")
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}bc:seg:"):
            seg = data.split(":")[-1]
            await state.update_data(bc={**(await state.get_data()).get("bc", {}), "segment": seg})
            await AdminStates.broadcast_schedule.set()
            await safe_edit_text(callback_query.message, "Qachon yuborilsin?", reply_markup=_schedule_kb(), tag="ap:bc_when")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}bc:when:now":
            bc = (await state.get_data()).get("bc", {})
            bc["run_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            await state.update_data(bc=bc)
            await safe_edit_text(
                callback_query.message,
                "Kontent turini tanlang:",
                reply_markup=_content_type_kb(),
                tag="ap:bc_content_type",
            )
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}bc:type:"):
            content_type = data.split(":")[-1]
            if content_type == "regular":
                await AdminStates.broadcast_content.set()
                await safe_edit_text(
                    callback_query.message,
                    "Kontent yuboring:\n- Oddiy xabar (text)\n- Yoki rasm + caption",
                    reply_markup=_back_kb("bc"),
                    tag="ap:bc_content",
                )
            elif content_type == "poll":
                await AdminStates.broadcast_poll_question.set()
                await safe_edit_text(
                    callback_query.message, "📊 So'rovnoma savolini yuboring:", reply_markup=_back_kb("bc"), tag="ap:bc_poll_q"
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}bc:when:manual":
            await safe_edit_text(
                callback_query.message,
                "Vaqt kiriting: `YYYY-MM-DD HH:MM` (masalan: 2026-02-21 18:30)",
                parse_mode="Markdown",
                reply_markup=_back_kb("bc"),
                tag="ap:bc_manual_time",
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}bc:list":
            rows = list_broadcasts(status="scheduled", limit=10)
            if not rows:
                text = "⏳ Scheduled broadcastlar yo‘q."
            else:
                lines = ["⏳ Scheduled broadcastlar:"]
                for bid, run_at, segment, status in rows:
                    lines.append(f"#{bid} • {run_at} • {segment}")
                text = "\n".join(lines)
            await safe_edit_text(callback_query.message, text, reply_markup=_back_kb("bc"), tag="ap:bc_list")
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}bc:send:"):
            broadcast_id = int(data.split(":")[-1])
            row = get_broadcast(broadcast_id)
            if not row:
                await safe_answer_callback(callback_query, "Topilmadi", show_alert=True)
                return
            update_broadcast(broadcast_id, status="scheduled")
            await safe_edit_text(  # pyright: ignore
                callback_query.message,
                f"✅ Tasdiqlandi. Broadcast #{broadcast_id} navbatga qo‘shildi.",
                reply_markup=_back_kb("bc"),
                tag="ap:bc_confirm",
            )
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}bc:cancel:"):
            broadcast_id = int(data.split(":")[-1])
            update_broadcast(broadcast_id, status="canceled")
            await state.finish()
            await safe_edit_text(callback_query.message, "❌ Bekor qilindi.", reply_markup=_broadcast_menu(), tag="ap:bc_cancel")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match":
            await state.finish()
            note = get_setting("manual_next_match_note", "")
            manual = get_setting("manual_next_match_extra_json", "")
            text = "⚽ Match Management\n"
            text += f"\n📝 Note: {'bor' if note else 'yo‘q'}"
            text += f"\n🛠 Manual qo‘shimcha: {'bor' if manual else 'yo‘q'}"
            await safe_edit_text(callback_query.message, text, reply_markup=_match_menu(), tag="ap:match")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:note":
            await AdminStates.match_note.set()
            await safe_edit_text(
                callback_query.message,
                "📝 Note matnini yuboring (Kelgusi o'yin pastidan `\\n\\n` bilan qo‘shiladi).",
                reply_markup=_back_kb("match"),
                tag="ap:match_note",
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:motm":
            await AdminStates.set_motm.set()
            await _safe_show(
                "🏆 O'tgan o'yinning eng yaxshi o'yinchisi (MOTM) nomini kiriting.",
                reply_markup=_back_kb("match"),
                tag="ap:match_motm",
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:extra":
            await state.finish()
            await AdminStates.match_extra_opponent.set()
            await safe_edit_text(
                callback_query.message,
                "🛠 Manual qo‘shimcha\n\n1/3 Raqib kim? (masalan: Barcelona)",
                reply_markup=_back_kb("match"),
                tag="ap:match_extra_1",
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:clear_cache":
            set_setting("global_next_match_json", "")
            set_setting("global_next_match_fetch_ts", "")
            await safe_edit_text(callback_query.message, "✅ API keshi tozalandi. Keyingi so'rov yangi ma'lumot oladi.", reply_markup=_match_menu(), tag="ap:match_clear_cache")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:note:clear":
            set_setting("manual_next_match_note", "")
            await safe_edit_text(callback_query.message, "🧹 Note tozalandi.", reply_markup=_match_menu(), tag="ap:match_note_clear")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:extra:clear":
            set_setting("manual_next_match_extra_json", "")
            await safe_edit_text(callback_query.message, "🧹 Manual qo‘shimcha tozalandi.", reply_markup=_match_menu(), tag="ap:match_extra_clear")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:rem":
            enabled = str(get_setting("reminders_enabled", "1")) == "1"
            offsets_raw = get_setting("reminder_offsets", "[24,12,1]") or "[24,12,1]"
            await safe_edit_text(
                callback_query.message,
                "⏰ Reminder sozlamalari\n"
                f"Holat: {'yoqilgan' if enabled else 'o‘chirilgan'}\n"
                f"Offsetlar: {offsets_raw}",
                reply_markup=_reminder_kb(enabled),
                tag="ap:rem",
            )
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}match:rem:toggle":
            enabled = str(get_setting("reminders_enabled", "1")) == "1"
            set_setting("reminders_enabled", "0" if enabled else "1")
            enabled2 = not enabled
            offsets_raw = get_setting("reminder_offsets", "[24,12,1]") or "[24,12,1]"
            await safe_edit_text(
                callback_query.message,
                "⏰ Reminder sozlamalari\n"
                f"Holat: {'yoqilgan' if enabled2 else 'o‘chirilgan'}\n"
                f"Offsetlar: {offsets_raw}",
                reply_markup=_reminder_kb(enabled2),
                tag="ap:rem_toggle",
            )
            await safe_answer_callback(callback_query, "Saqlangan")
            return

        if data.startswith(f"{AP_PREFIX}match:rem:") and data.split(":")[-1].isdigit():
            offset = int(data.split(":")[-1])
            offsets_raw = get_setting("reminder_offsets", "[24,12,1]") or "[24,12,1]"
            try:
                offsets = json.loads(offsets_raw)
                offsets = [int(x) for x in offsets]
            except Exception:
                offsets = [24, 12, 1]

            if offset in offsets:
                offsets = [x for x in offsets if x != offset]
            else:
                offsets.append(offset)

            offsets = sorted({int(x) for x in offsets if int(x) > 0}, reverse=True)
            set_setting("reminder_offsets", json.dumps(offsets, ensure_ascii=False))

            enabled = str(get_setting("reminders_enabled", "1")) == "1"
            await safe_edit_text(
                callback_query.message,
                "⏰ Reminder sozlamalari\n"
                f"Holat: {'yoqilgan' if enabled else 'o‘chirilgan'}\n"
                f"Offsetlar: {json.dumps(offsets)}",
                reply_markup=_reminder_kb(enabled),
                tag="ap:rem_offsets",
            )
            await safe_answer_callback(callback_query, "Saqlangan")
            return

        if data == f"{AP_PREFIX}stats":
            st = get_stats()
            an = get_analytics(limit=5)
            bc_clicks = an.get("broadcast_clicks") or []
            bc_lines = ""
            if bc_clicks:
                bc_lines = "\n📈 CTR (clicks) last:\n" + "\n".join([f"#{bid}: {c}" for bid, c in bc_clicks[:5]])
            
            top_btns = an.get("top_buttons") or []
            btn_lines = "\n\n🔘 Top tugmalar:\n" + "\n".join([f"• {name}: {count}" for name, count in top_btns])

            text = (
                "📊 Statistika\n"
                f"👥 Jami: {st['total']}\n"
                f"✅ Approved: {st['approved']}\n"
                f"⏳ Pending: {st['pending']}\n"
                f"❌ Rejected: {st['rejected']}\n"
                f"🚫 Banned: {st['banned']}\n"
                f"🟢 Aktiv (7d): {st['active_7d']}\n"
                f"🆕 Oxirgi 24h: {st['last_24h_added']}\n"
                f"🔔 Obunachilar: {st['subscribed']}"
                f"\n\n⌛ Peak hour: {an.get('peak_hour') or '—'}"
                f"\n⭐ Top command: {an.get('top_command') or '—'}"
                f"{bc_lines}"
                f"{btn_lines}"
            )
            await safe_edit_text(callback_query.message, text, reply_markup=_back_kb("home"), tag="ap:stats")
            await safe_answer_callback(callback_query)
            return

        if data == f"{AP_PREFIX}roles":
            if role != ROLE_SUPER_ADMIN:
                await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                return
            await safe_edit_text(
                callback_query.message,
                "🧩 Rollar:\n`<tg_id> moderator` yoki `<tg_id> user` formatida yuboring.",
                parse_mode="Markdown",
                reply_markup=_back_kb("home"),
                tag="ap:roles",
            )
            await AdminStates.role_set.set()
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}u:view:"):
            parts = data.split(":")
            if len(parts) != 5:
                await safe_answer_callback(callback_query, "Noto‘g‘ri buyruq", show_alert=True)
                return
            uid = int(parts[3])
            page = int(parts[4])
            rows = search_users(str(uid), limit=1)
            if not rows:
                await safe_answer_callback(callback_query, "Topilmadi", show_alert=True)
                return
            tg_id2, first_name, username, phone, registered_at, approval_status, banned, last_seen = rows[0]
            banned = bool(banned)
            target_role = get_role(tg_id2)
            text = (
                "👤 User\n"
                f"🆔 {tg_id2}\n"
                f"👤 Ism: {first_name}\n"
                f"🔗 Username: @{username or 'yo‘q'}\n"
                f"📞 Tel: {phone or 'yo‘q'}\n"
                f"🗓 Reg: {registered_at}\n"
                f"✅ Approval: {approval_status or 'approved'}\n"
                f"🚫 Banned: {'ha' if banned else 'yo‘q'}\n"
                f"🟢 Last seen: {last_seen or '—'}"
            )
            kb = _user_actions_kb(
                tg_id2,
                role,
                approval_status,
                banned,
                back_cb=f"{AP_PREFIX}users:p:{page}",
                target_role=target_role,
            )
            await safe_edit_text(callback_query.message, text, reply_markup=kb, tag="ap:user_view")
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}u:"):
            # Actions need a selected user: show confirm
            parts = data.split(":")
            if len(parts) != 4:
                await safe_answer_callback(callback_query, "Noto‘g‘ri buyruq", show_alert=True)
                return
            action, uid = parts[2], parts[3]
            if action == "toggle_approval":
                rows = search_users(str(uid), limit=1)
                if not rows:
                    await safe_answer_callback(callback_query, "Topilmadi", show_alert=True)
                    return
                approval_status = rows[0][5]
                cur = approval_status or "approved"
                new_status = "pending" if cur == "approved" else "approved"
                await safe_edit_text(
                    callback_query.message,
                    f"❓ Xizmat ruxsatini o'zgartirasizmi?\n\n{uid}\n{cur} → {new_status}",
                    reply_markup=_confirm_action_kb("toggle_approval", int(uid)),
                    tag="ap:confirm_approval",
                )
                await safe_answer_callback(callback_query)
                return
            if action == "toggle_role":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                cur = get_role(int(uid))
                new_role = ROLE_USER if cur == ROLE_MODERATOR else ROLE_MODERATOR
                await safe_edit_text(
                    callback_query.message,
                    f"❓ Statusni o'zgartirasizmi?\n\n{uid}\n{cur} → {new_role}",
                    reply_markup=_confirm_action_kb("toggle_role", int(uid)),
                    tag="ap:confirm_role",
                )
                await safe_answer_callback(callback_query)
                return
            if action == "delete":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                await safe_edit_text(
                    callback_query.message,
                    f"⚠️ Diqqat! User butunlay DB dan o‘chiriladi.\n\nTasdiqlaysizmi: `{uid}`",
                    parse_mode="Markdown",
                    reply_markup=_confirm_action_kb("delete", int(uid)),
                    tag="ap:confirm_delete",
                )
                await safe_answer_callback(callback_query)
                return
            await safe_edit_text(
                callback_query.message,
                f"❓ Tasdiqlaysizmi: `{action}` → `{uid}`",
                parse_mode="Markdown",
                reply_markup=_confirm_action_kb(action, int(uid)),
                tag="ap:confirm_generic",
            )
            await safe_answer_callback(callback_query)
            return

        if data.startswith(f"{AP_PREFIX}do:"):
            _, _, action, uid_str = data.split(":", 3)
            uid = int(uid_str)
            if action == "toggle_approval":
                rows = search_users(str(uid), limit=1)
                cur = (rows[0][5] if rows else None) or "approved"
                new_status = "pending" if cur == "approved" else "approved"
                set_approval_status(uid, new_status, decided_by=tg_id)
                await safe_edit_text(
                    callback_query.message,
                    f"✅ Xizmat ruxsati yangilandi: {new_status}",
                    reply_markup=_users_menu(role),
                    tag="ap:do_toggle_approval",
                )
                await safe_answer_callback(callback_query)
                return
            if action == "toggle_role":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                cur = get_role(uid)
                new_role = ROLE_USER if cur == ROLE_MODERATOR else ROLE_MODERATOR
                set_role(uid, new_role, granted_by=tg_id)
                await safe_edit_text(
                    callback_query.message,
                    f"✅ Status yangilandi: {new_role}",
                    reply_markup=_users_menu(role),
                    tag="ap:do_toggle_role",
                )
                await safe_answer_callback(callback_query)
                return
            if action == "ban":
                set_ban(uid, True, reason="Admin panel", banned_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ Ban qilindi.", reply_markup=_users_menu(role), tag="ap:ban")
            elif action == "unban":
                set_ban(uid, False, banned_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ Unban qilindi.", reply_markup=_users_menu(role), tag="ap:unban")
            elif action == "approve":
                set_approval_status(uid, "approved", decided_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ Ruxsat berildi.", reply_markup=_users_menu(role), tag="ap:approve")
            elif action == "revoke":
                set_approval_status(uid, "pending", decided_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ Ruxsat olib qo‘yildi (pending).", reply_markup=_users_menu(role), tag="ap:revoke")
            elif action == "unsub":
                set_subscription(uid, False)
                await safe_edit_text(callback_query.message, "✅ Majburiy unsubscribe qilindi.", reply_markup=_users_menu(role), tag="ap:unsub")
            elif action == "mod":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                set_role(uid, ROLE_MODERATOR, granted_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ Moderator qilindi.", reply_markup=_users_menu(role), tag="ap:mod")
            elif action == "user":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                set_role(uid, ROLE_USER, granted_by=tg_id)
                await safe_edit_text(callback_query.message, "✅ User qilindi.", reply_markup=_users_menu(role), tag="ap:user")
            elif action == "delete":
                if role != ROLE_SUPER_ADMIN:
                    await safe_answer_callback(callback_query, "Faqat Super Admin", show_alert=True)
                    return
                try:
                    delete_user(uid)
                except Exception as e:
                    await safe_edit_text(
                        callback_query.message,
                        f"❗ O‘chirishda xatolik: {e}", reply_markup=_users_menu(role)
                    )
                    await safe_answer_callback(callback_query)
                    return
                try:
                    await safe_send_message(bot, uid, "🗑 Sizning profilingiz admin tomonidan o‘chirildi.", tag="ap:user_deleted")
                except Exception:
                    pass
                await safe_edit_text(
                    callback_query.message,
                    f"✅ User o‘chirildi: {uid}", reply_markup=_users_menu(role)
                )
            else:
                await safe_edit_text(callback_query.message, "⚠️ Noma'lum amal.", reply_markup=_users_menu(role), tag="ap:unknown")
            await safe_answer_callback(callback_query)
            return

        await safe_answer_callback(callback_query)

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.user_search,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_user_search(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        q = message.text.strip()
        rows = search_users(q, limit=8)
        if not rows:
            await message.answer("Topilmadi. Yana urinib ko‘ring yoki /admin", reply_markup=_back_kb("users"))
            return

        # Show first match details
        tg_id, first_name, username, phone, registered_at, approval_status, banned, last_seen = rows[0]
        banned = bool(banned)
        text = (
            "👤 User\n"
            f"🆔 {tg_id}\n"
            f"👤 Ism: {first_name}\n"
            f"🔗 Username: @{username or 'yo‘q'}\n"
            f"📞 Tel: {phone or 'yo‘q'}\n"
            f"🗓 Reg: {registered_at}\n"
            f"✅ Approval: {approval_status or 'approved'}\n"
            f"🚫 Banned: {'ha' if banned else 'yo‘q'}\n"
            f"🟢 Last seen: {last_seen or '—'}"
        )
        role = _effective_role(message.from_user.id)
        await message.answer(text, reply_markup=_user_actions_kb(tg_id, role, approval_status, banned))

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_schedule,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_broadcast_when_manual(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        raw = (message.text or "").strip()
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d %H:%M")
        except Exception:
            await message.answer("Format xato. `YYYY-MM-DD HH:MM`", parse_mode="Markdown")
            return
        bc = (await state.get_data()).get("bc", {})
        bc["run_at"] = dt.strftime("%Y-%m-%d %H:%M:%S")
        await state.update_data(bc=bc)
        await message.answer(
            "Kontent turini tanlang:",
            reply_markup=_content_type_kb()
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_content,
        content_types=types.ContentTypes.ANY,
    )
    async def admin_broadcast_content(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        bc = (await state.get_data()).get("bc", {})
        segment = bc.get("segment") or "all"
        run_at = bc.get("run_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        payload: dict = {}
        if message.photo:
            photo_file_id = message.photo[-1].file_id
            caption = message.caption or ""
            
            # Agar caption bo'lmasa, alohida so'raymiz (qulaylik uchun)
            if not caption:
                bc["temp_photo_id"] = photo_file_id
                await state.update_data(bc=bc)
                await AdminStates.broadcast_photo_caption.set()
                await message.answer(
                    "📸 Rasm qabul qilindi.\n\nEndi rasm ostiga yoziladigan matnni yuboring (HTML format ishlaydi).\nAgar matn kerak bo'lmasa, `-` belgisini yuboring.",
                    parse_mode="Markdown",
                    reply_markup=_back_kb("bc")
                )
                return

            payload = {"created_by": message.from_user.id, "type": "photo", "photo_file_id": photo_file_id, "text": caption}
        elif message.text:
            payload = {"created_by": message.from_user.id, "type": "text", "text": message.text or ""}
        else:
            await message.answer("Iltimos, matn yoki rasm yuboring.")
            return

        broadcast_id = create_broadcast(message.from_user.id, run_at, segment, payload, status="draft")
        await state.update_data(bc={**bc, "broadcast_id": broadcast_id})
        await AdminStates.broadcast_buttons.set()

        await message.answer(
            "Tugmalar (ixtiyoriy).\n"
            "Har qatorda: `Text | url` yoki `Text | callback`\n"
            "Misol:\n"
            "`Sayt | https://realmadrid.com`\n"
            "`Ok | callback`\n\n"
            "Agar tugma kerak bo‘lmasa: `-` yuboring.",
            parse_mode="Markdown",
            reply_markup=_back_kb("bc"),
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_photo_caption,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_broadcast_photo_caption(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return

        bc = (await state.get_data()).get("bc", {})
        photo_id = bc.get("temp_photo_id")
        if not photo_id:
            await message.answer("Xatolik: Rasm topilmadi. Boshqatdan boshlang.", reply_markup=_back_kb("bc"))
            return

        text = (message.text or "").strip()
        if text == "-":
            text = ""

        payload = {"created_by": message.from_user.id, "type": "photo", "photo_file_id": photo_id, "text": text}
        
        segment = bc.get("segment") or "all"
        run_at = bc.get("run_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        broadcast_id = create_broadcast(message.from_user.id, run_at, segment, payload, status="draft")
        
        # Clean temp
        bc.pop("temp_photo_id", None)
        await state.update_data(bc={**bc, "broadcast_id": broadcast_id})
        await AdminStates.broadcast_buttons.set()

        await message.answer(
            "Tugmalar (ixtiyoriy).\n"
            "Har qatorda: `Text | url` yoki `Text | callback`\n"
            "Misol:\n"
            "`Sayt | https://realmadrid.com`\n"
            "`Ok | callback`\n\n"
            "Agar tugma kerak bo‘lmasa: `-` yuboring.",
            parse_mode="Markdown",
            reply_markup=_back_kb("bc"),
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_buttons,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_broadcast_buttons(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return

        bc = (await state.get_data()).get("bc", {})
        broadcast_id = bc.get("broadcast_id")
        if not broadcast_id:
            await state.finish()
            await message.answer("Draft topilmadi. /admin")
            return

        raw = (message.text or "").strip()
        buttons: list[dict] = []
        if raw != "-":
            for idx, line in enumerate(raw.splitlines(), start=1):
                line = line.strip()
                if not line or "|" not in line:
                    continue
                text, target = [p.strip() for p in line.split("|", 1)]
                if not text or not target:
                    continue
                if target.lower() == "callback":
                    buttons.append({"text": text, "kind": "callback", "id": str(idx)})
                else:
                    buttons.append({"text": text, "kind": "url", "url": target})

        row = get_broadcast(broadcast_id)
        if not row:
            await state.finish()
            await message.answer("Draft topilmadi. /admin")
            return

        payload = json.loads(row[3])
        payload["buttons"] = buttons
        update_broadcast(broadcast_id, payload_json=json.dumps(payload, ensure_ascii=False))

        # Preview
        kb = _build_broadcast_keyboard(broadcast_id, buttons)
        if payload.get("type") == "photo":
            photo_id = payload.get("photo_file_id")
            if not photo_id:
                await message.answer("❗ Rasm topilmadi. Qaytadan yuboring.")
                return
            await safe_send_photo(
                bot,
                message.from_user.id,
                photo_id,
                caption=payload.get("text") or "",
                reply_markup=kb,
                tag="ap:bc_preview",
            )
        elif payload.get("type") == "poll":
            await safe_send_poll(
                bot,
                message.from_user.id,
                question=payload.get("question", "?"),
                options=payload.get("options", []),
                reply_markup=kb,
                tag="ap:bc_preview",
            )
        else:
            await safe_send_message(
                bot,
                message.from_user.id,
                payload.get("text") or "",
                reply_markup=kb,
                tag="ap:bc_preview",
            )
        await message.answer(
            f"Preview tayyor. Broadcast #{broadcast_id} yuborilsinmi?",
            reply_markup=_confirm_kb(broadcast_id),
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_poll_question,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_broadcast_poll_question(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        question = (message.text or "").strip()
        if not question or len(question) > 300:
            await message.answer("Savol matni bo'sh bo'lmasligi va 300 belgidan oshmasligi kerak.")
            return

        bc = (await state.get_data()).get("bc", {})
        bc["poll_question"] = question
        await state.update_data(bc=bc)
        await AdminStates.broadcast_poll_options.set()
        await message.answer("Variantlarni yuboring (har biri yangi qatorda, 2 tadan 10 tagacha):", reply_markup=_back_kb("bc"))

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.broadcast_poll_options,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_broadcast_poll_options(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return

        options = [opt.strip() for opt in (message.text or "").splitlines() if opt.strip()]
        if not (2 <= len(options) <= 10):
            await message.answer("Variantlar soni 2 tadan 10 tagacha bo'lishi kerak.")
            return

        if any(len(opt) > 100 for opt in options):
            await message.answer("Har bir variant 100 belgidan oshmasligi kerak.")
            return

        bc = (await state.get_data()).get("bc", {})
        question = bc.get("poll_question")
        if not question:
            await state.finish()
            await message.answer("Xatolik: Savol topilmadi. Boshqatdan boshlang.", reply_markup=_back_kb("bc"))
            return

        payload = {
            "created_by": message.from_user.id,
            "type": "poll",
            "question": question,
            "options": options,
        }

        segment = bc.get("segment") or "all"
        run_at = bc.get("run_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        broadcast_id = create_broadcast(message.from_user.id, run_at, segment, payload, status="draft")

        await state.update_data(bc={**bc, "broadcast_id": broadcast_id})
        await AdminStates.broadcast_buttons.set()

        await message.answer(
            "Tugmalar (ixtiyoriy).\n"
            "Har qatorda: `Text | url` yoki `Text | callback`\n"
            "Misol:\n"
            "`Sayt | https://realmadrid.com`\n"
            "`Ok | callback`\n\n"
            "Agar tugma kerak bo‘lmasa: `-` yuboring.",
            parse_mode="Markdown",
            reply_markup=_back_kb("bc"),
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.match_note,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_set_note(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        set_setting("manual_next_match_note", message.text.strip())
        await state.finish()
        await message.answer("✅ Note saqlandi. /admin → Match orqali ko‘ring.")

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.match_extra_opponent,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_match_extra_opponent(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        opponent = (message.text or "").strip()
        if not opponent:
            await message.answer("Raqib nomini kiriting.")
            return
        await state.update_data(match_extra={"opponent": opponent})
        await AdminStates.match_extra_league.set()
        await message.answer("2/3 Qaysi liga? (masalan: La Liga)")

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.match_extra_league,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_match_extra_league(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        league = (message.text or "").strip()
        if not league:
            await message.answer("Liga nomini kiriting.")
            return
        data = (await state.get_data()).get("match_extra", {})
        data["league"] = league
        await state.update_data(match_extra=data)
        await AdminStates.match_extra_datetime.set()
        await message.answer("3/3 Vaqti qachon? `YYYY-MM-DD HH:MM` (Toshkent vaqti)", parse_mode="Markdown")

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.match_extra_datetime,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_match_extra_datetime(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        raw = (message.text or "").strip()
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d %H:%M")
        except Exception:
            await message.answer("Format xato. `YYYY-MM-DD HH:MM`", parse_mode="Markdown")
            return

        data = (await state.get_data()).get("match_extra", {})
        data["datetime"] = dt.strftime("%Y-%m-%d %H:%M")
        set_setting("manual_next_match_extra_json", json.dumps(data, ensure_ascii=False))
        await state.finish()
        await message.answer(
            "✅ Manual qo‘shimcha saqlandi.\n\n"
            f"🆚 Real Madrid — {data.get('opponent')}\n"
            f"🏆 {data.get('league')}\n"
            f"🕒 {data.get('datetime')} (Toshkent vaqti bilan)\n\n"
            "Endi bu ma’lumot API natijasining pastiga `\\n\\n` bilan qo‘shiladi.",
        )

    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.set_motm,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_set_motm(message: types.Message, state: FSMContext):
        if not _is_admin(message.from_user.id):
            await state.finish()
            return
        
        player_name = (message.text or "").strip()
        if not player_name:
            await message.answer("Iltimos, o'yinchi nomini kiriting.")
            return

        async def _fetch_last_match_admin():
            async with aiohttp.ClientSession() as session:
                url = f"https://api.football-data.org/v4/teams/{config.REAL_MADRID_TEAM_ID}/matches"
                params = {"status": "FINISHED", "limit": 10}
                headers = {"X-Auth-Token": config.FOOTBALL_DATA_TOKEN}
                try:
                    async with session.get(url, params=params, headers=headers) as r:
                        if r.status == 200:
                            data = await r.json()
                            matches = data.get("matches", [])
                            if matches:
                                # API returns matches sorted by date (oldest -> newest), so take the last one
                                return matches[-1]
                except Exception as e:
                    print(f"Error fetching last match in admin: {e}")
                return None
        
        last_match = await _fetch_last_match_admin()

        if not last_match or not last_match.get("id"):
            await message.answer("O'tgan o'yin topilmadi. API bilan muammo bo'lishi mumkin.")
            await state.finish()
            return
        
        match_id = last_match["id"]
        set_setting(f"motm_last_match_{match_id}", player_name)
        await state.finish()
        await message.answer(f"✅ O'tgan o'yin uchun MOTM saqlandi: {player_name}\nID: {match_id}")


    @dp.message_handler(
        lambda m: not (m.text and m.text.startswith("/")),
        state=AdminStates.role_set,
        content_types=types.ContentTypes.TEXT,
    )
    async def admin_set_role_cmd(message: types.Message, state: FSMContext):
        role = _effective_role(message.from_user.id)
        if role != ROLE_SUPER_ADMIN:
            await state.finish()
            return
        raw = (message.text or "").strip().split()
        if len(raw) != 2 or not raw[0].isdigit():
            await message.answer("Format: `<tg_id> moderator` yoki `<tg_id> user`", parse_mode="Markdown")
            return
        uid = int(raw[0])
        new_role = raw[1].lower()
        if new_role in ("moderator", "mod"):
            set_role(uid, ROLE_MODERATOR, granted_by=message.from_user.id)
            await message.answer(f"✅ {uid} moderator qilindi.")
        elif new_role in ("user",):
            set_role(uid, ROLE_USER, granted_by=message.from_user.id)
            await message.answer(f"✅ {uid} user qilindi.")
        else:
            await message.answer("Noma'lum rol: moderator/user")
