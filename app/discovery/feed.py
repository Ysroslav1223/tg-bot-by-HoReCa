"""Persist the public feed before advancing either pagination cursor."""
import logging
import re
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .telegram_public import channels, parse_page, possible_opening

log = logging.getLogger(__name__)


def initialize(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(4802105)")
        db.execute(Path(__file__).with_name("hybrid.sql").read_text(encoding="utf-8"))


def early(db, url, stamp, body):
    if not re.search(r"открываемся|скоро откро|в нов(?:ый|ое|ую) (?:ресторан|кафе|отель|кофейню)", body, re.I):
        return False
    if not re.search(r"ресторан|кафе|кофейн|отел|глэмпинг|гостиниц", body, re.I):
        return False
    db.execute("""
        INSERT INTO early_openings VALUES (%s,%s,%s)
        ON CONFLICT(url) DO UPDATE SET excerpt=excluded.excerpt
    """, (url, stamp, body[:1000]))
    return True


def sync_channel(db, client, name, since, pages, zone):
    # A busy channel may have more than one run's worth of unread pages.
    # Commit each page and its checkpoint together. Resume gaps before advancing latest.
    for index in range(pages):
        with db.transaction():
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("feed:" + name,))
            state = db.execute("""
                SELECT latest,backfill,gap,pending FROM channel_progress WHERE channel=%s
            """, (name,)).fetchone()
            latest, tail, gap, pending = state or (0, None, None, None)
            older = bool(state and not gap and index and tail)
            before = tail if older else gap
            params = {"before": before} if before else {}
            url = f"https://t.me/s/{name}"
            try:
                response = client.get(url, params=params)
            except httpx.TimeoutException:
                response = client.get(url, params=params)
            response.raise_for_status()
            rows, cursor = parse_page(response.text, name)
            if before and cursor and cursor >= before:
                raise ValueError("Pagination stalled")
            ids = [int(number) for number, _, _ in rows]
            days = [stamp.astimezone(zone).date() for _, stamp, _ in rows]
            if max(days) < since:
                cursor = None
            for number, stamp, body in rows:
                if stamp.astimezone(zone).date() < since:
                    continue
                if not early(db, f"https://t.me/{name}/{number}", stamp, body) and possible_opening(body):
                    db.execute("""
                        INSERT INTO channel_posts VALUES (%s,%s,%s,%s)
                        ON CONFLICT(channel,message_id) DO UPDATE SET body=excluded.body
                        WHERE channel_posts.body IS DISTINCT FROM excluded.body
                    """, (name, int(number), stamp, body[:4096]))
                else:
                    db.execute("DELETE FROM channel_posts WHERE channel=%s AND message_id=%s",
                               (name, int(number)))
            if not state or older:
                latest = latest or max(ids)
                tail = cursor
            elif min(ids) > latest and cursor:
                pending = pending or max(ids)
                gap = cursor
            else:
                latest = max(latest, pending or max(ids))
                gap = pending = None
            db.execute("""
                INSERT INTO channel_progress VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT(channel) DO UPDATE SET latest=excluded.latest,
                  backfill=excluded.backfill, gap=excluded.gap, pending=excluded.pending
            """, (name, latest, tail, gap, pending))
        if not gap and not tail:
            break


def cached_posts(db, since, pages, city="Калининград"):
    from .telegram import global_posts
    initialize(db)
    names = channels(os.getenv("TG_CHANNELS", ""))
    if not names:
        raise ValueError("TG_CHANNELS пуст")
    zone = ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))
    today = datetime.now(zone).date()
    failed = 0
    with httpx.Client(timeout=12) as client:
        for name in names:
            try:
                sync_channel(db, client, name, since, pages, zone)
            except (httpx.HTTPError, ValueError) as exc:
                failed += 1
                log.warning("@%s: %s, используем сохранённые публикации", name, type(exc).__name__)
    db.execute("DELETE FROM channel_posts WHERE (published AT TIME ZONE %s)::date < %s",
               (zone.key, since))
    rows = db.execute("""
        SELECT channel,message_id,published,body FROM channel_posts WHERE channel=ANY(%s)
          AND (published AT TIME ZONE %s)::date BETWEEN %s AND %s ORDER BY published DESC
    """, (names, zone.key, since, today))
    posts = {}
    for name, number, stamp, body in rows:
        url = f"https://t.me/{name}/{number}"
        posts[url] = {"url": url, "published": stamp.isoformat(), "text": body}
    db.execute("DELETE FROM early_openings WHERE published < %s", (since,))
    for url, post in global_posts(city, since).items():
        body = post["text"]
        stamp = datetime.fromisoformat(post["published"])
        if not since <= stamp.astimezone(zone).date() <= today:
            continue
        if not re.search(rf"\b{re.escape(city)}(?:е|а)?\b", body, re.I):
            continue
        if not early(db, url, stamp, body) and possible_opening(body):
            posts.setdefault(url, post)
    if not posts and failed == len(names):
        raise RuntimeError("Нет доступных лент")
    return posts
