from datetime import date

from psycopg import AsyncConnection

from app.discovery.domain import Category, cutoff, month_in_window


async def selected(db: AsyncConnection, user_id: int) -> set[Category]:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS user_categories (
            user_id BIGINT PRIMARY KEY, categories TEXT[] NOT NULL
        )
    """)
    cursor = await db.execute(
        "SELECT categories FROM user_categories WHERE user_id = %s FOR UPDATE", (user_id,)
    )
    row = await cursor.fetchone()
    return {Category(value) for value in row[0]} if row else set(Category)


async def save(db: AsyncConnection, user_id: int, choices: set[Category]):
    await db.execute("""
        INSERT INTO user_categories VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE SET categories = EXCLUDED.categories
    """, (user_id, [item.value for item in choices]))


async def daily(db: AsyncConnection, choices: set[Category], today: date):
    exists = await db.execute("SELECT to_regclass('organizations')")
    if not (await exists.fetchone())[0]:
        return []
    rows = await db.execute("""
        SELECT payload, status FROM organizations
        WHERE NOT demo AND status IN ('VERIFIED','PROBABLE') AND (last_verified_at AT TIME ZONE 'Europe/Moscow')::date = %s
          AND category = ANY(%s)
          AND category = payload #>> '{finding,category}'
          AND ((payload #>> '{finding,opened}')::date BETWEEN %s AND %s
               OR (status='PROBABLE' AND payload #>> '{finding,opened}' IS NULL))
          AND payload #>> '{finding,new_location}' = 'true'
        ORDER BY (status='VERIFIED') DESC, last_verified_at DESC, id
    """, (today, [item.value for item in choices], cutoff(today), today))
    reports = []
    for payload, status in await rows.fetchall():
        info = payload["finding"]
        if not info.get("opened") and not month_in_window(info.get("opening_month"), today):
            continue
        reports.append(dict(payload, probable=status == "PROBABLE"))
    return reports


async def candidates(db, offset, category: Category | None = None):
    exists = await db.execute("SELECT to_regclass('organizations')")
    if not (await exists.fetchone())[0]:
        return []
    if category:
        rows = await db.execute(r"""
            SELECT o.name, o.address, o.status, count(*) OVER ()
            FROM organizations o
            WHERE NOT o.demo AND o.status IN ('NEW','RESEARCHING','INCOMPLETE')
              AND translate(o.name, 'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
                                    'абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
                  !~ '(^|[^а-яёa-z0-9])(азс|азкс|автозаправка|заправочная станция)([^а-яёa-z0-9]|$)'
              AND (o.category IS NULL OR o.category = %s)
              AND (SELECT array_agg(DISTINCT s.category)
                   FROM organization_sources s
                   WHERE s.organization_id=o.id AND s.category IS NOT NULL) = ARRAY[%s]::text[]
            ORDER BY o.created_at DESC, o.id LIMIT 6 OFFSET %s
        """, (category.value, category.value, offset))
        return await rows.fetchall()
    rows = await db.execute("""
        SELECT name, address, status, count(*) OVER () FROM organizations
        WHERE NOT demo AND status IN ('NEW','RESEARCHING','INCOMPLETE','CONFLICT')
        ORDER BY created_at DESC, id LIMIT 6 OFFSET %s
    """, (offset,))
    return await rows.fetchall()
