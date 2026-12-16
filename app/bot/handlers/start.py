from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from app.bot import keyboards, texts

router = Router(name="start")


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message) -> None:
    await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu(review=message.chat.type == "private"))
