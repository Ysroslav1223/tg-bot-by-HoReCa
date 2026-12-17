"""Cross-check recent map listings against public channel posts without model calls."""
import os
import re
import sys
import unicodedata
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from .domain import Category, Finding, Place, Report, ReviewOutcome, cutoff, first_full_month
from .maps import candidates
from .service import IncompleteResearch
from .telegram import collect_posts

EVENT = re.compile(r"\b(?:открыл(?:ся|ась|ось|ись|и|а|о)?|заработал[аои]?|начал[аои]? работу|"
                   r"принял[аои]? первых гостей|открытие состоялось)\b", re.I)
EXCLUDE = re.compile(r"не открыл|не заработал|не начал|не принял|старом месте|откроет|планиру|скоро|ремонт|переезд|"
                     r"переех|вновь|повторно|ребрендинг|закрыл|закрыт|прекратил[аио]? работу|однажды|год назад|лет назад", re.I)
MONTHS = "январ феврал март апрел ма[йея] июн июл август сентябр октябр ноябр декабр".split()



def normalized(value):
    # Keep one character per input position so spans refer to the original post.
    text = "".join(unicodedata.normalize("NFD", c.lower())[0] if c.isalpha() else c
                   for c in value)
    return text.translate(str.maketrans("aceopxy", "асеорху"))


def address_text(value):
    text = normalized(value)
    text = re.sub(r"\b(?:ул(?:ица)?|дом|д)\b\.?", " ", text)
    text = re.sub(r"\bпр(?:осп(?:ект)?|-т)\b\.?", "проспект", text)
    return " ".join(re.findall(r"[\w]+|[/\-]", text))


def evidence(card, text):
    """Match one location, keeping neighbouring entries in digests separate."""
    name = normalized(card.name.split(",")[0]).strip()
    address = address_text(card.address)
    if len(name) < 2 or not re.search(r"\d", address) or not re.search(r"[а-яa-z]", address):
        return
    title = re.escape(name).replace(r"\&", r"\s*(?:&|и)\s*")
    building = rf"(?<!\w){re.escape(address)}(?!\w|\s*[/\-]|\s+(?:корпус|корп|стр|к)\b)"
    for hit in re.finditer(rf"(?<!\w){title}(?!\w)", normalized(text)):
        left, right = hit.span()
        prefix = text[max(0, left-170):left]
        prefix = re.split(r"[!?…]|\.\s+(?=[А-Я])|📍", prefix)[-1]
        prefix = re.split(r"(?:этаж|этаж[ае])\s+(?=[А-ЯЁ])", prefix)[-1]
        # In a replacement announcement the event belongs to the new tenant.
        prefix = re.split(r"на (?:его|её|ее|их) месте", prefix, flags=re.I)[-1]
        suffix = text[right:right+310]
        suffix = "📍".join(suffix.split("📍")[:2])
        if "📍" in suffix:
            desc, location = suffix.split("📍", 1)
            location = re.split(r"[!?] |📍", location)[0]
            location = re.split(r"(?<=\d) (?=[А-ЯЁ])", location)[0]
            if not re.search(building, address_text(location)):
                continue
            if "," in location and not re.search(r"\d", location.split(",")[0]):
                region = location.split(",")[0].strip()
                if re.fullmatch(r"[А-ЯЁ][а-яё-]+", region) and normalized(region) != normalized(card.city):
                    continue
            snippet = prefix + text[left:right] + desc + "📍" + location
        else:
            suffix = re.split(r"[!?…]|\.\s+(?=[А-Я])", suffix)[0]
            snippet = prefix + text[left:right] + suffix
        if not re.search(building, address_text(snippet)):
            continue
        # Exclude an explicitly named different city, even on a regional channel.
        if card.city.casefold() == "калининград" and re.search(
            r"\b(?:гурьевск|светлогорск|зеленоградск|балтийск|черняховск|советск|пионерск(?:ий|ом)|московск(?:ая|ой) область)\w*\b",
            snippet, re.I
        ) and not re.search(r"\bКалининград(?:е)?\b", snippet, re.I):
            continue
        city = re.search(r"\b(?:город|г\.)\s*([А-ЯЁ][а-яё-]+)", snippet)
        if city and normalized(city[1]) != normalized(card.city):
            continue
        event = EVENT.search(snippet)
        if event:
            start = len(prefix)
            between = (snippet[event.end():start] if event.start() < start
                       else snippet[start + len(name):event.start()])
            if re.search(r"«[^»]+»|на (?:его|её|ее|их) месте", between, re.I):
                continue
        if len(EVENT.findall(snippet)) == 1 and not EXCLUDE.search(snippet):
            yield snippet.strip()


def opening_period(text, published):
    """Only explicit dates or relative phrases tied to a dated post."""
    if not published:
        return None
    try:
        stamp = datetime.fromisoformat(published)
    except ValueError:
        return None
    if not stamp.tzinfo:
        return None
    day = stamp.astimezone(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))).date()
    # Ignore event dates in other sentences and after an address marker.
    sentence = next((line for line in re.split(r"📍|[!?;]|\.\s+", text) if EVENT.search(line)), "")
    if not sentence:
        return None
    text = sentence.casefold()
    periods = set()
    for word, delta in (("сегодня", 0), ("вчера", 1), ("позавчера", 2)):
        if re.search(rf"\b{word}\b", text):
            periods.add((day - timedelta(days=delta)).isoformat())
    periods.update(re.findall(r"\b\d{4}-\d\d-\d\d\b", text))
    for d, m, y in re.findall(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text):
        periods.add(f"{y}-{int(m):02}-{int(d):02}")
    for m, stem in enumerate(MONTHS, 1):
        for d, y in re.findall(rf"\b(?:(\d{{1,2}})\s+)?{stem}[а-я]{{0,2}}\s+(\d{{4}})\b", text):
            periods.add(f"{y}-{m:02}" + (f"-{int(d):02}" if d else ""))
    if len(periods) != 1:
        return None
    period = periods.pop()
    try:
        first = date.fromisoformat(period if len(period) == 10 else period + "-01")
    except ValueError:
        return None
    return period if first <= day else None


def verify_pair(place, today, *, current_maps=None):
    cards = [Place(**v) for v in place.versions if v.get("source_type") == "DGIS"
             and (current_maps is None or v["id"] in current_maps)]
    posts = [v for v in place.versions if v.get("source_type") == "TELEGRAM"]
    if len({c.id for c in cards}) > 1:
        return ReviewOutcome.CONFLICT
    if cards:
        card = next((c for c in cards if c.address == place.address), cards[-1])
        if not card.id.isdigit() or not card.category or not card.address.strip():
            return IncompleteResearch("У карточки нет адреса, категории или идентификатора.")
        maps = [f"https://2gis.ru/firm/{card.id}"]
    else:
        mentions = [p for p in posts if p.get("category") in set(Category)
                    and p.get("name") and p.get("address") and p.get("city")]
        if not mentions:
            return IncompleteResearch("Нет полной карточки с категорией и адресом.")
        card = Place(**mentions[-1])
        locality = re.match(r"^(?:г\.\s*)?([А-ЯЁ][а-яё-]+),\s*(?:ул\.|улица|проспект|пер\.)", card.address)
        if locality and normalized(locality[1]) != normalized(card.city):
            return IncompleteResearch("Другой населённый пункт.")
        maps = []
    matches, hints = {}, []
    identified = False
    for post in posts:
        if post.get("city") and normalized(post["city"]) != normalized(card.city):
            continue
        url = post.get("source_url", "")
        if not re.fullmatch(r"https://t\.me/\w+/\d+", url):
            continue
        try:
            published = datetime.fromisoformat(post["published_at"])
        except (KeyError, ValueError, TypeError):
            continue
        day = published.astimezone(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Kaliningrad"))).date()
        if not published.tzinfo or not cutoff(today) <= day <= today:
            continue
        for snippet in evidence(card, post["excerpt"]):
            identified = True
            if post.get("category") and post["category"] != card.category:
                return ReviewOutcome.CONFLICT
            period = opening_period(snippet, post["published_at"])
            if period:
                matches[period] = (url, snippet)
            elif not re.search(r"\b(?:19|20)\d{2}\b|год[ау]? назад|лет назад|юбиле|в прошлом|недел[ьи] назад", snippet, re.I):
                hints.append((day, url, snippet))
            else:
                return IncompleteResearch("Нужна проверка даты открытия.")
    info = Finding(None, True, None, None, None, card.category)
    if not identified:
        if not maps or current_maps is None:
            return IncompleteResearch("Нет подтверждения недавнего открытия.")
        return Report(card, "2ГИС · фильтр открытий за полгода", maps, info,
                      probable=True, basis="DGIS", map_since=cutoff(today))
    basis = "BOTH" if maps else "TELEGRAM"
    since = cutoff(today) if maps else None
    if not matches:
        day, url, snippet = min(hints)
        return Report(card, snippet, [url, *maps], info, probable=not maps,
                      opening_hint=day, basis=basis, map_since=since)
    if len({key[:7] for key in matches}) != 1 or sum(len(k) == 10 for k in matches) > 1:
        return ReviewOutcome.CONFLICT
    period = max(matches)
    url, snippet = matches[period]
    opened = date.fromisoformat(period) if len(period) == 10 else None
    if opened and opened < cutoff(today) and maps:
        return ReviewOutcome.CONFLICT
    if not opened and period < first_full_month(today):
        return IncompleteResearch("Месяц открытия за границей периода.")
    info = replace(info, opened=opened, opening_month=None if opened else period)
    return Report(card, snippet, [url, *maps], info, probable=not maps,
                  basis=basis, map_since=since)


VENUES = {"кафе": Category.CAFE, "кофейня": Category.CAFE,
          "ресторан": Category.RESTAURANT, "рёберная": Category.RESTAURANT,
          "реберная": Category.RESTAURANT, "отель": Category.HOTEL,
          "гостиница": Category.HOTEL, "глэмпинг": Category.GLAMPING}
TITLE = re.compile(r"\b(" + "|".join(VENUES) + r")\s+«([^«»\n]{2,60})»", re.I)
ADDRESS = re.compile(
    r"📍\s*(?:г\.\s*)?([А-ЯЁа-яё-]+),\s*([А-ЯЁа-яё .-]{2,65}?,\s*\d+[а-яё]?(?:/\d+)?)"
    r"(?![\w/-]|\s+(?:корпус|корп|стр|к)\b)", re.I)


def public_mentions(url, post, city):
    text = post["text"]
    for hit in TITLE.finditer(text):
        location = ADDRESS.search(text, hit.end(), hit.end() + 310)
        if not location or normalized(location[1]) != normalized(city):
            continue
        if TITLE.search(text, hit.end(), location.start()) or "📍" in text[hit.end():location.start()]:
            continue
        mention = Place(url, hit[2], location[2], city=city, source_type="TELEGRAM",
                        source_url=url, category=VENUES[hit[1].lower()],
                        published_at=post["published"])
        snippet = next(evidence(mention, text), None)
        if snippet:
            yield replace(mention, excerpt=snippet)


def collect_local(args, today, db=None):
    since = cutoff(today)
    cards, failures = {}, []
    queries = [args.query] if args.query else [c.value for c in Category]
    for query in queries:
        try:
            for card in candidates(args.city_id, query, args.pages, since, os.environ["DGIS_API_KEY"]):
                cards[card.id] = replace(card, city=args.city)
        except (httpx.HTTPError, RuntimeError) as exc:
            failures.append(f"2ГИС {query}: {type(exc).__name__}")
    posts = {}
    if not args.skip_telegram:
        try:
            from .telegram import use_previews
            if db is not None and use_previews():
                from .feed import cached_posts
                posts = cached_posts(db, since, args.pages)
            else:
                posts = collect_posts(f"{args.city} открытие", since, args.pages)
        except Exception as exc:
            failures.append(f"Telegram: {type(exc).__name__}")
    # A channel can mention a venue missing from the first category pages.
    # Only request public names, bounded separately from pagination.
    looked_up = {normalized(c.name.split(",")[0]) for c in cards.values()}
    remaining = min(args.limit, 8)
    for post in posts.values():
        for hit in re.finditer(r'«([^«»\n]{2,60})»', post["text"]):
            title = hit[1]
            context = post["text"][max(0, hit.start()-100):hit.end()+160]
            if (not remaining or normalized(title) in looked_up or not EVENT.search(context)
                    or not re.search(r"\d", context) or args.query):
                continue
            remaining -= 1
            looked_up.add(normalized(title))
            try:
                for card in candidates(args.city_id, title, 1, since, os.environ["DGIS_API_KEY"]):
                    card = replace(card, city=args.city)
                    if any(evidence(card, post["text"])):
                        cards.setdefault(card.id, card)
            except (httpx.HTTPError, RuntimeError) as exc:
                failures.append(f"2ГИС: {type(exc).__name__}")
    linked = []
    for url, post in posts.items():
        for card in cards.values():
            for snippet in evidence(card, post["text"]):
                linked.append(Place(url, card.name, card.address, city=args.city,
                                    source_type="TELEGRAM", source_url=url, category=card.category,
                                    published_at=post["published"], excerpt=snippet))
    print(f"2ГИС: {len(cards)}, Telegram: {len(posts)}, совпадений: {len(linked)}. "
          "Веб-поиск отключён.", file=sys.stderr)
    extra = []
    limit = getattr(args, "ai_posts", 0)
    if db is not None and posts and not args.skip_telegram:
        from .enrich import resolve_posts
        try:
            extra = resolve_posts(db, args, posts, linked, min(limit, args.max_calls), since)
        except Exception as exc:
            print(f"ИИ недоступен: {type(exc).__name__}", file=sys.stderr)
    standalone = []
    known = {(p.source_url, normalized(p.name.split(",")[0])) for p in [*linked, *extra] if p.category}
    for url, post in posts.items():
        for mention in public_mentions(url, post, args.city):
            if (url, normalized(mention.name)) not in known and not args.query:
                standalone.append(mention)
    for failure in failures:
        print(failure, file=sys.stderr)
    return [*cards.values(), *linked, *extra, *standalone], failures
