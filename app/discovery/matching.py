import re
from collections.abc import Iterable
from dataclasses import replace

from .domain import Place


def words(value: str) -> str:
    return " ".join(re.findall(r"[a-zа-я0-9]+", (value or "").lower().replace("ё", "е")))


def identity(place: Place):
    name = words(place.name)
    name = re.sub(r"\b(ресторан|кафе|кофейня|отель|гостиница|глэмпинг)\b", "", name)
    name = name.replace(" ", "").translate(str.maketrans(
        "абвгдезиклмнопрстуфыэ", "abvgdeziklmnoprstufye"))
    city = words(place.city)
    address = words((place.address or "").replace("/", " дробь "))
    address = re.sub(r"^(г|город) ", "", address)
    if city and address.startswith(city + " "):
        address = address[len(city) + 1:]
    address = re.sub(r"\b(улица|ул|дом|д)\b", "", address).replace(" ", "")
    phone = re.sub(r"\D", "", place.phone or "")
    if len(phone) == 11 and phone[0] in "78":
        phone = phone[1:]
    return name, address, phone, city


def same_card(left: Place, right: Place) -> bool:
    # A post can mention several venues. Only map IDs identify a branch.
    return bool(left.id and left.source_type in {"DGIS", "YANDEX_MAPS"}
                and (left.source_type, left.id) == (right.source_type, right.id))


def branch_conflict(left: Place, right: Place) -> bool:
    """Different cards from one map need corroborating branch details."""
    if (not left.id or not right.id or left.id == right.id
            or left.source_type != right.source_type
            or left.source_type not in {"DGIS", "YANDEX_MAPS"}):
        return False
    _, address, phone, _ = identity(left)
    _, other_address, other_phone, _ = identity(right)
    return (not address or address != other_address
            or bool(phone and other_phone and phone != other_phone))


def matches(left: Place, right: Place) -> bool:
    if same_card(left, right):
        return True
    if branch_conflict(left, right):
        return False
    if left.city_id and right.city_id and left.city_id != right.city_id:
        return False
    first = identity(left)
    second = identity(right)
    for index in (0, 1, 3):
        if first[index] and second[index] and first[index] != second[index]:
            return False
    return sum(bool(a and a == b) for a, b in zip(first[:3], second[:3])) >= 2


def representative(group: list[Place]) -> Place:
    def first(field):
        return next((getattr(p, field) for p in group if getattr(p, field)), "")

    return replace(group[0], name=first("name"), address=first("address"),
                   phone=first("phone"), city=first("city"), city_id=first("city_id"))


def group_places(places: Iterable[Place]) -> list[list[Place]]:
    # Resolve fully addressed branches before ambiguous records with a shared phone.
    ordered = sorted(places, key=lambda p: (bool(p.address and p.name),
                                           bool(p.city), bool(p.phone), p.source_type, p.id, p.name, p.address, p.phone, p.published_at, p.excerpt), reverse=True)
    groups: list[list[Place]] = []
    for place in ordered:
        exact = [g for g in groups if any(same_card(place, p) for p in g)]
        possible = exact or [g for g in groups if matches(place, representative(g))
                             and not any(branch_conflict(place, member) for member in g)]
        if len(possible) == 1:
            possible[0].append(place)
        else:
            groups.append([place])
    return groups
