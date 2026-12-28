# SPDX-License-Identifier: AGPL-3.0-or-later
"""Identify SearXNG when using the public OpenStreetMap Nominatim service."""

from typing import TYPE_CHECKING

from searx import get_setting
from searx.engines import openstreetmap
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
    return bool(get_setting("general.contact_url"))


def request(query: str, params: "OnlineParams") -> None:
    openstreetmap.request(query, params)
    params["headers"]["User-Agent"] = searxng_useragent(get_setting("general.contact_url"))
    params["impersonate"] = NO_IMPERSONATE
