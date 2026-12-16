"""Read public channel posts with an authorized Telegram user session."""
import asyncio
import os
import re
import sys

from telethon import TelegramClient, errors, functions, types
from telethon.sessions import StringSession


async def public_posts(query: str, since, limit: int):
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
        for value in os.getenv("TG_CHANNELS", "").split(","):
            username = value.strip().lstrip("@")
            if not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", username):
                continue
            try:
                channel = await client.get_entity("@" + username)
                if isinstance(channel, types.Channel) and channel.broadcast and channel.username:
                    async for message in client.iter_messages(channel, limit=limit):
                        add(channel.username, message)
            except (errors.RPCError, ValueError) as error:
                print(f"@{username}: {type(error).__name__}", file=sys.stderr)
        try:
            result = await client(functions.channels.SearchPostsRequest(
                offset_rate=0, offset_peer=types.InputPeerEmpty(), offset_id=0,
                limit=limit, query=query))
            names = {chat.id: chat.username for chat in result.chats
                     if isinstance(chat, types.Channel) and chat.broadcast and chat.username}
            for message in result.messages:
                add(names.get(getattr(message.peer_id, "channel_id", None)), message)
        except errors.RPCError as error:
            print(f"Telegram search: {type(error).__name__}", file=sys.stderr)
            if not posts:
                raise
        return posts
    finally:
        await client.disconnect()


def collect_posts(query, since, limit):
    return asyncio.run(public_posts(query, since, min(50, limit)))
