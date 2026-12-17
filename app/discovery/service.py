from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from .domain import Place, Report, ReviewOutcome, cutoff
from .matching import group_places


class LeadStore(Protocol):
    def prepare(self, groups: list[list[Place]], limit: int) -> Iterable[tuple[UUID, Place]]: ...
    def finish(self, org: UUID, report: Report | ReviewOutcome | None, *, diagnostic=None) -> bool: ...


class ResearchError(Exception):
    """Research failed before the venue could be evaluated."""

    def __init__(self, message, *, status="RESEARCH_ERROR"):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class IncompleteResearch:
    reason: str
    status: str = "INCOMPLETE"


@dataclass
class Discovery:
    store: LeadStore
    research: Callable[[Place], Report | IncompleteResearch | ReviewOutcome | None]
    today: date
    checked: int = 0
    errors: int = 0
    diagnostics: bool = False

    def run(self, places: Iterable[Place], limit: int) -> Iterator[Report | ResearchError]:
        groups = group_places(places)
        for org, place in self.store.prepare(groups, limit):
            self.checked += 1
            try:
                report = self.research(place)
            except ResearchError as error:
                if self.diagnostics:
                    self.store.finish(org, None, diagnostic=(error.status, str(error)))
                else:
                    self.store.finish(org, None)
                self.errors += 1
                yield error
                continue
            if isinstance(report, IncompleteResearch):
                self.store.finish(org, None, diagnostic=(report.status, report.reason))
                continue
            if isinstance(report, Report) and not report.qualifies(self.today):
                facts = report.finding
                if report.sources and facts.new_location and facts.opened and facts.opened < cutoff(self.today):
                    report = ReviewOutcome.REJECTED
                else:
                    report = None
            if isinstance(report, ReviewOutcome) and self.diagnostics:
                reason = ("Не удалось разрешить противоречия в источниках."
                          if report is ReviewOutcome.CONFLICT else "Открытие подтверждено до начала периода.")
                self.store.finish(org, report, diagnostic=(report.value, reason))
                continue
            if self.store.finish(org, report) and isinstance(report, Report):
                yield report
