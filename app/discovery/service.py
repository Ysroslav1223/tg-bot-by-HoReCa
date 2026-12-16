from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from .domain import Place, Report, ReviewOutcome, cutoff
from .matching import group_places


class LeadStore(Protocol):
    def prepare(self, groups: list[list[Place]], limit: int) -> Iterable[tuple[UUID, Place]]: ...
    def finish(self, org: UUID, report: Report | ReviewOutcome | None) -> bool: ...


class ResearchError(Exception):
    """A provider failed while researching one venue."""


@dataclass
class Discovery:
    store: LeadStore
    research: Callable[[Place], Report | ReviewOutcome | None]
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
            if isinstance(report, Report) and not report.qualifies(self.today):
                facts = report.finding
                if report.sources and facts.new_location and facts.opened and facts.opened < cutoff(self.today):
                    report = ReviewOutcome.REJECTED
                else:
                    report = None
            if self.store.finish(org, report) and isinstance(report, Report):
                yield report
