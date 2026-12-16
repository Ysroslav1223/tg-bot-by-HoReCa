from datetime import date, timedelta
from collections.abc import Iterator

import httpx

from .domain import Place


def candidates(city_id: str, query: str, pages: int, since: date, api_key: str) -> Iterator[Place]:
    params = {
        "key": api_key, "city_id": city_id,
        "type": "branch", "q": query, "page_size": 10,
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
                            phone=next(phones, "") or "", city_id=city_id)
        if len(items) < 10:
            break
