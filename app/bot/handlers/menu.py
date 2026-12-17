import logging
import re
from html import escape
import os

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from psycopg import AsyncConnection, Error

from app.bot import delivery, keyboards, preferences, texts
from app.bot.callbacks import MenuCb
from app.discovery.domain import Category, cutoff

router = Router(name="menu")
log = logging.getLogger(__name__)


def candidate_view(rows, offset, category=None):
    labels = {"LOCATION_MATCH": "2ГИС и Telegram совпали, дата не установлена",
              "NEW": "ожидает проверки", "INCOMPLETE": "мало данных",
              "RESEARCHING": "на проверке", "CONFLICT": "🔴 Требует проверки · есть противоречия"}
    title = category.value if category else "Кандидаты"
    lines = [f"🔍 {title} · {rows[0][3] if rows else 0}",
             "⚠️ Открытие пока не подтверждено."]
    for i, (name, address, status, _, *links) in enumerate(rows[:5], offset + 1):
        lines.append(f"{i}. {escape(name[:100])} · {labels[status]}\n"
                     f"{escape((address or 'Адрес неизвестен')[:150])}")
        if status == "LOCATION_MATCH" and links:
            map_id, post = links
            if (re.fullmatch(r"[0-9]+", map_id or "")
                    and re.fullmatch(r"https://t\.me/[a-zA-Z0-9_]+/[0-9]+", post or "")):
                lines[-1] += f'\n<a href="https://2gis.ru/firm/{map_id}">2ГИС</a> · <a href="{post}">Публикация</a>'
    return "\n\n".join(lines), keyboards.candidate_page(offset, len(rows) > 5, category)


async def display(message, text, markup, *, edit):
    if not edit:
        return await message.answer(text, reply_markup=markup)
    try:
        await message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in exc.message:
            raise


@router.message(F.chat.type == ChatType.PRIVATE, F.text.in_(keyboards.MENU_ACTIONS))
async def main_action(message: Message) -> None:
    await open_section(message, message.from_user.id, keyboards.MENU_ACTIONS[message.text], edit=False)


@router.callback_query(MenuCb.filter())
async def menu(call: CallbackQuery, callback_data: MenuCb) -> None:
    action = callback_data.action
    message = call.message
    chat = getattr(message, "chat", None)
    if not isinstance(message, Message) or (chat and chat.type != ChatType.PRIVATE):
        await call.answer("Откройте /menu в личном чате с ботом.")
        return
    await call.answer()
    await open_section(message, call.from_user.id, action, edit=True)


async def open_section(message: Message, user_id: int, action: str, *, edit: bool) -> None:
    if action == "home":
        return await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu())
    if action == "find":
        return await display(message, "Выберите категорию заведения.", keyboards.browse(), edit=edit)
    category = Category.__members__.get(action.removeprefix("show_")) if action.startswith("show_") else None
    url = os.getenv("DATABASE_URL")
    if not url:
        return await message.answer(texts.DB_ERROR)
    try:
        async with await AsyncConnection.connect(url, connect_timeout=5) as db:
            if action.startswith("candidates_"):
                key, _, page = action.removeprefix("candidates_").rpartition("_")
                target = Category.__members__.get(key)
                if (key and not target) or not (page.isascii() and page.isdigit() and len(page) <= 8):
                    return await message.answer("Откройте /menu")
                rows = await preferences.candidates(db, int(page), target)
                return await display(message, *candidate_view(rows, int(page), target), edit=edit)
            choices = await preferences.selected(db, user_id)
            if category or action == "today":
                today = preferences.local_now().date()
                reports = await preferences.daily(
                    db, {category} if category else choices, today,
                    since=cutoff(today) if category else today,
                )
                pending = await preferences.candidates(db, 0, category) if category else []
            elif action in ("archive", "stats"):
                text = await delivery.history(db, user_id, action == "stats")
                return await message.answer(text, reply_markup=keyboards.main_menu())
            elif action in ("broadcast", "enable", "disable"):
                enabled = await preferences.subscription(db, user_id, action)
                state = "включена" if enabled else "выключена"
                text = f"Ежедневная рассылка {state}.\nКатегории · " + ", ".join(
                    c.value for c in Category if c in choices)
                markup = keyboards.broadcast(bool(enabled))
            else:
                text = "Выберите категории. Изменения сохраняются сразу."
                if action == "all":
                    choices = set(Category)
                elif action in Category.__members__:
                    updated = choices ^ {Category[action]}
                    if updated:
                        choices = updated
                    else:
                        text = "Оставьте хотя бы одну категорию."
                await preferences.save(db, user_id, choices)
                markup = keyboards.categories(choices)
            await db.commit()
            if category or action == "today":
                sent = await delivery.show_cards(reports, message.answer)
                if pending:
                    text, markup = candidate_view(pending, 0, category)
                    await message.answer(text, reply_markup=markup)
                elif not sent:
                    await message.answer("По этому фильтру актуальных заведений пока нет.",
                                         reply_markup=keyboards.main_menu())
                return
        await display(message, text, markup, edit=edit)
    except Error as exc:
        log.error("Database failure %s", type(exc).__name__)
        await message.answer(texts.DB_ERROR)
    except TelegramAPIError as exc:
        log.warning("Telegram failure %s", type(exc).__name__)
        await message.answer("Не удалось завершить отправку. Попробуйте позже.")
