from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def build_admin_approval_keyboard(tg_id: int) -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        InlineKeyboardButton(text="✅ Ruxsat berish", callback_data=f"admin:approve:{tg_id}"),  # pyright: ignore[reportArgumentType]
        InlineKeyboardButton(text="❌ Rad etish", callback_data=f"admin:reject:{tg_id}"),  # pyright: ignore[reportArgumentType]
    )
    return keyboard


def build_rerequest_keyboard() -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardMarkup()
    keyboard.add(
        InlineKeyboardButton(text="🔁 Qayta ruxsat so‘rash", callback_data="user:rerequest")  # pyright: ignore[reportArgumentType]
    )
    return keyboard
