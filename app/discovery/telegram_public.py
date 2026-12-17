"""Read the public Telegram channel preview. No account or bot token required."""
import argparse
import logging
import os
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from .domain import cutoff

log = logging.getLogger(__name__)
CHANNEL = re.compile(r"(?:(?:https?://)?t\.me/(?:s/)?|@)?([a-z0-9_]{5,32})/?", re.I)
VENUE = re.compile(
    r"\b(?:кафе|кофейн|ресторан(?!н)|бистро|гастро(?:бар|бистро|паб)|"
    r"бар(?:а|е|у|ом|ы|ов)?\b|пекарн|кондитерск|пиццери|кофе[ -]?шоп|"
    r"отел[ьяеюи]|гостиниц|гл[эе]мпинг|хостел|баз[аыеу] отдыха|заведени|"
    r"общепит|таверн|бургерн|столов[аоуы]|hotel|restaurant|cafe|glamping)", re.I)
OPENING = re.compile(
    r"\b(?:открыл(?:ся|ась|ось|ись|а|о|и)?\b|открывш|открыт(?:а|о|ы)?\b|"
    r"открыти[еяюй](?!\s+(?:года|деловой|выставки))|распахнул|заработал|появил(?:ся|ась|ось|ись)(?!\s+(?:уведомление|новая номинация))|"
    r"начал[аио]? работ(?:у|ать)\b|первых гостей|техническ\w* режим|open(?:ed|ing)?)", re.I)
NEW = re.compile(r"\bнов(?:ый|ое|ая|ые|ого|ой|ую|ом|ых)\b(?!\s+(?:сезон|номинаци|специальная номинаци))", re.I)


def possible_opening(text):
    """Cheap shortlist only. The agent still checks city, event type and evidence."""
    for venue in VENUE.finditer(text):
        if OPENING.search(text, max(0, venue.start() - 150), venue.end() + 150):
            return True
        if NEW.search(text, max(0, venue.start() - 22), venue.start()):
            return True
    return False


def channels(raw: str) -> list[str]:
    names = []
    for value in raw.split(","):
        if not value.strip():
            continue
        match = CHANNEL.fullmatch(value.strip())
        if not match:
            raise ValueError("TG_CHANNELS: нужны @имена или ссылки на публичные каналы")
        names.append(match[1].lower())
    return list(dict.fromkeys(names))


def parse_page(html, channel):
    soup = BeautifulSoup(html, "html.parser")
    messages = soup.select(".tgme_widget_message[data-post]")
    if not messages:
        raise ValueError("Нет открытой ленты")
    posts = []
    for message in messages:
        name, _, number = message["data-post"].partition("/")
        if name.lower() != channel or not re.fullmatch(r"[1-9][0-9]*", number):
            continue
        stamp = message.select_one(".tgme_widget_message_date time[datetime]")
        if not stamp:
            continue
        try:
            published = datetime.fromisoformat(stamp["datetime"])
        except ValueError:
            continue
        if not published.tzinfo:
            continue
        body = message.select_one(".tgme_widget_message_text")
        text = ""
        if body:
            for br in body.find_all("br"):
                br.replace_with("\n")
            text = " ".join(body.get_text().split())
        posts.append((number, published, text))
    if not posts:
        raise ValueError("Не удалось разобрать сообщения канала")
    more = soup.select_one("a[data-before]")
    cursor = more.get("data-before") if more else None
    return posts, int(cursor) if cursor and re.fullmatch(r"[1-9][0-9]{0,18}", cursor) else None


def read_channels(client, names, since, pages):
    if not names:
        raise ValueError("Задайте TG_CHANNELS в .env")
    zone = ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))
    today = datetime.now(zone).date()
    results = {}
    successful = 0
    for channel in names:
        before = None
        scanned = 0
        start = len(results)
        for _ in range(pages):
            try:
                url = f"https://t.me/s/{channel}"
                params = {"before": before} if before else {}
                try:
                    response = client.get(url, params=params)
                except httpx.TimeoutException:
                    log.warning("@%s: тайм-аут, повторяю загрузку страницы", channel)
                    response = client.get(url, params=params)
                response.raise_for_status()
                posts, cursor = parse_page(response.text, channel)
            except (httpx.HTTPError, ValueError) as exc:
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else ""
                log.warning("@%s: %s %s", channel, type(exc).__name__, status)
                break
            if before is None:
                successful += 1
            scanned += len(posts)
            for number, published, text in posts:
                day = published.astimezone(zone).date()
                if not since <= day <= today or not possible_opening(text):
                    continue
                url = f"https://t.me/{channel}/{number}"
                results[url] = {"url": url, "published": published.isoformat(), "text": text[:4096]}
            if not cursor or (before is not None and cursor >= before):
                break
            if max(p.astimezone(zone).date() for _, p, _ in posts) < since:
                break
            before = cursor
        log.info("@%s: просмотрено %d, отобрано %d", channel, scanned, len(results) - start)
    if not successful:
        raise RuntimeError("Ни один публичный Telegram-канал не удалось прочитать")
    return results


def preview_posts(since, pages, raw=None):
    names = channels(os.getenv("TG_CHANNELS", "") if raw is None else raw)
    with httpx.Client(timeout=12, follow_redirects=False) as client:
        return read_channels(client, names, since, pages)


def main():
    load_dotenv()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Проверка каналов без ИИ и записи в базу")
    parser.add_argument("--channels", help="Список каналов через запятую вместо TG_CHANNELS")
    parser.add_argument("--pages", type=int, default=3)
    args = parser.parse_args()
    if args.pages < 1:
        parser.error("--pages должен быть положительным")
    try:
        today = datetime.now(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))).date()
        posts = preview_posts(cutoff(today), args.pages, args.channels)
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    for post in posts.values():
        print(post["published"][:10], post["url"], post["text"][:100])
    print(f"Публикаций для проверки агентом: {len(posts)}")


if __name__ == "__main__":
    main()
