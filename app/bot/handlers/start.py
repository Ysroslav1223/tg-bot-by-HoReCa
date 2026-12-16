from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from app.bot import keyboards, texts

router = Router(name="start")


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(message: Message) -> None:
    review = bool(message.from_user and keyboards.can_review(message.from_user.id, message.chat.type))
    await message.answer(texts.WELCOME, reply_markup=keyboards.main_menu(review))


@router.message(Command("myid"))
async def my_id(message: Message) -> None:
    if message.chat.type == "private" and message.from_user:
        await message.answer(f"Ваш Telegram ID: <code>{message.from_user.id}</code>")
