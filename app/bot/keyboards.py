from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.callbacks import MenuCb
from app.discovery.domain import Category


MENU_ACTIONS = {
    "🔎 По категориям": "find",
    "⚙️ Мои категории": "settings",
    "🔔 Рассылка": "broadcast",
    "🔍 Найденные кандидаты": "candidates_0",
}


def main_menu() -> ReplyKeyboardMarkup:
    browse_button, settings, subscription, candidates = [
        KeyboardButton(text=label) for label in MENU_ACTIONS
    ]
    return ReplyKeyboardMarkup(
        keyboard=[[browse_button], [settings, subscription], [candidates]],
        resize_keyboard=True,
        is_persistent=True,
    )


def card_page(category: Category, index: int, total: int, pending: int = 0):
    builder = InlineKeyboardBuilder()
    prefix = f"show_{category.name}_"
    if index > 0:
        builder.button(text="← Назад", callback_data=MenuCb(action=f"{prefix}{index-1}"))
    if total > 1:
        builder.button(text=f"{index+1} / {total}", callback_data=MenuCb(action="position"))
    if index + 1 < total:
        builder.button(text="Далее →", callback_data=MenuCb(action=f"{prefix}{index+1}"))
    if pending:
        builder.button(text=f"Кандидаты · {pending}", callback_data=MenuCb(action=f"candidates_{category.name}_0"))
    builder.button(text="К категориям", callback_data=MenuCb(action="find"))
    navigation = 1 + (index > 0) + (index + 1 < total)
    builder.adjust(navigation if total > 1 else 1, 1)
    return builder.as_markup()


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
