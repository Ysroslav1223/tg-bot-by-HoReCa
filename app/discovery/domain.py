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


@dataclass(frozen=True)
class Report:
    place: Place
    evidence: str
    sources: list[str]
    finding: Finding

    def qualifies(self, today: date) -> bool:
        opened = self.finding.opened
        return bool(self.sources and self.finding.new_location and opened
                    and cutoff(today) <= opened <= today)


def cutoff(today: date) -> date:
    year = today.year - int(today.month <= 6)
    month = (today.month - 7) % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
