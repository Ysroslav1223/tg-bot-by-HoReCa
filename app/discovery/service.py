from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from .domain import Place, Report
from .matching import group_places


class LeadStore(Protocol):
    def prepare(self, groups: list[list[Place]], limit: int) -> Iterable[tuple[UUID, Place]]: ...
    def finish(self, org: UUID, report: Report | None) -> bool: ...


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
        groups = group_places(places)
        for org, place in self.store.prepare(groups, limit):
            self.checked += 1
            try:
                report = self.research(place)
            except ResearchError as error:
                self.store.finish(org, None)
                self.errors += 1
                yield error
                continue
            if report and not report.qualifies(self.today):
                report = None
            if self.store.finish(org, report) and report:
                yield report
