from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    bot_token: str

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        token = os.getenv("BOT_TOKEN", "").strip()
        if not token:
            raise RuntimeError("Не задан BOT_TOKEN (см. .env.example)")
        if not os.getenv("DATABASE_URL", "").strip():
            raise RuntimeError("Не задан DATABASE_URL (см. .env.example)")
        return cls(bot_token=token)
