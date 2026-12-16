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


def _page_result(response: httpx.Response, page: int) -> dict | None:
    if response.status_code not in (200, 404):
        raise RuntimeError(f"2ГИС HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError(f"2ГИС HTTP {response.status_code}: некорректный JSON") from exc

    meta = data.get("meta", {}) if isinstance(data, dict) else {}
    code = meta.get("code")
    if code == 404:
        if (meta.get("error") or {}).get("type") == "itemNotFound":
            return None
        # A bare API 404 is only an end marker after a successful full page.
        if page > 1 and response.status_code == 200 and not meta.get("error"):
            return None
    if response.status_code != 200:
        raise RuntimeError(f"2ГИС HTTP {response.status_code}")
    if code != 200:
        raise RuntimeError(f"2ГИС API {code}")
    return data["result"]


def candidates(city_id: str, query: str, pages: int, since: date, api_key: str) -> Iterator[Place]:
    params = {
        "key": api_key, "city_id": city_id,
        "type": "branch", "fields": "items.rubrics", "q": query, "page_size": 10,
        "opened_after_date": (since - timedelta(days=1)).isoformat(),
    }
    for page in range(1, pages + 1):
        response = httpx.get("https://catalog.api.2gis.com/3.0/items",
                             params={**params, "page": page}, timeout=20)
        result = _page_result(response, page)
        if result is None:
            break
        items = result.get("items", [])
        for item in items:
            if item.get("name"):
                phones = (contact.get("value") for group in item.get("contact_groups", [])
                          for contact in group.get("contacts", []) if contact.get("type") == "phone")
                yield Place(str(item["id"]), item["name"], item.get("address_name") or "",
                            phone=next(phones, "") or "", city_id=city_id, category=map_category(item))
        if len(items) < 10:
            break
        total = result.get("total")
        if total is not None and page * params["page_size"] >= total:
            break
