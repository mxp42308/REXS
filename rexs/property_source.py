"""Adapter for explicitly configured, authoritative JSON inventory feeds."""
import json
import os
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .property_http import can_replace_inventory


class SourceUnit(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    unit_number: str = Field(min_length=1)
    bedrooms: int = Field(ge=0)
    rent_min: float = Field(gt=0)
    availability: str | None = None


class SourceInventory(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')

    property_id: str
    complete: bool
    units: list[SourceUnit]


def configured_urls(property_id, setting='REXS_INVENTORY_SOURCES'):
    sources = json.loads(os.getenv(setting) or '{}')
    urls = sources.get(property_id, [])
    if not isinstance(urls, list) or any(not isinstance(url, str) for url in urls):
        raise ValueError('Inventory sources must be lists of approved URLs')
    return urls


async def read_source(client, property_id, urls, remaining, *, on_fetch=None):
    """Follow only explicitly approved URLs and validate the returned property ID."""
    current = urls[0]
    seen = set()
    for _ in range(5):
        if current in seen or current not in urls:
            return None, 'failed', 'Unapproved or repeated inventory redirect', None
        seen.add(current)
        fetched = await client.get(current, timeout=remaining())
        if on_fetch:
            on_fetch(fetched)
        if fetched.state == 'redirect':
            target = fetched.redirect_url
            if urlsplit(current).scheme == 'https' and urlsplit(target).scheme != 'https':
                return None, 'failed', 'Inventory redirect downgrades HTTPS', None
            current = target
            continue
        if fetched.state != 'ok':
            return None, fetched.state, fetched.reason, fetched.retry_at
        try:
            payload = SourceInventory.model_validate_json(fetched.text)
        except ValidationError:
            return None, 'failed', 'Invalid inventory feed response', None
        numbers = [unit.unit_number.strip().casefold() for unit in payload.units]
        if not can_replace_inventory(
            [fetched],
            identity_verified=payload.property_id == property_id,
            extraction_valid=all(numbers) and len(numbers) == len(set(numbers)),
            all_pages_visited=payload.complete,
        ):
            return None, 'failed', 'Inventory feed identity or completeness could not be verified', None
        units = [
            dict(unit.model_dump(), source_url=current, extract_source='network',
                 rent_confidence=1.0, confirmed=True)
            for unit in payload.units
        ]
        return units, 'verified', None, None
    return None, 'failed', 'Inventory redirect limit exceeded', None
