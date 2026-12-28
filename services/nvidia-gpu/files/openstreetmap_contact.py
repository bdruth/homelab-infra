# SPDX-License-Identifier: AGPL-3.0-or-later
"""Identify SearXNG to Nominatim and enrich results through the Wikidata Action API."""

from typing import TYPE_CHECKING
from urllib.parse import quote

from curl_cffi.requests.exceptions import RequestException

from searx import get_setting
from searx.engines import openstreetmap
from searx.engines.wikidata_action import ENTITY_ID, get_entities, statement_values, translated
from searx.exceptions import SearxEngineAccessDeniedException
from searx.network.client import NO_IMPERSONATE
from searx.utils import searxng_useragent

if TYPE_CHECKING:
    from searx.search.processors.online import OnlineParams

about = openstreetmap.about
categories = openstreetmap.categories
paging = openstreetmap.paging
language_support = openstreetmap.language_support
response = openstreetmap.response


def setup(_settings: dict) -> bool:
    if not get_setting("general.contact_url"):
        return False
    # This role registers a single map engine. Replace its enrichment callback
    # at setup so the ordinary upstream geocoding and result rendering stay in use.
    openstreetmap.fetch_wikidata = fetch_wikidata
    return True


def request(query: str, params: "OnlineParams") -> None:
    openstreetmap.request(query, params)
    params["headers"]["User-Agent"] = searxng_useragent(get_setting("general.contact_url"))
    params["impersonate"] = NO_IMPERSONATE


def fetch_wikidata(nominatim_json, user_language):
    """Enrich OpenStreetMap results with one batch of Wikidata entities."""
    results_by_id = {}
    for result in nominatim_json:
        tags = result["extratags"]
        entity_id = tags.get("wikidata", tags.get("wikidata link")) or ""
        if ENTITY_ID.fullmatch(entity_id):
            results_by_id.setdefault(entity_id, []).append(result)
    if not results_by_id:
        return

    language = "en" if user_language == "all" else user_language.split("-", 1)[0]
    languages = "|".join(dict.fromkeys((language, "en")))
    site = language.replace("-", "_") + "wiki"
    ids = list(results_by_id)
    try:
        entities = get_entities(
            ids, languages=languages, sitefilter=site,
            props="labels|claims|sitelinks", request_timeout=2.25,
        )
    except (RequestException, SearxEngineAccessDeniedException, ValueError, KeyError):
        # A Wikimedia outage should not discard the primary Nominatim results.
        return
    for entity_id, item in entities.items():
        if entity_id not in results_by_id or "missing" in item:
            continue
        claims = item.get("claims") or {}
        wikidata = {
            "itemLabel": translated(item, "labels", language, entity_id),
            "image": first_media(claims, ("P18", "P8517", "P4291", "P5252", "P3451",
                                          "P4640", "P5775", "P2716", "P1801", "P4896")),
            "image_sign": first_media(claims, ("P1766", "P8505", "P8667")),
            "image_symbol": first_media(claims, ("P41", "P94", "P154", "P158", "P2910",
                                                "P4004", "P5962", "P8972")),
        }
        title = (item.get("sitelinks") or {}).get(site, {}).get("title")
        website = next(iter(statement_values(claims.get("P856", []))), None)
        for result in results_by_id[entity_id]:
            result["wikidata"] = wikidata
            tags = result["extratags"]
            if title:
                tags["wikipedia"] = f"{language}:{title}"
            if website and not tags.get("contact:website") and not tags.get("website"):
                tags["contact:website"] = website


def first_media(claims, properties):
    for property_id in properties:
        values = statement_values(claims.get(property_id, []))
        if values:
            return openstreetmap.get_wikipedia_image(quote(values[0], safe=""))
    return None
