from aiogram import Router
from aiogram.types import CallbackQuery

from app.bot import texts
from app.bot.callbacks import MenuCb

router = Router(name="menu")


@router.callback_query(MenuCb.filter())
async def cb_stub(call: CallbackQuery, callback_data: MenuCb) -> None:
    """Заглушка для всех кнопок меню. Реальные разделы — отдельными файлами-роутерами."""
    await call.answer(texts.stub(callback_data.action), show_alert=True)
