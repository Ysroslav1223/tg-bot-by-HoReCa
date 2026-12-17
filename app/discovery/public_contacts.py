"""Public venue contacts. Requests go only to known hosts, never arbitrary post URLs."""
import os
import re
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from psycopg.types.json import Jsonb

from .local import address_text, normalized

GUIDE = "https://visit-kaliningrad.ru"
SITES = "chachapuri-rest.ru,pahnet-zharenim.ru,osminogislon.ru"


def title(value):
    value = normalized(value.split(",")[0]).replace("&", " и ")
    value = re.sub(r"^(?:ресторан|кафе|кофейня|отель|гостиница|глэмпинг)\s+", "", value)
    return "".join(re.findall(r"\w+", value))


def address(value, city):
    text = address_text(value)
    text = re.sub(r"^(?:г )?" + re.escape(normalized(city)) + r"\s+", "", text)
    return re.sub(r"^генерала? ", "", text)


def directory(client, section):
    prefix = f"/{section}/"
    pages = min(30, max(1, int(os.getenv("CONTACT_INDEX_PAGES", "20"))))
    seen = set()
    for n in range(1, pages + 1):
        response = client.get(GUIDE + prefix, params={"PAGEN_1": n})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for a in soup.select(f'a[href^="{prefix}"]'):
            path = a["href"]
            if path in seen or not re.fullmatch(prefix + r"[\w-]+/", path):
                continue
            seen.add(path)
            yield GUIDE + path, title(a.get_text(" ", strip=True))
        if not soup.select_one(f'a[href*="PAGEN_1={n+1}"]'):
            break


def add(result, value, source, *, department=False):
    v = value.strip()
    if v.startswith("tel:"):
        digits = re.sub(r"\D", "", v[4:])
        if not re.fullmatch("[78][0-9]{10}", digits):
            return
        kind, v = "Телефон", "+7" + digits[1:]
    elif v.startswith("mailto:"):
        v = v[7:].split("?")[0]
        if not re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", v):
            return
        kind = "Почта"
    elif re.fullmatch(r"https://(?:www\.)?(?:t\.me|vk\.(?:com|ru))/[\w.]{3,64}/?", v):
        kind = "Telegram" if "t.me/" in v else "ВКонтакте"
    elif re.fullmatch(r"https://[\w.-]+\.[a-zа-я]{2,}(?:/[\w./-]*)?", v, re.I):
        if urlsplit(v).hostname in ("vk.com", "vk.ru", "t.me"):
            return
        kind = "Сайт"
    else:
        return
    if len(v) > 160:
        return
    if department:
        kind = "Сотрудничество"
    result.setdefault(kind, {"value": v, "source": source})


def from_guide(place, html, url):
    soup = BeautifulSoup(html, "html.parser")
    if not soup.h1 or title(soup.h1.get_text(" ", strip=True)) != title(place["name"]):
        return {}
    addresses = [a.get_text(" ", strip=True) for a in soup.select(".vi-table__map li")
                 if re.search(r"\d", a.get_text())]
    city = place["city"]
    if len(addresses) != 1 or normalized(city) not in normalized(addresses[0]):
        return {}
    if address(addresses[0], city) != address(place["address"], city):
        return {}
    result = {}
    for link in soup.select(".vi-table__description a[href]"):
        add(result, link["href"], url)
    return result


def from_post(place, html, url):
    channel, number = url.split("/")[-2:]
    soup = BeautifulSoup(html, "html.parser")
    body = soup.select_one(f'[data-post="{channel}/{number}"] .tgme_widget_message_text')
    if not body:
        return {}
    result = {}
    # Only a link whose own label is the venue name can identify it in a digest.
    for a in body.select("a[href]"):
        if title(a.get_text(" ", strip=True)) == title(place["name"]):
            add(result, a["href"], url)
    return result


def from_site(place, html, url):
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    if title(place["name"]) not in title(text.replace(",", " ")) or normalized(place["city"]) not in normalized(text):
        return {}
    street = address(place["address"], place["city"])
    if not re.search(r"(?<!\w)" + re.escape(street) + r"(?!\w|\s*[/\-])", address_text(text)):
        return {}
    result = {}
    for a in soup.select("a[href]"):
        label = a.parent.get_text(" ", strip=True)
        if re.search(r"личный|разработчик|веб-студия", label, re.I):
            continue
        if not a["href"].startswith(("tel:", "mailto:", "https://vk.com/", "https://vk.ru/", "https://t.me/")):
            continue
        partner = len(label) < 160 and bool(re.search(r"сотруднич|партн[её]р|для поставщиков", label, re.I))
        add(result, a["href"], url, department=partner)
    if result:
        add(result, url, url)
    return result


def get_page(client, url):
    with client.stream("GET", url) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > 2_000_000:
                return ""
        return body.decode("utf-8", "replace")


def collect(db, limit):
    rows = db.execute("""
        SELECT o.id,o.payload FROM organizations o
        LEFT JOIN hybrid_jobs j ON j.kind='public_contact' AND j.job_key=o.id::text
        WHERE NOT o.demo AND o.status IN ('VERIFIED','PROBABLE') AND o.payload IS NOT NULL
          AND (j.updated_at IS NULL OR j.updated_at < now() - make_interval(days =>
              CASE WHEN j.status='ERROR' THEN 1 ELSE %s END))
        ORDER BY j.updated_at NULLS FIRST, o.last_verified_at DESC, o.id LIMIT %s
    """, (max(1, int(os.getenv("CONTACT_RETRY_DAYS", "7"))), limit)).fetchall()
    summary = dict(checked=len(rows), found=0, errors=0, tokens=0)
    if not rows:
        return summary
    index = {}
    sites = {}
    hosts = [h.strip() for h in os.getenv("CONTACT_SITES", SITES).split(",")
             if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", h.strip())][:12]
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for org, payload in rows:
            place = payload["place"]
            found = {}
            failed = False
            section = "accommodation" if payload["finding"]["category"] in ("Отели", "Глэмпинги") else "food"
            if section not in index:
                index[section] = []
                try:
                    index[section].extend(directory(client, section))
                except httpx.HTTPError:
                    summary["errors"] += 1
            targets = [(url, from_guide, url) for url, label in index[section]
                       if title(place["name"]) in label][:3]
            for url in payload["sources"]:
                if re.fullmatch(r"https://t\.me/\w+/\d+", url):
                    channel, number = url.split("/")[-2:]
                    targets.append((f"https://t.me/s/{channel}?before={int(number)+1}", from_post, url))
                elif re.fullmatch(r"https://2gis.ru/firm/\d+", url):
                    if place.get("phone"):
                        add(found, "tel:" + place["phone"], url)
                    for link in place.get("business_links", ()):
                        add(found, link, url)
            targets.extend(("https://" + h + "/", from_site, "https://" + h + "/") for h in hosts)
            for url, parser, source in targets:
                try:
                    if url not in sites:
                        sites[url] = get_page(client, url)
                    for kind, item in parser(place, sites[url], source).items():
                        found.setdefault(kind, item)
                except httpx.HTTPError:
                    failed = True
                    summary["errors"] += 1
            with db.transaction():
                current = db.execute("""SELECT payload FROM organizations WHERE id=%s
                    AND status IN ('VERIFIED','PROBABLE') FOR UPDATE""", (org,)).fetchone()
                if not current or current[0] != payload:
                    continue
                if found:
                    summary["found"] += 1
                    payload["public_contacts"] = found
                    db.execute("UPDATE organizations SET payload=%s WHERE id=%s", (Jsonb(payload), org))
                status = "FOUND" if found else "ERROR" if failed else "NOT_FOUND"
                db.execute("""
                    INSERT INTO hybrid_jobs(kind,job_key,status,result) VALUES ('public_contact',%s,%s,%s)
                    ON CONFLICT(kind,job_key) DO UPDATE SET status=excluded.status,
                        result=excluded.result,updated_at=now()
                """, (str(org), status, Jsonb(found)))
    return summary
