from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from app.bot import keyboards, texts

router = Router(name="start")


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message) -> None:
    if message.chat.type != "private":
        await message.answer("Откройте личный чат с ботом.")
        return
    await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu())
