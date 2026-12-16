"""Opt-in: python -m tests.load_discovery (isolated local TEST_DATABASE_URL only)."""
import os
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from itertools import islice
from time import perf_counter, sleep
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict

from app.discovery.domain import Finding, Place, Report
from app.discovery.matching import group_places
from app.discovery.storage import PostgresLeads


def connect():
    dsn = os.environ["TEST_DATABASE_URL"]
    if conninfo_to_dict(dsn).get("host") not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use a local test cluster")
    return psycopg.connect(dsn, autocommit=True, connect_timeout=5)


def records(n):
    # Ten branches per chain share one phone. Every tenth branch also has a post.
    for i in range(n):
        chain = i // 10
        yield Place(str(i), f"Север {chain}", f"Ленина {i+1}", f"+7999{chain:07d}")
        if i % 10 == 0:
            yield Place(f"post{i}", f"Кафе Север {chain}", f"ул. Ленина, д. {i+1}",
                        source_type="TELEGRAM")


def timed(label, fn):
    start = perf_counter()
    value = fn()
    print(f"{label}: {perf_counter()-start:.3f}s", flush=True)
    return value


def check(ok, label):
    if not ok:
        raise AssertionError(label)


def worker(schema):
    with connect() as db:
        db.execute(f"SET search_path TO {schema}")
        store = PostgresLeads(db, demo=False)
        groups = group_places(records(100))
        db.execute("INSERT INTO ready VALUES (pg_backend_pid())")
        deadline = perf_counter() + 30
        while db.execute("SELECT count(*) FROM ready").fetchone()[0] < 2:
            if perf_counter() > deadline:
                raise TimeoutError("Second importer not ready")
            sleep(0.01)
        return len(list(store.prepare(groups, 100)))


def concurrent_import(db, schema):
    PostgresLeads(db, demo=False)
    db.execute("CREATE TABLE ready (pid integer PRIMARY KEY)")
    with ProcessPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker, schema) for _ in range(2)]
        counts = sorted(f.result(timeout=120) for f in futures)
    print("Parallel jobs:", counts, flush=True)
    check(counts == [0, 100], "duplicate reservations")
    check(db.execute("SELECT count(*) FROM organizations").fetchone() == (100,), "race")
    check(db.execute("SELECT count(*) FROM organization_sources").fetchone() == (110,), "sources")


def grouped_batches():
    # Keep every venue and its corresponding post in the same batch.
    stream = records(10000)
    ids = set()
    for _ in range(100):
        groups = group_places(islice(stream, 110))
        check(len(groups) == 100, "batch size")
        for group in groups:
            keys = {int(p.id.removeprefix("post")) for p in group}
            check(len(keys) == 1, "wrong branch")
            ids.update(keys)
    check(ids == set(range(10000)), "missing branch")


def batch(db, schema):
    store = PostgresLeads(db, demo=False)
    for n in (100, 500, 1000):
        groups = timed(f"group {n}", lambda: group_places(records(n)))
        check(len(groups) == n, "branch count")
        for group in groups:
            ids = {int(p.id.removeprefix("post")) for p in group}
            check(len(ids) == 1, "wrong branch")
    jobs = timed("first prepare", lambda: list(store.prepare(groups, n)))
    check(len(jobs) == n, "missing jobs")

    def finish():
        for org, place in jobs:
            report = Report(place, "fixture", ["https://example.org"],
                            Finding(date.today(), True, None, None, None))
            check(store.finish(org, report), "failed to verify fixture")

    timed("finish", finish)
    repeat = timed("repeat prepare", lambda: list(store.prepare(groups, n)))
    check(not repeat, "repeated jobs")
    rows = db.execute("""
        SELECT external_id, count(*), count(DISTINCT organization_id)
        FROM incoming_candidates GROUP BY external_id
    """).fetchall()
    check(len(rows) == 1100 and all(row[1:] == (2, 1) for row in rows), "UUID drift")
    check(db.execute("SELECT count(*) FROM organizations").fetchone() == (n,), "duplicates")
    check(db.execute("SELECT count(*) FROM organization_sources WHERE raw_data IS NOT NULL")
          .fetchone() == (1100,), "repeated versions")
    print("Repeat: 1100 stable links, 1000 organizations, 0 repeated jobs", flush=True)
    db.execute("""
        INSERT INTO organizations(name,address)
        SELECT 'Fixture ' || i, 'Street ' || i FROM generate_series(1,9000) i
    """)
    existing = [[Place(f"web{i}", f"Fixture {i}", f"Street {i}", source_type="WEB")]
                for i in range(1, 11)]
    found = timed("10 lookups in 10000", lambda: list(store.prepare(existing, 10)))
    check(len(found) == 10, "missing matches")
    check(db.execute("SELECT count(*) FROM organizations").fetchone() == (10000,), "extra rows")
    check({(org, p.name) for org, p in found} == set(db.execute(
        "SELECT id,name FROM organizations WHERE name=ANY(%s)", ([g[0].name for g in existing],)
    )), "wrong UUID")


if __name__ == "__main__":
    for scenario in (batch, concurrent_import):
        with connect() as db:
            schema = "load_" + uuid4().hex
            db.execute(f"CREATE SCHEMA {schema}")
            try:
                db.execute(f"SET search_path TO {schema}")
                scenario(db, schema)
            finally:
                db.execute(f"DROP SCHEMA {schema} CASCADE")
    timed("100 batches of 110", grouped_batches)
    print("PASS")
