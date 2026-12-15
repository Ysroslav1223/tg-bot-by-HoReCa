from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from .domain import Place, Report


class LeadStore(Protocol):
    def contains(self, key: str) -> bool: ...
    def insert(self, report: Report) -> bool: ...


class ResearchError(Exception):
    """A provider failed while researching one venue."""


@dataclass
class Discovery:
    store: LeadStore
    research: Callable[[Place], Report | None]
    today: date
    checked: int = 0
    errors: int = 0

    def run(self, places: Iterable[Place], limit: int) -> Iterator[Report | ResearchError]:
        seen = set()
        for place in places:
            if place.id in seen or self.store.contains(place.id):
                continue
            seen.add(place.id)
            self.checked += 1
            try:
                report = self.research(place)
            except ResearchError as error:
                self.errors += 1
                yield error
            else:
                if report and report.qualifies(self.today) and self.store.insert(report):
                    yield report
            if self.checked >= limit:
                break
