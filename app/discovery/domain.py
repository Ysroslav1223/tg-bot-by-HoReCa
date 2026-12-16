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

    def qualifies(self, today: date) -> bool:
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
