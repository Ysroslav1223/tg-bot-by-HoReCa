from datetime import date, timedelta
from collections.abc import Iterator

import httpx

from .domain import Category, Place

_LABELS = {category.value.casefold(): category for category in Category}
_LABELS.update({"кофейни": Category.CAFE, "гостиницы": Category.HOTEL})


def _first_phone(item: dict) -> str:
    for group in item.get("contact_groups") or []:
        for contact in group.get("contacts") or []:
            if contact.get("type") != "phone":
                continue
            for field in ("value", "text"):
                phone = contact.get(field)
                if isinstance(phone, str) and any(char.isdigit() for char in phone):
                    return phone.strip()
    return ""


def map_category(item: dict) -> Category | None:
    rubrics = item.get("rubrics") or []
    # Only use unmarked rubrics when the entire response item lacks kind markers.
    if any(rubric.get("kind") for rubric in rubrics):
        rubrics = [rubric for rubric in rubrics if rubric.get("kind") == "primary"]
    categories = {_LABELS.get((rubric.get("name") or "").strip().casefold())
                  for rubric in rubrics}
    return next(iter(categories)) if len(categories) == 1 else None


def candidates(city_id: str, query: str, pages: int, since: date, api_key: str) -> Iterator[Place]:
    params = {
        "key": api_key, "city_id": city_id,
        "type": "branch", "fields": "items.rubrics,items.contact_groups", "q": query, "page_size": 10,
        "opened_after_date": (since - timedelta(days=1)).isoformat(),
    }
    for page in range(1, pages + 1):
        params["page"] = page
        response = httpx.get("https://catalog.api.2gis.com/3.0/items", params=params, timeout=20)
        if response.status_code != 200:
            raise RuntimeError(f"2ГИС HTTP {response.status_code}")
        data = response.json()
        if data["meta"]["code"] != 200:
            raise RuntimeError(f"2ГИС API {data['meta']['code']}")
        items = data["result"].get("items", [])
        for item in items:
            category = map_category(item)
            if item.get("name") and category is not None:
                yield Place(str(item["id"]), item["name"], item.get("address_name") or "",
                            phone=_first_phone(item), city_id=city_id, category=category)
        if len(items) < 10:
            break
