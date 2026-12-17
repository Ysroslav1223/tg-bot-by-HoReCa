import calendar
from dataclasses import dataclass
from datetime import date
from enum import Enum


class ReviewOutcome(Enum):
    CONFLICT = "CONFLICT"
    REJECTED = "REJECTED"


class Category(str, Enum):
    RESTAURANT = "Рестораны"
    CAFE = "Кафе"
    HOTEL = "Отели"
    GLAMPING = "Глэмпинги"


@dataclass(frozen=True)
class Place:
    id: str
    name: str = ""
    address: str = ""
    phone: str = ""
    city: str = ""
    source_type: str = "DGIS"
    source_name: str = ""
    source_url: str = ""
    city_id: str = ""
    published_at: str = ""
    excerpt: str = ""
    category: Category | None = None
    versions: tuple[dict, ...] = ()
    business_links: tuple[str, ...] = ()


@dataclass(frozen=True)
class Finding:
    opened: date | None
    new_location: bool
    manager: str | None
    role: str | None
    business_contact: str | None
    category: Category | None = None
    opening_month: str | None = None


@dataclass(frozen=True)
class Report:
    place: Place
    evidence: str
    sources: list[str]
    finding: Finding
    probable: bool = False
    opening_hint: date | None = None

    basis: str = ""
    map_since: date | None = None

    def qualifies(self, today: date) -> bool:
        if self.basis:
            if not (self.finding.new_location and self.finding.category and self.place.name
                    and self.place.address and self.sources):
                return False
            if self.basis in ("DGIS", "BOTH") and self.map_since != cutoff(today):
                return False
            if self.basis == "BOTH" and len(set(self.sources)) < 2:
                return False
            if self.finding.opened:
                return cutoff(today) <= self.finding.opened <= today
            if self.finding.opening_month:
                return first_full_month(today) <= self.finding.opening_month <= today.strftime("%Y-%m")
            if self.basis == "DGIS":
                return True
            return bool(self.opening_hint and cutoff(today) <= self.opening_hint <= today)

        if self.probable:
            if not (self.finding.category and self.place.name and self.place.address):
                return False
            if self.opening_hint and not self.finding.opened and not self.finding.opening_month:
                return bool(self.finding.new_location and len(set(self.sources)) >= 2
                            and cutoff(today) <= self.opening_hint <= today)
            if not self.finding.opened and not month_in_window(self.finding.opening_month, today):
                return False
        if not self.sources or not self.finding.new_location:
            return False
        if self.finding.opened:
            return cutoff(today) <= self.finding.opened <= today
        month = self.finding.opening_month
        return bool(month and first_full_month(today) <= month <= today.strftime("%Y-%m"))


def cutoff(today: date) -> date:
    year = today.year - int(today.month <= 6)
    month = (today.month - 7) % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def first_full_month(today: date) -> str:
    start = cutoff(today)
    if start.day > 1:
        year = start.year + (start.month == 12)
        month = start.month % 12 + 1
        start = date(year, month, 1)
    return start.strftime("%Y-%m")


def month_in_window(month: str | None, today: date) -> bool:
    if not month:
        return False
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError:
        return False
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return first.isoformat()[:7] == month and cutoff(today) <= first and last <= today
