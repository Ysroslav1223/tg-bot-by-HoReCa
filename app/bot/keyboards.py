from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.callbacks import MenuCb


def main_menu() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🔎 Найти новые заведения", callback_data=MenuCb(action="find"))
    b.button(text="📋 Сегодняшняя подборка", callback_data=MenuCb(action="today"))
    b.button(text="📁 Архив", callback_data=MenuCb(action="archive"))
    b.button(text="📊 Статистика", callback_data=MenuCb(action="stats"))
    b.button(text="⚙️ Настройки", callback_data=MenuCb(action="settings"))
    b.button(text="🔔 Рассылка", callback_data=MenuCb(action="broadcast"))
    b.adjust(1, 1, 2, 2)
    return b.as_markup()
