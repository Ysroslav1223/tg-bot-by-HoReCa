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


def _business_links(item):
    links = []
    for group in item.get("contact_groups") or []:
        for contact in group.get("contacts") or []:
            kind = contact.get("type")
            if kind not in {"website", "email", "telegram", "vkontakte", "vk"}:
                continue
            value = contact.get("value") or contact.get("text")
            if isinstance(value, str) and value.strip():
                value = value.strip()
                if kind == "email" and not value.startswith("mailto:"):
                    value = "mailto:" + value
                if value.startswith(("https://", "mailto:")):
                    links.append(value)
    return tuple(dict.fromkeys(links))[:8]


def map_category(item: dict) -> Category | None:
    rubrics = item.get("rubrics") or []
    # Only use unmarked rubrics when the entire response item lacks kind markers.
    if any(rubric.get("kind") for rubric in rubrics):
        rubrics = [rubric for rubric in rubrics if rubric.get("kind") == "primary"]
    categories = {_LABELS.get((rubric.get("name") or "").strip().casefold())
                  for rubric in rubrics}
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
        "type": "branch", "fields": "items.rubrics,items.contact_groups", "q": query, "page_size": 10,
    }
    # The API uses a strict lower bound. Include the first day of the window.
    params["opened_after_date"] = (since - timedelta(days=1)).isoformat()
    for page in range(1, pages + 1):
        response = httpx.get("https://catalog.api.2gis.com/3.0/items",
                             params={**params, "page": page}, timeout=20)
        result = _page_result(response, page)
        if result is None:
            break
        items = result.get("items", [])
        for item in items:
            category = map_category(item)
            if item.get("name") and category is not None:
                yield Place(str(item["id"]), item["name"], item.get("address_name") or "",
                            phone=_first_phone(item), city_id=city_id, category=category,
                            business_links=_business_links(item))
        if len(items) < 10:
            break
        total = result.get("total")
        if total is not None and page * params["page_size"] >= total:
            break
