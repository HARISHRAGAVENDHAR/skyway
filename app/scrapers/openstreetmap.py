"""Companies from OpenStreetMap, used when Google Maps gives nothing. Free, without a key."""
import re
from typing import Callable, Dict

import httpx

URL = "https://overpass-api.de/api/interpreter"
# Words in a search and the OpenStreetMap tags for that kind of business.
KINDS = [
    (r"account|audit|\btax", '["office"~"accountant|tax_advisor"]'),
    (r"lawyer|advocate|legal", '["office"="lawyer"]'),
    (r"software|\bit\b|computer", '["office"="it"]'),
    (r"hospital", '["amenity"="hospital"]'),
    (r"clinic|doctor", '["amenity"~"clinic|doctors"]'),
    (r"dent", '["amenity"="dentist"]'),
    (r"pharma", '["amenity"="pharmacy"]'),
    (r"hotel", '["tourism"="hotel"]'),
    (r"restaurant", '["amenity"="restaurant"]'),
    (r"school", '["amenity"="school"]'),
    (r"college", '["amenity"="college"]'),
    (r"jewel", '["shop"="jewelry"]'),
    (r"textile|cloth|garment", '["shop"~"clothes|fabric"]'),
    (r"supermarket|grocer", '["shop"~"supermarket|convenience"]'),
    (r"logistic|transport|courier", '["office"~"logistics|courier|moving_company"]'),
    (r"estate|property", '["office"~"estate_agent|property_management"]'),
    (r"insurance", '["office"="insurance"]'),
    (r"financ", '["office"="financial"]'),
    (r"manufactur|factory|industr", '["man_made"="works"]'),
    (r"shop|store|retail|showroom", '["shop"]'),
    (r"compan|office", '["office"="company"]'),
]


def split_query(query: str):
    """'Hospitals in Karur' -> ('Hospitals', 'Karur')"""
    parts = re.split(r"\s+in\s+", query.strip(), maxsplit=1, flags=re.I)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else (query.strip(), "")


def build_query(query: str, limit: int) -> str:
    """Overpass query, or '' when the search names no place."""
    what, city = split_query(query)
    place = re.sub(r'["\\\n;]', "", city.split(",")[0]).strip()
    if not place:
        return ""
    tags = next((t for pattern, t in KINDS if re.search(pattern, what, re.I)), "")
    if not tags:
        words = [re.escape(w) for w in re.findall(r"\w{4,}", what)]
        if not words:
            return ""
        tags = f'["name"~"{"|".join(words)}",i]'
    return (f'[out:json][timeout:40];(area["name"="{place}"]["boundary"="administrative"];'
            f'area["name:en"="{place}"]["boundary"="administrative"];)->.a;nwr{tags}["name"](area.a);out tags {limit};')


def search_openstreetmap(query: str, max_results: int, on_place: Callable[[Dict[str, str]], None],
                         should_stop: Callable[[], bool] = lambda: False) -> int:
    overpass = build_query(query, max_results)
    if not overpass:
        raise ValueError("Write the search like this: Hospitals in Karur")
    resp = httpx.post(URL, data={"data": overpass}, timeout=60, headers={"User-Agent": "Skyway/1.0"})
    resp.raise_for_status()
    what, _ = split_query(query)
    count = 0
    for item in resp.json().get("elements", []):
        if should_stop():
            break
        tags = item.get("tags", {})
        count += 1
        on_place({
            "company_name": tags.get("name:en") or tags["name"],
            "industry_profession": what,
            "phone": (tags.get("phone") or tags.get("contact:phone") or tags.get("contact:mobile") or "").split(";")[0],
            "email": (tags.get("email") or tags.get("contact:email") or "").split(";")[0],
            "website": tags.get("website") or tags.get("contact:website") or "",
            "address": "",
        })
    return count
