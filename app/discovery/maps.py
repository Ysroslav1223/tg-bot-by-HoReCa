from datetime import date, timedelta
from collections.abc import Iterator

import httpx

from .domain import Category, Place


def map_category(item: dict) -> Category | None:
    labels = {"кофейни": Category.CAFE, "гостиницы": Category.HOTEL}
    labels.update({category.value.casefold(): category for category in Category})
    categories = {labels[name] for rubric in item.get("rubrics", [])
                  if (name := rubric.get("name", "").casefold()) in labels}
    return next(iter(categories)) if len(categories) == 1 else None


def candidates(city_id: str, query: str, pages: int, since: date, api_key: str) -> Iterator[Place]:
    params = {
        "key": api_key, "city_id": city_id,
        "type": "branch", "fields": "items.rubrics", "q": query, "page_size": 10,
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
            if item.get("name"):
                phones = (contact.get("value") for group in item.get("contact_groups", [])
                          for contact in group.get("contacts", []) if contact.get("type") == "phone")
                yield Place(str(item["id"]), item["name"], item.get("address_name") or "",
                            phone=next(phones, "") or "", city_id=city_id, category=map_category(item))
        if len(items) < 10:
            break
