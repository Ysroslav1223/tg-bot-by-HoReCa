"""Run with python -m app.agent --demo or --city-id ID --city Калининград."""
import argparse
import os
import sys
from datetime import date

import httpx
import psycopg
from dotenv import load_dotenv

from .discovery.demo import demo_places, demo_report
from .discovery.domain import cutoff
from .discovery.web_search import Budget
from .discovery.service import Discovery, ResearchError
from .discovery.storage import PostgresLeads, serialize


def run(args, db):
    today = date.today()
    failures = []
    limit = args.limit
    if args.demo:
        places = demo_places()
        research = demo_report
    else:
        from langchain_openai import ChatOpenAI
        from .discovery.collect import collect_categories, discovery_tools
        from .discovery.research import build_graph

        model = ChatOpenAI(model=os.getenv("AGENT_MODEL") or "gpt-4.1-mini",
                           use_responses_api=True, output_version="responses/v1",
                           max_tokens=3000, timeout=60, max_retries=0, store=False)
        budget = Budget(args.max_calls, args.max_searches)
        tools = discovery_tools(model, args.city_id, args.city, args.pages, cutoff(today), budget)
        batch = collect_categories(model, tools, args.city, cutoff(today), today, args.query, budget)
        places, failures = batch["venues"], batch["failures"]
        for failure in failures:
            print(f"Источник недоступен: {failure}", file=sys.stderr)
        if args.collect_only:
            print(f"Модель: {args.max_calls-budget.calls}, Web Search: {args.max_searches-budget.searches}", file=sys.stderr)
            print(f"Получено записей: {len(places)}. Записи в БД нет.", file=sys.stderr)
            return int(bool(failures))
        capacity = min(budget.calls // 3, budget.searches // 2)
        if capacity < args.limit:
            print(f"Бюджет позволяет исследовать до {capacity} точек.", file=sys.stderr)
        if capacity == 0:
            return 1
        limit = min(args.limit, capacity)
        research = build_graph(model, budget, today)

    discovery = Discovery(PostgresLeads(db, demo=args.demo), research, today)
    count = 0
    for result in discovery.run(places, limit):
        if isinstance(result, ResearchError):
            print(result, file=sys.stderr)
        else:
            print(serialize(result), flush=True)
            count += 1
    print(f"Проверено: {discovery.checked}, новых: {count}, ошибок: {discovery.errors}",
          file=sys.stderr)
    if not args.demo:
        print(f"Модель: {args.max_calls-budget.calls}, Web Search: {args.max_searches-budget.searches}", file=sys.stderr)
    return int(bool(discovery.errors or failures))


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--city-id", help="ID города в 2ГИС")
    parser.add_argument("--city", help="Название города для поиска по трём источникам")
    parser.add_argument("--query", help="Ограничить поиск одним запросом. По умолчанию все категории")
    parser.add_argument("--limit", type=int, default=4)
    parser.add_argument("--pages", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=40)
    parser.add_argument("--max-searches", type=int, default=12)
    parser.add_argument("--collect-only", action="store_true", help="Проверить инструменты без БД")
    args = parser.parse_args()
    if min(args.limit, args.pages, args.max_calls, args.max_searches) < 1:
        parser.error("Лимиты должны быть положительными")
    if args.demo and args.collect_only:
        parser.error("--collect-only требует реальные инструменты")
    if not args.demo:
        if not args.city or not args.city.strip():
            parser.error("Укажи --city вместе с --city-id для поиска по трём источникам")
        for name in ("DGIS_API_KEY", "OPENAI_API_KEY"):
            if not os.getenv(name, "").strip():
                parser.error(f"Укажи {name} в .env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url and not args.collect_only:
        parser.error("Укажи DATABASE_URL в .env")
    try:
        if args.collect_only:
            return run(args, None)
        with psycopg.connect(database_url, autocommit=True, connect_timeout=5) as db:
            return run(args, db)
    except psycopg.Error as exc:
        parser.error(f"Ошибка PostgreSQL ({type(exc).__name__}). Проверь DATABASE_URL и доступ к базе.")
    except httpx.HTTPError as exc:
        parser.error(f"Ошибка связи с 2ГИС: {type(exc).__name__}")
    except RuntimeError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
