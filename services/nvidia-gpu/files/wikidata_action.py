# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search Wikidata using MediaWiki Action API and render the usual SearXNG infobox."""
import re
from calendar import monthrange
from decimal import Decimal
from urllib.parse import quote, urlencode

from searx.engines import wikidata
from searx.engines.wikipedia import get_wiki_params
from searx.network import get
from searx.network.client import NO_IMPERSONATE
from searx.wikidata import get_wikidata_headers
from searx.wikidata_properties import (
    WDAmountAttribute, WDArticle, WDDateAttribute, WDGeoAttribute,
    WDImageAttribute, WDLabelAttribute, WDURLAttribute, get_attributes,
)

about = wikidata.about
language_support = wikidata.language_support
fetch_traits = wikidata.fetch_traits
setup = wikidata.setup
ACTION = "https://www.wikidata.org/w/api.php"
ENTITY = "http://www.wikidata.org/entity/"
ENTITY_ID = re.compile(r"Q[1-9][0-9]*")


def action_url(**parameters):
    query = urlencode({"format": "json", "formatversion": 2, **parameters})
    return f"{ACTION}?{query}"


def request(query, params):
    language, _ = get_wiki_params(params["searxng_locale"], traits)
    language = language or "en"
    params["language"] = language
    params["url"] = action_url(action="wbsearchentities", search=query, language=language,
                               type="item", limit="1")
    params["headers"].update(get_wikidata_headers())
    params["headers"]["Accept"] = "application/json"
    params["impersonate"] = NO_IMPERSONATE


def body(response):
    payload = response.json()
    if payload.get("error"):
        raise ValueError("Wikidata Action API reported an error")
    return payload


def get_entities(ids, request_timeout=None, **parameters):
    options = {"timeout": request_timeout} if request_timeout is not None else {}
    upstream = get(action_url(action="wbgetentities", ids="|".join(ids), **parameters),
                   headers={**get_wikidata_headers(), "Accept": "application/json"},
                   impersonate=NO_IMPERSONATE, raise_for_httperror=True, **options)
    return body(upstream)["entities"]


def response(resp):
    matches = body(resp)["search"]
    if not matches:
        return []
    entity = matches[0]["id"]
    if not ENTITY_ID.fullmatch(entity) or ENTITY + entity in wikidata.DUMMY_ENTITY_URLS:
        return []
    language = resp.search_params["language"]
    attributes = get_attributes(language)
    languages = "|".join(dict.fromkeys((language, "en")))
    sites = "|".join(dict.fromkeys((language.replace("-", "_") + "wiki", "enwiki")))
    item = get_entities([entity], languages=languages, sitefilter=sites,
                        props="labels|descriptions|claims|sitelinks/urls")[entity]
    if "missing" in item:
        return []
    related_ids = sorted({
        value["id"] for attribute in attributes if isinstance(attribute, WDLabelAttribute)
        for value in statement_values(item.get("claims", {}).get(attribute.name, []))
        if isinstance(value, dict) and ENTITY_ID.fullmatch(value.get("id", ""))
    })
    related = {}
    for offset in range(0, len(related_ids), 50):
        batch = related_ids[offset:offset + 50]
        related.update(get_entities(batch, languages=languages, props="labels"))
    return render_action(item, related, attributes, language)


def translated(entity, key, language, default=""):
    translations = entity.get(key) or {}
    return (translations.get(language) or translations.get("en") or {}).get("value", default)


def statement_values(statements, truthy=True):
    if truthy:
        preferred = [row for row in statements if row["rank"] == "preferred"]
        statements = preferred or [row for row in statements if row["rank"] == "normal"]
    return [row["mainsnak"]["datavalue"]["value"]
            for row in statements if row["mainsnak"].get("snaktype") == "value"]


def number(value):
    return format(Decimal(str(value)).normalize(), "f")


def compose(item, related, attributes, language):
    row = {
        "item": ENTITY + item["id"],
        "itemLabel": translated(item, "labels", language, item["id"]),
        "itemDescription": translated(item, "descriptions", language),
    }
    for attribute in attributes:
        name = attribute.name
        if isinstance(attribute, WDArticle):
            site = attribute.language.replace("-", "_") + "wiki"
            link = item.get("sitelinks", {}).get(site, {})
            if link.get("url"):
                row["article" + attribute.language] = link["url"]
            continue
        values = statement_values(item.get("claims", {}).get(name, []),
                                  truthy=not isinstance(attribute, (WDDateAttribute, WDGeoAttribute)))
        if not values:
            continue
        first = values[0]
        if isinstance(attribute, WDAmountAttribute):
            if isinstance(first, dict) and "amount" in first:
                row[name] = number(first["amount"])
                if first["unit"] != "1":
                    row[name + "Unit"] = first["unit"]
            elif isinstance(first, str):
                row[name] = first
        elif isinstance(attribute, WDDateAttribute):
            row[name] = rdf_date(first)
            row[name + "timePrecision"] = str(first["precision"])
        elif isinstance(attribute, WDGeoAttribute):
            row[name + "Lat"] = number(first["latitude"])
            row[name + "Long"] = number(first["longitude"])
        elif isinstance(attribute, WDLabelAttribute):
            labels = [translated(related.get(value["id"], {}), "labels", language, value["id"])
                      if isinstance(value, dict) and "id" in value else str(value) for value in values]
            row[name + "Labels"] = ", ".join(dict.fromkeys(labels))
        elif isinstance(attribute, WDImageAttribute):
            row[name + "s"] = ", ".join(quote(value, safe="") for value in dict.fromkeys(values))
        else:
            rendered = (number(value["amount"]) if isinstance(value, dict) and "amount" in value
                        else str(value) for value in values)
            row[name + "s"] = ", ".join(dict.fromkeys(rendered))
    return row


JULIAN_CALENDAR = "Q1985786"
GREGORIAN_CALENDAR = "Q1985727"

def julian_day(year, month, day):
    shifted_year = year + 4800 - (14 - month) // 12
    shifted_month = month + 12 * ((14 - month) // 12) - 3
    return day + (153 * shifted_month + 2) // 5 + 365 * shifted_year + shifted_year // 4 - 32083

def gregorian_date(day_number):
    shifted = day_number + 32044
    century = (4 * shifted + 3) // 146097
    remaining_days = shifted - (146097 * century) // 4
    year_cycle = (4 * remaining_days + 3) // 1461
    day_of_cycle = remaining_days - (1461 * year_cycle) // 4
    month_cycle = (5 * day_of_cycle + 2) // 153
    day = day_of_cycle - (153 * month_cycle + 2) // 5 + 1
    month = month_cycle + 3 - 12 * (month_cycle // 10)
    year = 100 * century + year_cycle - 4800 + month_cycle // 10
    return year, month, day

def rdf_date(value):
    """Render the Wikibase JSON time with the legacy RDF calendar and precision."""
    raw = value["time"]
    parsed = re.fullmatch(r"([+-])([0-9]+)-([0-9]{2})-([0-9]{2})T(.+)", raw)
    if not parsed:
        return raw
    sign, year_text, month_text, day_text, time = parsed.groups()
    year, month, day = map(int, (year_text, month_text, day_text))
    if year == 0:
        return raw
    precision = value["precision"]
    calendar = value["calendarmodel"].rsplit("/", 1)[-1]
    if calendar not in (JULIAN_CALENDAR, GREGORIAN_CALENDAR) and precision >= 11:
        return raw
    if sign == "-":
        year = (1 if precision >= 9 else 0) - year
    month = min(max(month, 1), 12) if precision >= 10 else 1
    day = max(day, 1) if precision >= 11 else 1
    jdn = julian_day(year, month, day)
    if calendar == JULIAN_CALENDAR and precision >= 11 and 0 < jdn and year <= 1465072:
        year, month, day = gregorian_date(jdn)
    else:
        day = min(day, monthrange(year, month)[1])
    return f"{'-' if year < 0 else ''}{abs(year):04d}-{month:02d}-{day:02d}T{time}"

def render_action(item, related, attributes, language):
    values = compose(item, related, attributes, language)
    results = wikidata.get_results(values, attributes, language)
    infobox = next((result for result in results if "infobox" in result), None)
    if infobox is None:
        return results
    urls = infobox["urls"]
    for attr in attributes:
        if not isinstance(attr, WDURLAttribute):
            continue
        candidates = statement_values(item.get("claims", {}).get(attr.name, []))
        for candidate in candidates[1:]:
            if isinstance(attr, WDImageAttribute):
                candidate = quote(candidate, safe="")
            url = attr.get_str({attr.name + "s": candidate}, language)
            if url:
                extra = {"title": attr.get_label(language), "url": url, **attr.kwargs}
                if extra not in urls:
                    urls.insert(-1, extra)
    return results
