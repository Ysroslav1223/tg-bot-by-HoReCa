import logging
import re
from html import escape
from datetime import time
import os

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, Message
from psycopg import AsyncConnection, Error

from app.bot import delivery, digest, keyboards, preferences, texts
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
        return await message.answer(text, reply_markup=markup, disable_web_page_preview=True)
    try:
        await message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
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
    if action == "position":
        return
    await open_section(message, call.from_user.id, action, edit=True)


async def open_section(message: Message, user_id: int, action: str, *, edit: bool) -> None:
    if action == "home":
        return await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu())
    if action == "find":
        return await display(message, "Выберите категорию заведения.", keyboards.browse(), edit=edit)
    zone = os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad")
    zone = "Калининград" if zone == "Europe/Kaliningrad" else escape(zone)
    if action == "clock":
        return await display(message, f"🕒 Выберите час · {zone}\nСбор начинается в {os.getenv('SEARCH_TIME', '00:00')}. На подготовку оставляем час. Если поиск затянется, сводка придёт после него.",
                             keyboards.clock(), edit=edit)
    if re.fullmatch(r"hour_([01][0-9]|2[0-3])", action):
        hour = action[-2:]
        return await display(message, f"Час · {hour}\nВыберите время или диапазон минут.",
                             keyboards.clock(hour), edit=edit)
    if re.fullmatch(r"min_([01][0-9]|2[0-3])[0-5]", action):
        return await display(message, f"Выберите точное время · {zone}",
                             keyboards.clock(action[-3:-1], action[-1]), edit=edit)
    if action.startswith("at_") and not re.fullmatch(r"at_([01][0-9]|2[0-3])[0-5][0-9]", action):
        return
    url = os.getenv("DATABASE_URL")
    if not url:
        return await message.answer(texts.DB_ERROR)
    try:
        async with await AsyncConnection.connect(url, connect_timeout=5) as db:
            if action.startswith("digest_"):
                match = re.fullmatch(r"digest_([0-9]{1,18})_(summary|all|contacts)_([0-9]{1,8})", action)
                if not match:
                    return
                key, mode, page = match.groups()
                day, cards = await digest.load(db, user_id, int(key))
                await db.commit()
                if not cards:
                    return await display(message, "Подборка недоступна." if int(key) else
                                         "За сегодня по вашим категориям пока нет заведений.",
                                         None, edit=edit)
                return await display(message, *digest.view(int(key), day, cards, mode, int(page)), edit=edit)
            if action.startswith("preview_"):
                page = action.removeprefix("preview_")
                if not re.fullmatch(r"[0-9]{1,8}", page):
                    return await message.answer("Откройте /menu")
                choices = await preferences.selected(db, user_id)
                reports = await preferences.daily(db, choices, preferences.local_now().date())
                pending = await preferences.candidates(db, 0)
                await db.commit()
                index = min(int(page), max(0, len(reports) - 1))
                text = "🔍 Кандидаты · за сегодня по вашим категориям пока нет готовых карточек."
                if reports:
                    try:
                        text = (f"🔍 Кандидаты · сегодня · {index + 1} из {len(reports)}\n\n"
                                + delivery.format_card(reports[index]))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        text = "Не удалось показать эту карточку."
                markup = keyboards.card_page(None, index, len(reports), pending[0][3] if pending else 0)
                return await display(message, text, markup, edit=edit)
            if action.startswith("show_"):
                name, _, page = action.removeprefix("show_").partition("_")
                category = Category.__members__.get(name)
                if not category or (page and not re.fullmatch(r"[0-9]{1,8}", page)):
                    return await message.answer("Откройте /menu")
                today = preferences.local_now().date()
                reports = await preferences.daily(db, {category}, today, since=cutoff(today))
                pending = await preferences.candidates(db, 0, category)
                await db.commit()
                if not reports and pending:
                    return await display(message, *candidate_view(pending, 0, category), edit=edit)
                index = min(int(page or 0), max(0, len(reports) - 1))
                markup = keyboards.card_page(category, index, len(reports), pending[0][3] if pending else 0)
                text = f"{category.value} · актуальных заведений пока нет."
                if reports:
                    try:
                        text = delivery.format_card(reports[index])
                    except (ValueError, KeyError, TypeError, AttributeError):
                        log.warning("Invalid card in %s at %s", name, index)
                        text = "Не удалось показать эту карточку."
                return await display(message, text, markup, edit=edit)
            if action.startswith("candidates_"):
                key, _, page = action.removeprefix("candidates_").rpartition("_")
                target = Category.__members__.get(key)
                if (key and not target) or not (page.isascii() and page.isdigit() and len(page) <= 8):
                    return await message.answer("Откройте /menu")
                rows = await preferences.candidates(db, int(page), target)
                return await display(message, *candidate_view(rows, int(page), target), edit=edit)
            choices = await preferences.selected(db, user_id)
            if action == "today":
                reports = await preferences.daily(db, choices, preferences.local_now().date())
            elif action in ("archive", "stats"):
                text = await delivery.history(db, user_id, action == "stats")
                return await message.answer(text, reply_markup=keyboards.main_menu())
            elif action in ("broadcast", "enable", "disable") or action.startswith("at_"):
                now = preferences.local_now()
                if action.startswith("at_"):
                    chosen = time(int(action[3:5]), int(action[5:]))
                    if chosen.hour < preferences.first_hour():
                        return await display(message, "Это время занято сбором данных. Выберите более поздний час или минуты.",
                                             keyboards.clock(), edit=edit)
                    await preferences.set_time(db, user_id, chosen, now)
                was_enabled = await preferences.subscription(db, user_id)
                enabled = await preferences.subscription(db, user_id, action)
                when = await preferences.delivery_time(db, user_id)
                if action == "enable" and not was_enabled and when <= now.time():
                    await db.execute("UPDATE user_categories SET checked_on=%s WHERE user_id=%s",
                                     (now.date(), user_id))
                state = "включена" if enabled else "выключена"
                text = (f"🔔 <b>Ежедневная рассылка {state}</b>\n\n"
                        f"🕒 {when:%H:%M} · {zone}\n"
                        "Категории · " + ", ".join(c.value for c in Category if c in choices)
                        + "\n\nОдна сводка в день, если есть новые заведения.")
                if action.startswith("at_"):
                    text += "\n\n✅ Время сохранено."
                    if not enabled:
                        text += " Нажмите «Включить», чтобы получать сводки."
                    elif when <= now.time():
                        text += " Выбранное время уже прошло. Следующая проверка завтра."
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
            if action == "today":
                sent = await delivery.show_cards(reports, message.answer)
                if not sent:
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
