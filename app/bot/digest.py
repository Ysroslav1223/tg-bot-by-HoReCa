"""One private message per day. Its buttons refer to the original selection."""
from collections import Counter
from html import escape

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from psycopg.types.json import Jsonb

from app.bot import preferences
from app.bot.callbacks import MenuCb
from app.bot.delivery import format_card
from app.discovery.domain import Category


def entry(report):
    place = report["place"]
    contact = bool(place.get("phone") or report["finding"].get("business_contact")
                   or any(v.get("value") and v.get("source", "").startswith("https://")
                          for k, v in (report.get("public_contacts") or {}).items()
                          if k in ("Сотрудничество", "Телефон", "Почта", "Сайт", "Telegram", "ВКонтакте")))
    return dict(text=format_card(report), category=report["finding"]["category"],
                contact=contact, probable=bool(report.get("probable")), city=place.get("city") or "")


def view(key, day, cards, mode="summary", index=0):
    kb = InlineKeyboardBuilder()

    def button(title, section, page=0):
        kb.button(text=title, callback_data=MenuCb(action=f"digest_{key}_{section}_{page}"))

    prefix = "Тестовая подборка\n" if not key else ""
    contacts = [c for c in cards if c["contact"]]
    if mode == "summary" or (mode == "contacts" and not contacts):
        counts = Counter(c["category"] for c in cards)
        probable = sum(c["probable"] for c in cards)
        cities = {c["city"] for c in cards if c["city"]}
        city = " · " + escape(next(iter(cities))[:80]) if len(cities) == 1 else ""
        lines = ["<b>Новые заведения HoReCa</b>", f"{day:%d.%m.%Y}{city}", "",
                 f"<b>Найдено заведений · {len(cards)}</b>"]
        for cat in Category:
            if counts[cat.value]:
                lines.append(f"{cat.value} · {counts[cat.value]}")
        lines.extend(["", f"Подтверждено · {len(cards)-probable}",
                      f"Требуют уточнения · {probable}", f"С контактами · {len(contacts)}"])
        button(f"Посмотреть все · {len(cards)}", "all")
        if contacts:
            button(f"Только с контактами · {len(contacts)}", "contacts")
        kb.adjust(1)
        return prefix + "\n".join(lines), kb.as_markup()
    selected = contacts if mode == "contacts" else cards
    index = min(index, len(selected)-1)
    label = "С контактами" if mode == "contacts" else "Все заведения"
    # Saved cards and menu previews include a coloured status marker.
    body = selected[index]["text"].removeprefix("🟢 ").removeprefix("🟡 ")
    text = f"{label} · {index+1} из {len(selected)}\n\n" + body
    if index:
        button("Назад", mode, index-1)
    if index+1 < len(selected):
        button("Далее", mode, index+1)
    button("К сводке", "summary")
    kb.adjust(2 if 0 < index < len(selected)-1 else 1, 1)
    return prefix + text, kb.as_markup()


async def load(db, uid, key):
    if not key:
        day = preferences.local_now().date()
        reports = await preferences.daily(db, await preferences.selected(db, uid), day)
        return day, [entry(report) for report in reports]
    row = await (await db.execute(
        "SELECT day,cards FROM bot_digests WHERE id=%s AND user_id=%s", (key, uid))).fetchone()
    return row or (None, [])


async def send_daily(db, uid, reports, send, day, due_at=None):
    if not reports:
        return 0
    cards = []
    ids = []
    async with db.transaction():
        choices = await preferences.selected(db, uid)
        if not await preferences.subscription(db, uid):
            return 0
        if due_at is not None:
            current = await db.execute("""
                SELECT 1 FROM user_categories WHERE user_id=%s
                  AND checked_on IS DISTINCT FROM %s AND (notify_at IS NULL OR notify_at<=%s)
            """, (uid, day, due_at))
            if not await current.fetchone():
                return 0
        if await (await db.execute("SELECT 1 FROM bot_digests WHERE user_id=%s AND day=%s",
                                   (uid, day))).fetchone():
            return 0
        for org, report in reports:
            try:
                card = entry(report)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if card["category"] not in choices:
                continue
            row = await db.execute("""
                INSERT INTO bot_deliveries(user_id,organization_id,title) VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING organization_id
            """, (uid, org, report["place"]["name"][:120]))
            if await row.fetchone():
                ids.append(org)
                cards.append(card)
        if not cards:
            return 0
        key, = await (await db.execute("""
            INSERT INTO bot_digests(user_id,day,cards) VALUES (%s,%s,%s) RETURNING id
        """, (uid, day, Jsonb(cards)))).fetchone()
        text, markup = view(key, day, cards)
    try:
        await send(text, reply_markup=markup, disable_web_page_preview=True)
    except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter) as exc:
        async with db.transaction():
            await db.execute("DELETE FROM bot_deliveries WHERE user_id=%s AND organization_id=ANY(%s)",
                             (uid, ids))
            await db.execute("DELETE FROM bot_digests WHERE id=%s", (key,))
            if isinstance(exc, TelegramForbiddenError):
                await preferences.subscription(db, uid, "disable")
        raise
    # Keep ambiguous failures reserved. Telegram may already have accepted the message.
    await db.execute("UPDATE bot_deliveries SET sent_at=now() WHERE user_id=%s AND organization_id=ANY(%s)",
                     (uid, ids))
    return 1
