import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection

from app.discovery.domain import Category, cutoff, first_full_month, month_in_window


def local_now():
    return datetime.now(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad")))


async def initialize(db: AsyncConnection):
    async with db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(4802103)")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_categories (
                user_id BIGINT PRIMARY KEY, categories TEXT[] NOT NULL
            );
            ALTER TABLE user_categories ADD COLUMN IF NOT EXISTS subscribed_since date;
            CREATE TABLE IF NOT EXISTS bot_deliveries (
                user_id bigint NOT NULL, organization_id uuid NOT NULL,
                title text NOT NULL, reserved_at timestamptz NOT NULL DEFAULT now(),
                sent_at timestamptz, PRIMARY KEY(user_id, organization_id)
            );
            CREATE TABLE IF NOT EXISTS bot_runs (
                day date PRIMARY KEY, agent_done boolean NOT NULL DEFAULT false,
                attempts integer NOT NULL DEFAULT 0, finished boolean NOT NULL DEFAULT false
            );
            ALTER TABLE bot_runs ADD COLUMN IF NOT EXISTS contacts_started boolean NOT NULL DEFAULT false
        """)


async def selected(db: AsyncConnection, user_id: int) -> set[Category]:
    # Support a fresh database and the original standalone preferences API.
    tables = await db.execute("SELECT to_regclass('user_categories')")
    if not (await tables.fetchone())[0]:
        await initialize(db)
    await db.execute("""
        INSERT INTO user_categories (user_id, categories) VALUES (%s, %s)
        ON CONFLICT DO NOTHING
    """, (user_id, [item.value for item in Category]))
    cursor = await db.execute(
        "SELECT categories FROM user_categories WHERE user_id = %s FOR UPDATE", (user_id,)
    )
    return {Category(value) for value in (await cursor.fetchone())[0]}


async def save(db, user_id, choices):
    if not choices:
        raise ValueError("Нужна хотя бы одна категория")
    await db.execute("""
        INSERT INTO user_categories (user_id, categories) VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE SET categories = EXCLUDED.categories
    """, (user_id, [item.value for item in Category if item in choices]))


async def subscription(db, user_id, action=None):
    if action in ("enable", "disable"):
        await db.execute("""
            UPDATE user_categories SET subscribed_since =
            CASE WHEN %s THEN coalesce(subscribed_since, %s) END WHERE user_id=%s
        """, (action == "enable", local_now().date(), user_id))
    cursor = await db.execute("SELECT subscribed_since FROM user_categories WHERE user_id=%s", (user_id,))
    return (await cursor.fetchone())[0]


async def daily(db, choices, today: date, user_id=None, since=None):
    exists = await db.execute("SELECT to_regclass('organizations')")
    if not (await exists.fetchone())[0]:
        return []
    # Without a recipient, return the raw selection for previews.
    exclusion = "" if user_id is None else '''
          AND NOT EXISTS (SELECT FROM bot_deliveries d
                          WHERE d.user_id=%s AND d.organization_id=o.id)
    '''
    params = [local_now().tzinfo.key, since or today, today, [item.value for item in choices],
              cutoff(today).isoformat(), today.isoformat(), first_full_month(today), today.strftime("%Y-%m"),
              cutoff(today).isoformat(), today.isoformat(), cutoff(today).isoformat()]
    if user_id is not None:
        params.append(user_id)
    rows = await db.execute("""
        SELECT id, payload, status FROM organizations o
        WHERE NOT demo AND status IN ('VERIFIED','PROBABLE')
          AND (last_verified_at AT TIME ZONE %s)::date BETWEEN %s AND %s
          AND category = ANY(%s)
          AND category = payload #>> '{finding,category}'
          AND (payload #>> '{finding,opened}' BETWEEN %s AND %s
               OR (payload #>> '{finding,opened}' IS NULL
                   AND payload #>> '{finding,opening_month}' BETWEEN %s AND %s)
               OR ((status='PROBABLE' OR payload->>'basis'='BOTH') AND payload #>> '{finding,opened}' IS NULL
                   AND payload #>> '{finding,opening_month}' IS NULL
                   AND payload->>'opening_hint' BETWEEN %s AND %s)
               OR (status='PROBABLE' AND payload->>'basis'='DGIS'
                   AND payload #>> '{finding,opened}' IS NULL
                   AND payload #>> '{finding,opening_month}' IS NULL
                   AND payload->>'map_since' = %s))
          AND payload #>> '{finding,new_location}' = 'true'
    """ + exclusion + " ORDER BY last_verified_at DESC, id", params)
    records = []
    for org, payload, status in await rows.fetchall():
        basis = payload.get("basis")
        if basis in ("DGIS", "TELEGRAM", "BOTH"):
            sources = payload.get("sources") or []
            if not sources or (status == "VERIFIED") != (basis == "BOTH"):
                continue
            if basis == "BOTH" and len(set(sources)) < 2:
                continue
            info = payload["finding"]
            if not info.get("opened") and not info.get("opening_month"):
                if basis != "TELEGRAM" and payload.get("map_since") != cutoff(today).isoformat():
                    continue
                if basis != "DGIS":
                    try:
                        hint = date.fromisoformat(payload["opening_hint"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if not cutoff(today) <= hint <= today:
                        continue
        elif status == "PROBABLE":
            info = payload["finding"]
            if payload.get("opening_hint"):
                try:
                    hint = date.fromisoformat(payload["opening_hint"])
                except (TypeError, ValueError):
                    continue
                if not cutoff(today) <= hint <= today or len(payload.get("sources", [])) < 2:
                    continue
            elif not info.get("opened") and not month_in_window(info.get("opening_month"), today):
                continue
        records.append((org, dict(payload, probable=status == "PROBABLE")))
    return records if user_id is not None else [payload for _, payload in records]


async def candidates(db, offset, category: Category | None = None):
    exists = await db.execute("SELECT to_regclass('organizations')")
    if not (await exists.fetchone())[0]:
        return []
    has_results = await db.execute("SELECT to_regclass('verification_results')")
    # Older databases can serve candidates even before the verification migration.
    location = "false"
    links = "NULL::text, NULL::text"
    if (await has_results.fetchone())[0]:
        location = """o.status='INCOMPLETE' AND (
            SELECT v.status FROM verification_results v
            WHERE v.organization_id=o.id AND v.field_name='discovery'
            ORDER BY v.verified_at DESC LIMIT 1
        )='LOCATION_MATCH'"""
        links = """
            (SELECT s.external_id FROM organization_sources s
             WHERE s.organization_id=id_page AND s.source_type='DGIS'
             ORDER BY s.collected_at DESC LIMIT 1),
            (SELECT s.source_url FROM organization_sources s
             WHERE s.organization_id=id_page AND s.source_type='TELEGRAM'
             ORDER BY s.collected_at DESC LIMIT 1)"""
    condition = ""
    params = []
    if category:
        condition = r"""
              AND o.status <> 'CONFLICT'
              AND translate(o.name, 'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
                                    'абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
                  !~ '(^|[^а-яёa-z0-9])(азс|азкс|автозаправка|заправочная станция)([^а-яёa-z0-9]|$)'
              AND (o.category IS NULL OR o.category = %s)
              AND (SELECT array_agg(DISTINCT s.category)
                   FROM organization_sources s
                   WHERE s.organization_id=o.id AND s.category IS NOT NULL) = ARRAY[%s]::text[]"""
        params.extend([category.value, category.value])
    rows = await db.execute(f"""
        WITH page AS (
            SELECT o.id AS id_page, o.name, o.address, o.status, count(*) OVER () AS total,
                   coalesce(({location}), false) AS matched, o.created_at
            FROM organizations o
            WHERE NOT o.demo AND o.status IN ('NEW','RESEARCHING','INCOMPLETE','CONFLICT')
            {condition}
            ORDER BY matched DESC, o.created_at DESC, o.id LIMIT 6 OFFSET %s
        )
        SELECT name, address, CASE WHEN matched THEN 'LOCATION_MATCH' ELSE status END,
               total, {links} FROM page ORDER BY matched DESC, created_at DESC, id_page
    """, [*params, offset])
    return await rows.fetchall()
