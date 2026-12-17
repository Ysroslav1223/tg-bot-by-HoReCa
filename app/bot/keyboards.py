from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.callbacks import MenuCb
from app.discovery.domain import Category


MENU_ACTIONS = {
    "🔎 По категориям": "find",
    "⚙️ Мои категории": "settings",
    "🔔 Рассылка": "broadcast",
    "🔍 Найденные кандидаты": "preview_0",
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


def card_page(category: Category | None, index: int, total: int, pending: int = 0):
    builder = InlineKeyboardBuilder()
    prefix = f"show_{category.name}_" if category else "preview_"
    if index > 0:
        builder.button(text="← Назад", callback_data=MenuCb(action=f"{prefix}{index-1}"))
    if total > 1:
        builder.button(text=f"{index+1} / {total}", callback_data=MenuCb(action="position"))
    if index + 1 < total:
        builder.button(text="Далее →", callback_data=MenuCb(action=f"{prefix}{index+1}"))
    if pending:
        action = f"candidates_{category.name}_0" if category else "candidates_0"
        builder.button(text=f"На проверке · {pending}", callback_data=MenuCb(action=action))
    if category:
        builder.button(text="К категориям", callback_data=MenuCb(action="find"))
    else:
        builder.button(text="Обновить", callback_data=MenuCb(action="preview_0"))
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
    else:
        b.button(text="К открытиям за сегодня", callback_data=MenuCb(action="preview_0"))
    b.button(text="В меню", callback_data=MenuCb(action="home"))
    return b.as_markup()



def categories(choices: set[Category]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for category in Category:
        mark = "✅" if category in choices else "⬜"
        builder.button(text=f"{mark} {category.value}", callback_data=MenuCb(action=category.name))
    builder.button(text="Выбрать все", callback_data=MenuCb(action="all"))
    builder.button(text="Готово · к рассылке", callback_data=MenuCb(action="broadcast"))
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
    builder.button(text="🕒 Время уведомления", callback_data=MenuCb(action="clock"))
    builder.button(text="⚙️ Категории рассылки", callback_data=MenuCb(action="settings"))
    builder.button(text="Выключить" if enabled else "Включить",
                   callback_data=MenuCb(action="disable" if enabled else "enable"))
    builder.button(text="В меню", callback_data=MenuCb(action="home"))
    return builder.as_markup()


def clock(hours=None, tens=None):
    """Select any minute in three taps, with shortcuts for quarter hours."""
    b = InlineKeyboardBuilder()
    if hours is None:
        from app.bot.preferences import first_hour
        for h in range(first_hour(), 24):
            b.button(text=f"{h:02d}", callback_data=MenuCb(action=f"hour_{h:02d}"))
        count = 24 - first_hour()
        widths = [6] * (count // 6) + ([count % 6] if count % 6 else [])
    elif tens is None:
        for minute in ("00", "15", "30", "45"):
            b.button(text=f"{hours}:{minute}", callback_data=MenuCb(action=f"at_{hours}{minute}"))
        for digit in range(6):
            b.button(text=f"{digit}0–{digit}9", callback_data=MenuCb(action=f"min_{hours}{digit}"))
        b.button(text="← Выбрать час", callback_data=MenuCb(action="clock"))
        widths = [4, 3, 3, 1]
    else:
        for digit in range(10):
            b.button(text=f"{hours}:{tens}{digit}", callback_data=MenuCb(action=f"at_{hours}{tens}{digit}"))
        b.button(text="← Назад", callback_data=MenuCb(action=f"hour_{hours}"))
        widths = [3, 3, 2, 2, 1]
    b.button(text="К рассылке", callback_data=MenuCb(action="broadcast"))
    b.adjust(*widths, 1)
    return b.as_markup()
