"""Run with python -m app.agent --demo or --city-id ID --query кафе."""
import argparse
import os
import sys
from datetime import date

import httpx
import psycopg
from dotenv import load_dotenv

from .discovery.demo import demo_places, demo_report
from .discovery.domain import cutoff
from .discovery.maps import candidates
from .discovery.service import Discovery, ResearchError
from .discovery.storage import PostgresLeads, serialize


def run(args, db):
    today = date.today()
    if args.demo:
        places = demo_places()
        research = demo_report
    else:
        from .discovery.research import build_graph

        places = candidates(args.city_id, args.query, args.pages, cutoff(today),
                            os.environ["DGIS_API_KEY"])
        research = build_graph(os.getenv("AGENT_MODEL") or "gpt-4.1-mini")

    discovery = Discovery(PostgresLeads(db, demo=args.demo), research, today)
    count = 0
    for result in discovery.run(places, args.limit):
        if isinstance(result, ResearchError):
            print(result, file=sys.stderr)
        else:
            print(serialize(result), flush=True)
            count += 1
    print(f"Проверено: {discovery.checked}, новых: {count}, ошибок: {discovery.errors}",
          file=sys.stderr)
    return int(discovery.errors > 0)


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--city-id", help="ID города в 2ГИС")
    parser.add_argument("--query", default="кафе")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--pages", type=int, default=3)
    args = parser.parse_args()
    if min(args.limit, args.pages) < 1:
        parser.error("Лимиты должны быть положительными")
    if not args.demo:
        for name in ("DGIS_API_KEY", "OPENAI_API_KEY"):
            if not os.getenv(name):
                parser.error(f"Укажи {name} в .env")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("Укажи DATABASE_URL в .env")
    try:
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
