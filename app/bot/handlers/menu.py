import os
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Router
from aiogram.types import CallbackQuery, Message
from psycopg import AsyncConnection, Error

from app.bot import keyboards, preferences, texts
from app.bot.callbacks import MenuCb
from app.discovery.domain import Category

router = Router(name="menu")


def candidate_view(rows, offset, category=None):
    labels = {"NEW": "ожидает проверки", "INCOMPLETE": "мало данных",
              "RESEARCHING": "на проверке", "CONFLICT": "есть противоречия"}
    title = category.value if category else "Кандидаты"
    lines = [f"🔍 {title} · {rows[0][3] if rows else 0}",
             "⚠️ Открытие пока не подтверждено."]
    for i, (name, address, status, _) in enumerate(rows[:5], offset + 1):
        lines.append(f"{i}. {escape(name[:100])} · {labels[status]}\n"
                     f"{escape((address or 'Адрес неизвестен')[:150])}")
    return "\n\n".join(lines), keyboards.candidate_page(offset, len(rows) > 5, category)


def format_card(report: dict) -> str:
    place = report["place"]
    info = report["finding"]
    label = "🟡 Частично подтверждено" if report.get("probable") else "🟢 Подтверждено"
    opened = info.get("opened") or f"{info.get('opening_month')} (точный день неизвестен)"
    lines = [label, place["name"], info["category"], place["address"], f"Открытие {opened}",
             info.get("manager"), info.get("role"), info.get("business_contact"),
             *report["sources"][:2]]
    return "\n".join(escape(line[:500]) for line in lines if line)


@router.callback_query(MenuCb.filter())
async def menu(call: CallbackQuery, callback_data: MenuCb) -> None:
    action = callback_data.action
    message = call.message
    if not isinstance(message, Message):
        await call.answer("Откройте /menu")
        return
    if action == "home":
        review = message.chat.type == "private"
        await message.edit_text(texts.WELCOME, reply_markup=keyboards.main_menu(review))
        await call.answer()
        return
    if action == "find":
        await message.edit_text("Выберите категорию заведения.", reply_markup=keyboards.browse())
        await call.answer()
        return
    category = Category.__members__.get(action[5:]) if action.startswith("show_") else None
    key, _, page = action.removeprefix("candidates_").rpartition("_")
    page_category = Category.__members__.get(key)
    reviewing = action.startswith("candidates_") and page.isascii() and page.isdigit() and len(page) <= 8
    if reviewing and message.chat.type != "private":
        await call.answer("Откройте список в личном чате с ботом.", show_alert=True)
        return
    if reviewing and key and not page_category:
        await call.answer("Неизвестная категория.")
        return
    if not reviewing and not category and action not in {"settings", "today", "all", *Category.__members__}:
        await call.answer(texts.stub(action), show_alert=True)
        return

    url = os.getenv("DATABASE_URL")
    if not url:
        await call.answer("База данных ещё не настроена.", show_alert=True)
        return
    try:
        async with await AsyncConnection.connect(url, connect_timeout=5) as db:
            if reviewing:
                offset = int(page)
                rows = await preferences.candidates(db, offset, page_category)
                text, buttons = candidate_view(rows, offset, page_category)
                await call.answer()
                await message.edit_text(text, reply_markup=buttons)
                return
            user_id = call.from_user.id
            choices = await preferences.selected(db, user_id)
            if category or action == "today":
                if category:
                    choices = {category}
                today = datetime.now(timezone(timedelta(hours=3))).date()
                reports = await preferences.daily(db, choices, today)
                pending = (await preferences.candidates(db, 0, category)
                           if category and message.chat.type == "private" else [])
            elif action != "settings":
                if action == "all":
                    updated = set(Category)
                elif choices == set(Category):
                    updated = {Category[action]}
                else:
                    updated = choices ^ {Category[action]}
                if not updated or updated == choices:
                    await call.answer("Оставьте хотя бы одну категорию." if not updated else "Уже выбраны все.")
                    return
                choices = updated
                await preferences.save(db, user_id, choices)
    except Error:
        await call.answer("База данных недоступна. Попробуйте позже.", show_alert=True)
        return

    await call.answer()
    if category or action == "today":
        if not reports and not pending:
            label = category.value if category else "Мои категории"
            await message.answer(f"{label} · За сегодня пока нет новых заведений.")
        for report in reports:
            await message.answer(format_card(report))
        if pending:
            text, buttons = candidate_view(pending, 0, category)
            await message.answer(text, reply_markup=buttons)
    else:
        await message.edit_text("Выберите категории. Изменения сохраняются сразу.",
                                reply_markup=keyboards.categories(choices))
