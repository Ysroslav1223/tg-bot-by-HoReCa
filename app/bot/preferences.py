from datetime import date

from psycopg import AsyncConnection

from app.discovery.domain import Category, cutoff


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
        SELECT payload FROM organizations
        WHERE NOT demo AND status='VERIFIED' AND (last_verified_at AT TIME ZONE 'Europe/Moscow')::date = %s
          AND category = ANY(%s)
          AND category = payload #>> '{finding,category}'
          AND (payload #>> '{finding,opened}')::date BETWEEN %s AND %s
          AND payload #>> '{finding,new_location}' = 'true'
        ORDER BY last_verified_at DESC, id
    """, (today, [item.value for item in choices], cutoff(today), today))
    return [row[0] for row in await rows.fetchall()]
