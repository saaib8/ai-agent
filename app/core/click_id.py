"""Zory's click id on a product link: `zory_click_id=<core_product.uuid>`."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CLICK_ID_PARAM = "zory_click_id"


def tracking_url(product_url: str, click_id: str) -> str:
    """`product_url` with `zory_click_id` set to `click_id`, every other
    query parameter kept as it was."""
    parts = urlsplit(product_url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != CLICK_ID_PARAM
    ]
    query.append((CLICK_ID_PARAM, click_id))
    return urlunsplit(parts._replace(query=urlencode(query)))
