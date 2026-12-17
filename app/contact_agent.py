"""Separate n8n stages. PostgreSQL reserves the daily paid allowance before any calls."""
import logging
import os

import httpx
import psycopg
from psycopg.types.json import Jsonb

from app.bot.preferences import local_now
from app.discovery.feed import initialize
from app.discovery.public_contacts import collect

log = logging.getLogger(__name__)


def paid(db, limit):
    from app.discovery.providers import Provider
    from app.discovery.web_search import usage_hook
    from app.discovery.enrich import contacts

    provider = Provider.from_env()
    if provider.name != "routerai":
        raise ValueError("Contact usage metering requires RouterAI")
    usage = dict(tokens=0, input_tokens=0, output_tokens=0, cost_rub=0.0, measured=0)

    def record(response):
        if not response.is_success:
            return
        response.read()
        stats = response.json().get("usage") or {}
        if "total_tokens" in stats:
            usage["measured"] += 1
            usage["tokens"] += stats["total_tokens"]
            usage["input_tokens"] += stats.get("prompt_tokens", 0)
            usage["output_tokens"] += stats.get("completion_tokens", 0)
            usage["cost_rub"] += stats.get("cost") or 0

    token = usage_hook.set(record)
    try:
        with httpx.Client(timeout=60, event_hooks={"response": [record]}) as client:
            model = provider.chat(http_client=client)
            model.max_tokens = 250
            result = contacts(db, limit, model=model)
        return dict(**result, **usage, complete=usage["measured"] == result["calls"])
    finally:
        usage_hook.reset(token)


def stage(name):
    if name not in ("public", "management"):
        raise ValueError("Unknown stage")
    day = local_now().date()
    if name == "management":
        limit = min(int(os.getenv("CONTACT_LIMIT", "0")), 3)
    else:
        limit = min(int(os.getenv("CONTACT_BATCH", "12")), 50)
    if limit <= 0:
        return dict(stage=name, status="disabled", tokens=0)
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=5) as db:
        initialize(db)
        if not db.execute("SELECT pg_try_advisory_lock(4802107)").fetchone()[0]:
            return dict(stage=name, status="busy", tokens=0)
        if not db.execute("SELECT to_regclass('organizations')").fetchone()[0]:
            return dict(stage=name, status="empty", tokens=0)
        if name == "management":
            reservation = db.execute("""
                INSERT INTO contact_runs(day, stage) VALUES (%s,%s)
                ON CONFLICT DO NOTHING RETURNING day
            """, (day, name)).fetchone()
            if not reservation:
                return dict(stage=name, status="already_reserved", tokens=0)
        try:
            result = collect(db, limit) if name == "public" else paid(db, limit)
        except Exception as exc:
            log.error("Contacts %s error: %s", name, type(exc).__name__)
            if name == "management":
                db.execute("UPDATE contact_runs SET summary=%s WHERE day=%s AND stage=%s",
                           (Jsonb({"status": "failed"}), day, name))
            raise
        if result["checked"] or name == "management":
            db.execute("""
                INSERT INTO contact_runs(day,stage,summary) VALUES (%s,%s,%s)
                ON CONFLICT(day,stage) DO UPDATE SET summary=excluded.summary, started_at=now()
            """, (day, name, Jsonb(result)))
        log.info("Contacts %s: %s", name, result)
        return dict(stage=name, status="finished", **result)
