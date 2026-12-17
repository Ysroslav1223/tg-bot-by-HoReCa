"""One daily run per local date. A session lock protects the entire job."""
import asyncio
import logging
import os
import subprocess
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
    # Psycopg requires SelectorEventLoop on Windows, which cannot spawn processes.
    if sys.platform == "win32":
        try:
            result = await asyncio.to_thread(subprocess.run, args, timeout=7200,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return result.returncode
        except subprocess.TimeoutExpired:
            return 124
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL,
                                               stderr=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(proc.wait(), timeout=7200)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def tick(bot, now, scheduled, *, enrich=False):
    if now.time() < time.fromisoformat(os.getenv("SEARCH_TIME", "00:00")):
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
        if not finished and not agent_done and os.getenv("RUN_AGENT") == "1":
            attempt = await db.execute("""
                UPDATE bot_runs SET attempts=attempts+1 WHERE day=%s AND attempts<2
                RETURNING attempts
            """, (day,))
            if not await attempt.fetchone():
                return
            try:
                result = await run_agent()
            except (TimeoutError, OSError):
                log.exception("Search failed")
                return "failed"
            if result:
                log.error("Agent failed with code %s, delivery postponed", result)
                return "failed"
            await db.execute("UPDATE bot_runs SET agent_done=true WHERE day=%s", (day,))
            agent_done = True
            log.info("Search complete for %s", day)
        if enrich:
            # Keep the session lock until contact lookup ends, including late restarts.
            await enrich_once(db, day)
            now = preferences.local_now()
            if now.date() != day:
                return "idle"
        # finished closes only the default batch. Personal times stay independent.
        cursor = await db.execute("""
            SELECT u.user_id FROM user_categories u
            WHERE subscribed_since IS NOT NULL AND subscribed_since <= %s
              AND (notify_at IS NOT NULL OR NOT %s)
              AND coalesce(notify_at, %s::time) <= %s::time
              AND checked_on IS DISTINCT FROM %s
              AND NOT EXISTS (SELECT FROM bot_digests d WHERE d.user_id=u.user_id AND d.day=%s)
            ORDER BY u.user_id
        """, (day, finished, scheduled, now.time(), day, day))
        due = await cursor.fetchall()
        if not due:
            if finished:
                return "finished"
            if now.time() < scheduled:
                return "ready" if agent_done else "idle"
        count = 0
        retry = False
        for (uid,) in due:
            async with db.transaction():
                choices = await preferences.selected(db, uid)
                since = await preferences.subscription(db, uid)
                when = await preferences.delivery_time(db, uid, scheduled)
                if since is None or when > now.time():
                    continue
                reports = await preferences.daily(db, choices, day, uid, since)
                if not reports:
                    await db.execute("UPDATE user_categories SET checked_on=%s WHERE user_id=%s", (day, uid))
                    continue
            try:
                count += await deliver(db, uid, reports, partial(bot.send_message, uid), automatic=True, day=day, due_at=now.time())
            except TelegramForbiddenError:
                log.info("Unsubscribed blocked chat")
            except TelegramRetryAfter as exc:
                log.warning("Rate limited for %s seconds", exc.retry_after)
                await asyncio.sleep(exc.retry_after)
                return
            except TelegramAPIError as exc:
                log.warning("Delivery failed (%s)", type(exc).__name__)
                retry = True
        if not retry and not finished and now.time() >= scheduled:
            await db.execute("UPDATE bot_runs SET finished=true WHERE day=%s", (day,))
        log.info("Daily delivery %s, sent %d, retry %s", day, count, retry)
        return "retry" if retry else "delivered"


async def enrich_once(db, day):
    limit = int(os.getenv("CONTACT_LIMIT", "0"))
    n8n = os.getenv("SCHEDULE_DRIVER") == "n8n"
    public = os.getenv("RUN_AGENT") == "1" and int(os.getenv("CONTACT_BATCH", "12")) > 0
    if not public and limit <= 0:
        return
    claim = await db.execute("""
        UPDATE bot_runs SET contacts_started=true WHERE day=%s
        AND NOT contacts_started RETURNING day
    """, (day,))
    if not await claim.fetchone():
        return
    from .contact_agent import stage
    if public:
        try:
            await asyncio.to_thread(stage, "public")
        except Exception:
            log.exception("Public contact job failed")
    if limit > 0:
        try:
            if n8n:
                await asyncio.to_thread(stage, "management")
            else:
                code = await agent_process("--contacts", "--limit", str(limit))
                log.info("Independent contact job exit code %s", code)
        except Exception:
            log.exception("Management contact job failed")


async def cycle(bot, scheduled):
    result = await tick(bot, preferences.local_now(), scheduled, enrich=True)
    return result or "idle"


async def run(bot):
    scheduled = time.fromisoformat(os.getenv("DAILY_TIME", "09:00"))
    search = time.fromisoformat(os.getenv("SEARCH_TIME", "00:00"))
    if search >= scheduled:
        raise RuntimeError("SEARCH_TIME должно быть раньше DAILY_TIME")
    log.info("Search %s, delivery %s, zone %s", search, scheduled, preferences.local_now().tzinfo)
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
        await asyncio.sleep(60 - preferences.local_now().second)
