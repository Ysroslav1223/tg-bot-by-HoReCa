"""Read public channels from web previews or an existing Telethon connection."""
import asyncio
import logging
import os
import sys
from datetime import date

from telethon import TelegramClient, errors, functions, types
from telethon.sessions import StringSession

from .telegram_public import channels, preview_posts


def use_previews():
    return not all(os.getenv(key, "").strip() for key in ("TG_API_ID", "TG_API_HASH", "TG_SESSION"))


async def public_posts(query: str, since, limit: int, *, global_only=False):
    client = TelegramClient(StringSession(os.environ["TG_SESSION"]), int(os.environ["TG_API_ID"]),
                            os.environ["TG_API_HASH"], flood_sleep_threshold=0)
    posts = {}

    def add(username, message):
        if username and message.date.date() >= since and message.message:
            url = f"https://t.me/{username}/{message.id}"
            posts[url] = {"url": url, "published": message.date.isoformat(),
                          "text": message.message[:1500]}

    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise ValueError("Telegram session expired")
        for username in ([] if global_only else channels(os.getenv("TG_CHANNELS", ""))):
            try:
                channel = await client.get_entity("@" + username)
                if isinstance(channel, types.Channel) and channel.broadcast and channel.username:
                    async for message in client.iter_messages(channel, limit=limit):
                        add(channel.username, message)
            except (errors.RPCError, ValueError) as error:
                print(f"@{username}: {type(error).__name__}", file=sys.stderr)
        for term in (search_terms(query) if global_only else [query]):
            try:
                result = await client(functions.channels.SearchPostsRequest(
                    offset_rate=0, offset_peer=types.InputPeerEmpty(), offset_id=0,
                    limit=limit, query=term, allow_paid_stars=None))
                names = {chat.id: chat.username for chat in result.chats
                         if isinstance(chat, types.Channel) and chat.broadcast and chat.username}
                for message in result.messages:
                    add(names.get(getattr(message.peer_id, "channel_id", None)), message)
            except errors.RPCError as error:
                print(f"Telegram search: {type(error).__name__}", file=sys.stderr)
                break
        return posts
    finally:
        await client.disconnect()


def collect_posts(query, since, pages):
    if use_previews():
        return preview_posts(since, pages)
    return asyncio.run(public_posts(query, since, min(50, pages * 10)))


TERMS = ("открылся ресторан", "новое кафе", "техническое открытие", "новая кофейня",
         "новый отель", "открываемся", "гастрономические новинки", "в новый ресторан")


def search_terms(city):
    count = max(0, min(len(TERMS), int(os.getenv("TG_GLOBAL_QUERIES", "2"))))
    start = date.today().toordinal() * count
    return [f"{city} {TERMS[(start+i) % len(TERMS)]}" for i in range(count)]


def global_posts(city, since):
    if use_previews() or not search_terms(city):
        return {}
    try:
        return asyncio.run(asyncio.wait_for(public_posts(city, since, 30, global_only=True), 45))
    except Exception as exc:
        logging.warning("Global Telegram search skipped: %s", type(exc).__name__)
        return {}
