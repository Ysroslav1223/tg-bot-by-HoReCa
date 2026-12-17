"""Reserve before sending. Telegram cannot deduplicate an ambiguous network retry."""
import asyncio
import logging
from datetime import date
from html import escape
from urllib.parse import quote, urlsplit

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from app.bot import preferences

log = logging.getLogger(__name__)


def format_card(report: dict) -> str:
    place, info = report["place"], report["finding"]
    if not isinstance(place["name"], str) or not place["name"].strip():
        raise ValueError("Нет названия")
    basis = report.get("basis")
    hint = report.get("opening_hint")
    if basis == "DGIS":
        start = date.fromisoformat(report["map_since"])
        opening = f"По фильтру 2ГИС с {start:%d.%m.%Y}. Точная дата неизвестна."
    elif hint:
        opening = f"Дата открытия не установлена. Публикация от {date.fromisoformat(hint):%d.%m.%Y}"
    elif info.get("opened"):
        opening = date.fromisoformat(info["opened"]).strftime("%d.%m.%Y")
    else:
        year, month = info["opening_month"].split("-")
        months = "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
        opening = f"{months[int(month) - 1]} {year}"

    def clean(text):
        return escape(str(text)[:300])

    label = "🟡 Частично подтверждено" if report.get("probable") else "🟢 Подтверждено"
    if basis:
        label = {"DGIS": "🟡 Новое по данным 2ГИС",
                 "TELEGRAM": "🟡 Новое по данным Telegram",
                 "BOTH": "🟢 Подтверждено двумя источниками"}[basis]
    elif hint:
        label = "🟡 Вероятно новое · название и адрес совпали"
    elif not info.get("opened"):
        opening += " (точный день неизвестен)"
    lines = [label, f"<b>{clean(place['name'])}</b> · {clean(info['category'])}",
             opening if hint or basis == "DGIS" else f"Открытие · {opening}"]
    for label, value in [("Адрес", place.get("address")), ("Телефон", place.get("phone")),
                         ("Руководитель", info.get("manager")), ("Должность", info.get("role")),
                         ("Деловой контакт", info.get("business_contact"))]:
        if value:
            lines.append(f"{label} · {clean(value)}")
    contacts = report.get("public_contacts") or {}
    for kind in ("Сотрудничество", "Телефон", "Почта", "Сайт", "Telegram", "ВКонтакте"):
        if kind not in contacts or (kind == "Телефон" and place.get("phone")):
            continue
        item = contacts[kind]
        value, source_url = item["value"], item["source"]
        if not source_url.startswith("https://"):
            continue
        if value.startswith("https://"):
            shown = f'<a href="{escape(value)}">{kind}</a>'
        else:
            shown = f"{kind} · {clean(value)}"
        lines.append(f'{shown} · <a href="{escape(source_url)}">источник</a>')
    links = []
    for url in dict.fromkeys(report["sources"]):
        if not isinstance(url, str) or len(url) > 800 or any(c.isspace() for c in url):
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme in ("https", "http") and parts.hostname:
                links.append(f'<a href="{escape(url)}">Источник {len(links)+1}</a>')
        except ValueError:
            continue
        if len(links) == 2:
            break
    if not links:
        raise ValueError("Нет ссылки на источник")
    if not contacts and not place.get("phone") and not info.get("business_contact") and basis:
        query = quote(" ".join(filter(None, (place["name"], place.get("city"), place.get("address")))))
        lines.append(f'<a href="https://yandex.ru/maps/?text={query}">Искать контакты на Яндекс Картах</a>')
    source = report.get("contact_source")
    if source and source.startswith(("https://", "http://")):
        links.append(f'<a href="{escape(source)}">Деловой контакт</a>')
    return "\n".join([*lines, "  ·  ".join(links)])


async def show_cards(reports, send):
    """Manual browsing never reserves a delivery or changes subscription history."""
    sent = 0
    for report in reports:
        try:
            text = format_card(report)
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning("Invalid report in category preview")
            continue
        if sent:
            await asyncio.sleep(1.05)
        await send(text, disable_web_page_preview=True)
        sent += 1
    return sent


async def deliver(db, user_id, reports, send, *, automatic=False):
    sent = 0
    for org, report in reports:
        try:
            text = format_card(report)
        except (ValueError, KeyError, TypeError, AttributeError):
            log.warning("Invalid report %s", org)
            continue
        if sent:
            await asyncio.sleep(1.05)
        async with db.transaction():
            if automatic:
                choices = await preferences.selected(db, user_id)
                if not await preferences.subscription(db, user_id):
                    break
                if report["finding"]["category"] not in choices:
                    continue
            reserved = await db.execute("""
                INSERT INTO bot_deliveries(user_id,organization_id,title) VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING organization_id
            """, (user_id, org, report["place"]["name"][:120]))
            if not await reserved.fetchone():
                continue
        try:
            await send(text, disable_web_page_preview=True)
        except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter) as exc:
            # Explicit refusal is safe to retry. Unknown outcomes stay reserved.
            async with db.transaction():
                await db.execute("DELETE FROM bot_deliveries WHERE user_id=%s AND organization_id=%s",
                                 (user_id, org))
                if isinstance(exc, TelegramForbiddenError):
                    await preferences.subscription(db, user_id, "disable")
            raise
        async with db.transaction():
            await db.execute("""UPDATE bot_deliveries SET sent_at=now()
                                WHERE user_id=%s AND organization_id=%s""", (user_id, org))
        sent += 1
    return sent


async def history(db, user_id, stats=False):
    if stats:
        cursor = await db.execute("""
            SELECT count(*), max(sent_at) FROM bot_deliveries
            WHERE user_id=%s AND sent_at IS NOT NULL
        """, (user_id,))
        count, last = await cursor.fetchone()
        return f"Получено заведений · {count}" + (
            f"\nПоследняя отправка · {last.astimezone(preferences.local_now().tzinfo):%d.%m.%Y}" if last else "")
    if not (await (await db.execute("SELECT to_regclass('organizations')")).fetchone())[0]:
        return "Архив пока пуст."
    cursor = await db.execute("""
        SELECT d.title, d.sent_at, o.payload FROM bot_deliveries d
        LEFT JOIN organizations o ON o.id=d.organization_id AND NOT o.demo
          AND o.status IN ('VERIFIED','PROBABLE')
        WHERE d.user_id=%s AND d.sent_at IS NOT NULL
        ORDER BY d.sent_at DESC LIMIT 10
    """, (user_id,))
    zone = preferences.local_now().tzinfo
    lines = []
    for name, when, payload in await cursor.fetchall():
        line = f"{when.astimezone(zone):%d.%m.%Y} · {escape(name[:100])}"
        if payload:
            fields = payload.get("public_contacts") or {}
            contact = (payload.get("finding") or {}).get("business_contact")
            source = payload.get("contact_source")
            for kind in ("Сотрудничество", "Телефон", "Почта", "Telegram", "ВКонтакте", "Сайт"):
                if not contact and kind in fields:
                    contact, source = fields[kind]["value"], fields[kind]["source"]
            if contact and source and source.startswith("https://"):
                line += f'\n<a href="{escape(source)}">{escape(contact[:100])}</a>'
        lines.append(line)
    return "Последние отправки\n" + "\n".join(lines) if lines else "Архив пока пуст."
