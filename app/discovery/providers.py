"""Configuration for a single run. Never fall back to another paid provider."""
import os
from dataclasses import dataclass, field
from functools import partial

from langchain_openai import ChatOpenAI

from .web_search import deepseek_search, web_search


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    key: str = field(repr=False)

    @classmethod
    def from_env(cls):
        name = os.getenv("AI_PROVIDER", "openai").strip().lower()
        if name not in ("deepseek", "openai"):
            raise ValueError("AI_PROVIDER должен быть deepseek или openai")
        variable = f"{name.upper()}_API_KEY"
        key = os.getenv(variable, "").strip()
        if not key:
            raise ValueError(f"Укажи {variable} в .env")
        if name == "deepseek":
            model = os.getenv("DEEPSEEK_MODEL", "").strip() or "deepseek-flash"
        else:
            model = os.getenv("AGENT_MODEL", "").strip() or "gpt-4.1-mini"
        return cls(name, model, key)

    def chat(self, *, http_client=None):
        deepseek = self.name == "deepseek"
        return ChatOpenAI(
            api_key=self.key, model=self.model, http_client=http_client,
            base_url="https://api.deepseek.com" if deepseek else "https://api.openai.com/v1",
            use_responses_api=True, output_version="responses/v1",
            max_tokens=3000, timeout=60, max_retries=0, store=None if deepseek else False,
        )

    def search(self):
        if self.name == "deepseek":
            return partial(deepseek_search, key=self.key)
        return web_search
