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


def format_card(report: dict) -> str:
    place = report["place"]
    info = report["finding"]
    lines = [place["name"], place["address"], f"Открытие {info['opened']}",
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
        await message.edit_text(texts.WELCOME, reply_markup=keyboards.main_menu())
        await call.answer()
        return
    if action not in {"settings", "today", "all", *Category.__members__}:
        await call.answer(texts.stub(action), show_alert=True)
        return

    url = os.getenv("DATABASE_URL")
    if not url:
        await call.answer("База данных ещё не настроена.", show_alert=True)
        return
    user_id = call.from_user.id
    try:
        async with await AsyncConnection.connect(url, connect_timeout=5) as db:
            choices = await preferences.selected(db, user_id)
            if action == "today":
                today = datetime.now(timezone(timedelta(hours=3))).date()
                reports = await preferences.daily(db, choices, today)
            elif action != "settings":
                updated = set(Category) if action == "all" else choices ^ {Category[action]}
                if not updated or updated == choices:
                    await call.answer("Оставьте хотя бы одну категорию." if not updated else "Уже выбраны все.")
                    return
                choices = updated
                await preferences.save(db, user_id, choices)
    except Error:
        await call.answer("База данных недоступна. Попробуйте позже.", show_alert=True)
        return

    await call.answer()
    if action == "today":
        if not reports:
            await message.answer("Сегодня новых заведений по вашим категориям пока нет.")
        for report in reports:
            await message.answer(format_card(report))
    else:
        await message.edit_text("Выберите категории. Изменения сохраняются сразу.",
                                reply_markup=keyboards.categories(choices))
