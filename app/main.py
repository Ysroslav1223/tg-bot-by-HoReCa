from __future__ import annotations

import asyncio
import logging
import sys

from app.bot.factory import create_bot, create_dispatcher
from app.config import Config


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config = Config.from_env()
    bot = create_bot(config.bot_token)
    try:
        await create_dispatcher().start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
