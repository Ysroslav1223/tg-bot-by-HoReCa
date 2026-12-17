"""One daily run per local date. A session lock protects the entire job."""
import asyncio
import logging
import os
import sys
from datetime import time
from functools import partial

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from psycopg import AsyncConnection, Error

from app.bot import preferences
from app.bot.delivery import deliver

log = logging.getLogger(__name__)


async def run_agent():
    return await agent_process("--city-id", os.environ["AGENT_CITY_ID"],
                               "--city", os.getenv("AGENT_CITY", "Калининград"),
                               "--limit", os.getenv("AGENT_LIMIT", "12"),
                               "--ai-posts", os.getenv("AI_POST_LIMIT", "0"))


async def agent_process(*options):
    args = [sys.executable, "-m", "app.agent", *options]
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL,
                                               stderr=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(proc.wait(), timeout=7200)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def tick(bot, now, scheduled):
    if now.time() < scheduled:
        return
    day = now.date()
    async with await AsyncConnection.connect(os.environ["DATABASE_URL"], autocommit=True,
                                             connect_timeout=5) as db:
        cursor = await db.execute("SELECT pg_try_advisory_lock(4802104)")
        if not (await cursor.fetchone())[0]:
            return
        await db.execute("INSERT INTO bot_runs(day) VALUES (%s) ON CONFLICT DO NOTHING", (day,))
        cursor = await db.execute("SELECT agent_done, finished FROM bot_runs WHERE day=%s", (day,))
        agent_done, finished = await cursor.fetchone()
        if finished:
            return "finished"
        if not agent_done and os.getenv("RUN_AGENT") == "1":
            attempt = await db.execute("""
                UPDATE bot_runs SET attempts=attempts+1 WHERE day=%s AND attempts<2
                RETURNING attempts
            """, (day,))
            if not await attempt.fetchone():
                return
            result = await run_agent()
            if result:
                log.error("Agent failed with code %s, delivery postponed", result)
                return "failed"
            await db.execute("UPDATE bot_runs SET agent_done=true WHERE day=%s", (day,))
        cursor = await db.execute("SELECT user_id FROM user_categories WHERE subscribed_since IS NOT NULL")
        count = 0
        retry = False
        for (uid,) in await cursor.fetchall():
            async with db.transaction():
                choices = await preferences.selected(db, uid)
                since = await preferences.subscription(db, uid)
                if since is None:
                    continue
                reports = await preferences.daily(db, choices, day, uid, since)
            try:
                count += await deliver(db, uid, reports, partial(bot.send_message, uid), automatic=True)
            except TelegramForbiddenError:
                log.info("Unsubscribed blocked chat")
            except TelegramRetryAfter as exc:
                log.warning("Rate limited for %s seconds", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
                return
            except TelegramAPIError as exc:
                log.warning("Delivery failed (%s)", type(exc).__name__)
                retry = True
        if not retry:
            await db.execute("UPDATE bot_runs SET finished=true WHERE day=%s", (day,))
        log.info("Daily delivery %s, sent %d, retry %s", day, count, retry)
        return "retry" if retry else "delivered"


async def cycle(bot, scheduled):
    now = preferences.local_now()
    result = await tick(bot, now, scheduled)
    limit = int(os.getenv("CONTACT_LIMIT", "0"))
    if os.getenv("SCHEDULE_DRIVER") != "n8n" and limit > 0 and result in ("delivered", "finished"):
        async with await AsyncConnection.connect(os.environ["DATABASE_URL"], autocommit=True,
                                                 connect_timeout=5) as db:
            claim = await db.execute("""
                UPDATE bot_runs SET contacts_started=true WHERE day=%s AND finished
                AND NOT contacts_started RETURNING day
            """, (now.date(),))
            if await claim.fetchone():
                code = await agent_process("--contacts", "--limit", str(limit))
                log.info("Independent contact job exit code %s", code)
    return result or "idle"


async def run(bot):
    scheduled = time.fromisoformat(os.getenv("DAILY_TIME", "09:00"))
    if os.getenv("RUN_AGENT") == "1" and not os.getenv("AGENT_CITY_ID"):
        raise RuntimeError("Укажите AGENT_CITY_ID")
    if os.getenv("SCHEDULE_DRIVER", "python") == "n8n":
        from .automation import serve
        await serve(bot, scheduled)
        return
    while True:
        try:
            await cycle(bot, scheduled)
        except (Error, TimeoutError, OSError) as exc:
            log.error("Scheduled job failed (%s)", type(exc).__name__)
        await asyncio.sleep(60)
