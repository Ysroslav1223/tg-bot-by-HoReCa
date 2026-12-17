"""Run with python -m app.agent --demo or --city-id ID --city Калининград."""
import argparse
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import psycopg
from dotenv import load_dotenv

from .discovery.demo import demo_places, demo_report
from .discovery.domain import cutoff
from .discovery.web_search import Budget
from .discovery.service import Discovery, ResearchError
from .discovery.storage import PostgresLeads, serialize


def run(args, db, provider=None):
    today = datetime.now(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))).date()
    failures = []
    refresh_since = None
    limit = args.limit
    if args.demo:
        places = demo_places()
        research = demo_report
    elif not args.with_web:
        from functools import partial
        from .discovery.local import collect_local, verify_pair

        places, failures = collect_local(args, today, db)
        if args.collect_only:
            return int(bool(failures))
        refresh_since = cutoff(today)
        current_maps = {p.id for p in places if p.source_type == "DGIS"}
        research = partial(verify_pair, today=today, current_maps=current_maps)
    else:
        from .discovery.collect import collect_categories, discovery_tools
        from .discovery.research import build_graph

        model = provider.chat()
        search = provider.search()
        budget = Budget(args.max_calls, args.max_searches)
        tools = discovery_tools(model, args.city_id, args.city, args.pages, cutoff(today), budget, search)
        if args.skip_telegram:
            tools = [source for source in tools if source.name != "search_telegram"]
        batch = collect_categories(model, tools, args.city, cutoff(today), today, args.query, budget)
        places, failures = batch["venues"], batch["failures"]
        for failure in failures:
            print(f"Источник недоступен: {failure}", file=sys.stderr)
        if args.collect_only:
            print(f"Модель: {args.max_calls-budget.calls}, Web Search: {args.max_searches-budget.searches}", file=sys.stderr)
            print(f"Получено записей: {len(places)}. Записи в БД нет.", file=sys.stderr)
            return int(bool(failures))
        calls_per_place = 1 if provider.name == "deepseek" else 2
        fetch = provider.fetch()
        searches_per_place = 2 if fetch else 1
        if fetch:
            calls_per_place += 1
        capacity = min(budget.calls // calls_per_place, budget.searches // searches_per_place)
        if capacity < args.limit:
            print(f"Бюджет позволяет исследовать до {capacity} точек.", file=sys.stderr)
        if capacity == 0:
            return 1
        limit = min(args.limit, capacity)
        from .discovery.maps import candidates

        def maps_lookup(place):
            query = f"{place.name} {place.address}"
            return candidates(args.city_id, query, 1, cutoff(today), os.environ["DGIS_API_KEY"])

        research = build_graph(model, budget, today, search, fetch,
                               diagnostics=True, maps_lookup=maps_lookup, search_contacts=False)

    discovery = Discovery(PostgresLeads(db, demo=args.demo, refresh_since=refresh_since), research, today, diagnostics=not args.demo)
    count = 0
    for result in discovery.run(places, limit):
        if isinstance(result, ResearchError):
            print(result, file=sys.stderr)
        else:
            print(serialize(result), flush=True)
            count += 1
    print(f"Проверено: {discovery.checked}, новых: {count}, ошибок: {discovery.errors}",
          file=sys.stderr)
    if not args.demo and args.with_web:
        print(f"Модель: {args.max_calls-budget.calls}, Web Search: {args.max_searches-budget.searches}", file=sys.stderr)
    # A partial local collection still leaves usable results for subscribers.
    return int(bool(discovery.errors or (failures and (args.with_web or not places))))



def show_diagnostics(db):
    if db.execute("SELECT to_regclass('organizations'),to_regclass('verification_results')").fetchone().count(None):
        print("Таблицы исследования ещё не созданы.")
        return
    rows = db.execute("""
        SELECT o.name, o.address, o.status, d.status, d.explanation
        FROM organizations o
        LEFT JOIN LATERAL (
            SELECT v.status,v.explanation FROM verification_results v
            WHERE v.organization_id=o.id AND v.field_name IN ('discovery','opening_date','opening_month','opening_hint','map_since')
            ORDER BY v.verified_at DESC,v.id DESC LIMIT 1
        ) d ON true
        WHERE NOT o.demo
        ORDER BY o.name,o.address
    """)
    for name, address, status, result, reason in rows:
        details = reason if result != "CONFIRMED" else "Дата открытия подтверждена"
        print(f"{name} · {address or 'без адреса'} · {status} · "
              f"{result or '—'} · {details or 'Подробности проверки не сохранены'}")



def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--diagnostics", action="store_true", help="Показать причины последних проверок из БД")
    mode.add_argument("--contacts", action="store_true", help="Отдельный платный поиск деловых контактов")
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--city-id", help="ID города в 2ГИС")
    parser.add_argument("--city", help="Название города для поиска заведений")
    parser.add_argument("--query", help="Ограничить поиск одним запросом. По умолчанию все категории")
    parser.add_argument("--limit", type=int, default=4)
    parser.add_argument("--pages", type=int, default=None)
    parser.add_argument("--max-calls", type=int, default=40)
    parser.add_argument("--max-searches", type=int, default=12)
    parser.add_argument("--collect-only", action="store_true", help="Проверить инструменты без БД")
    parser.add_argument("--skip-telegram", action="store_true", help="Пропустить Telegram")
    parser.add_argument("--with-web", action="store_true", help="Прежний режим с платной моделью и веб-поиском")
    parser.add_argument("--ai-posts", type=int, default=0, help="Лимит платных разборов сложных постов")
    args = parser.parse_args()
    if args.ai_posts < 0 or (args.ai_posts and (args.with_web or args.collect_only or not args.city_id)):
        parser.error("--ai-posts требует обычный запуск с БД и неотрицательный лимит")
    if args.pages is None:
        args.pages = 3 if args.with_web else 5
    if min(args.limit, args.pages, args.max_calls, args.max_searches) < 1:
        parser.error("Лимиты должны быть положительными")
    if (args.demo or args.diagnostics or args.contacts) and args.collect_only:
        parser.error("--collect-only требует реальные инструменты")
    provider = None
    if args.city_id is not None:
        if not args.city or not args.city.strip():
            parser.error("Укажи --city вместе с --city-id для поиска заведений")
        if not os.getenv("DGIS_API_KEY", "").strip():
            parser.error("Укажи DGIS_API_KEY в .env")
        try:
            if args.with_web:
                from .discovery.providers import Provider
                provider = Provider.from_env()
        except ValueError as exc:
            parser.error(str(exc))
    database_url = os.getenv("DATABASE_URL")
    if not database_url and not args.collect_only:
        parser.error("Укажи DATABASE_URL в .env")
    try:
        if args.collect_only:
            return run(args, None, provider)
        with psycopg.connect(database_url, autocommit=True, connect_timeout=5) as db:
            if args.contacts:
                from .discovery.enrich import contacts
                contacts(db, min(args.limit, args.max_searches, args.max_calls // 2))
                return 0
            if args.diagnostics:
                show_diagnostics(db)
                return 0
            return run(args, db, provider)
    except psycopg.Error as exc:
        parser.error(f"Ошибка PostgreSQL ({type(exc).__name__}). Проверь DATABASE_URL и доступ к базе.")
    except httpx.HTTPError as exc:
        parser.error(f"Ошибка связи с 2ГИС: {type(exc).__name__}")
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
