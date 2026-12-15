from datetime import date

from .domain import Finding, Place, Report


def demo_places():
    return [Place(f"demo-{i}", f"Демо-кафе {i}", "Учебная, 1") for i in range(3)]


def demo_report(place: Place) -> Report:
    opened = date(2000, 1, 1) if place.id == "demo-2" else date.today()
    finding = Finding(opened, place.id != "demo-1", None, None, None)
    return Report(place, "Демонстрация", ["https://example.org/demo"], finding)
