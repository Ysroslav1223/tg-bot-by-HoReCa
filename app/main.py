import asyncio
import logging
import os
import sys

from psycopg import AsyncConnection, Error

from app.bot.factory import create_bot, create_dispatcher
from app.bot.preferences import initialize, local_now
from app.config import Config


async def main():
    config = Config.from_env()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    local_now()
    while True:
        try:
            async with await AsyncConnection.connect(os.environ["DATABASE_URL"], connect_timeout=5) as db:
                await initialize(db)
            break
        except Error as exc:
            logging.error("PostgreSQL unavailable (%s), retry in 10s", type(exc).__name__)
            await asyncio.sleep(10)
    async with create_bot(config.bot_token) as bot:
        if "--scheduler" in sys.argv:
            from app.scheduler import run
            await run(bot)
        else:
            await create_dispatcher().start_polling(bot, close_bot_session=False)


if __name__ == "__main__":
    factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=factory) as runner:
        runner.run(main())
