from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.callbacks import MenuCb
from app.discovery.domain import Category


def main_menu() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🔎 По категориям", callback_data=MenuCb(action="find"))
    b.button(text="📋 Сегодняшняя подборка", callback_data=MenuCb(action="today"))
    b.button(text="📁 Архив", callback_data=MenuCb(action="archive"))
    b.button(text="📊 Статистика", callback_data=MenuCb(action="stats"))
    b.button(text="⚙️ Мои категории", callback_data=MenuCb(action="settings"))
    b.button(text="🔔 Рассылка", callback_data=MenuCb(action="broadcast"))
    b.button(text="🔍 Найденные кандидаты", callback_data=MenuCb(action="candidates_0"))
    b.adjust(1, 1, 2, 2, 1)
    return b.as_markup()


def candidate_page(offset, more, category=None):
    b = InlineKeyboardBuilder()
    prefix = f"candidates_{category.name}_" if category else "candidates_"
    if offset:
        b.button(text="← Назад", callback_data=MenuCb(action=f"{prefix}{max(0, offset-5)}"))
    if more:
        b.button(text="Далее →", callback_data=MenuCb(action=f"{prefix}{offset+5}"))
    if category:
        b.button(text="К категориям", callback_data=MenuCb(action="find"))
    b.button(text="В меню", callback_data=MenuCb(action="home"))
    return b.as_markup()



def categories(choices: set[Category]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category in Category:
        mark = "✅" if category in choices else "⬜"
        builder.button(text=f"{mark} {category.value}", callback_data=MenuCb(action=category.name))
    builder.button(text="Выбрать все", callback_data=MenuCb(action="all"))
    builder.button(text="Готово", callback_data=MenuCb(action="home"))
    builder.adjust(2, 2, 1, 1)
    return builder.as_markup()



def browse() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category in Category:
        builder.button(text=category.value, callback_data=MenuCb(action=f"show_{category.name}"))
    builder.button(text="В меню", callback_data=MenuCb(action="home"))
    builder.adjust(2, 2, 1)
    return builder.as_markup()


def broadcast(enabled: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Выключить" if enabled else "Включить",
                   callback_data=MenuCb(action="disable" if enabled else "enable"))
    builder.button(text="В меню", callback_data=MenuCb(action="home"))
    return builder.as_markup()
