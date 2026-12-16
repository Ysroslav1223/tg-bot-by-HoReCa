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

    def qualifies(self, today: date) -> bool:
        opened = self.finding.opened
        if self.probable:
            if not (self.finding.category and self.place.name and self.place.address):
                return False
            if not opened:
                return bool(self.sources and self.finding.new_location
                            and month_in_window(self.finding.opening_month, today))
        return bool(self.sources and self.finding.new_location and opened
                    and cutoff(today) <= opened <= today)


def cutoff(today: date) -> date:
    year = today.year - int(today.month <= 6)
    month = (today.month - 7) % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def month_in_window(month: str | None, today: date) -> bool:
    if not month:
        return False
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError:
        return False
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return first.isoformat()[:7] == month and cutoff(today) <= first and last <= today
