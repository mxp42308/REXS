"""Resolve building addresses to Census street-range matches for the parking map."""
import json
import math
import os
import re
from functools import lru_cache
from http.client import HTTPException as HTTPClientError
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StrictBool, StrictInt, StringConstraints

router = APIRouter(prefix="/api/parking")
CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"


def _query_address(address: str) -> str:
    query = " ".join(address.split())
    query = re.sub(r",?\s+(?:USA|United States)\.?$", "", query, flags=re.I)
    # Census matches a building. Strip the apartment field from one-line addresses.
    query = re.sub(r",?\s+(?:(?:apt|unit|suite)\b\.?\s*#?\s*|#\s*)[\w-]+\b", "", query, flags=re.I)
    if not re.match(r"^\d+\s+\S", query):
        raise HTTPException(422, "Enter a street number and street name.")
    if not re.search(r"\b(?:IL|Illinois|\d{5}(?:-\d{4})?)\b", query, re.I):
        if "," in query or re.search(r"\bChicago$", query, re.I):
            query += ", IL"
        else:
            query += ", Chicago, IL"
    if len(query) > 100:
        raise HTTPException(422, "Shorten the address to its street, city, state and ZIP.")
    return query


@router.get("/address")
def locate_address(address: str = ""):
    params = urlencode({"address": _query_address(address), "benchmark": "Public_AR_Current", "format": "json"})
    try:
        with urlopen(f"{CENSUS_URL}?{params}", timeout=10) as response:
            matches = json.load(response)["result"]["addressMatches"]
        if not isinstance(matches, list):
            raise ValueError("Invalid matches")
        if not matches:
            raise HTTPException(404, "No street address matched. Check the street, city and ZIP and try again.")
        if len(matches) > 1:
            raise HTTPException(409, "Several addresses matched. Include the street direction, city and ZIP.")
        match = matches[0]
        label = match["matchedAddress"]
        lat, lng = float(match["coordinates"]["y"]), float(match["coordinates"]["x"])
        if not isinstance(label, str) or not label.strip() or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError("Invalid street match")
    except (URLError, OSError, HTTPClientError, KeyError, TypeError, ValueError):
        raise HTTPException(503, "The Census address lookup is unavailable. Try again shortly.") from None
    return {"address": label, "lat": lat, "lng": lng}


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90)]


class CurbLine(BaseModel):
    type: Literal["LineString"]
    coordinates: Annotated[list[tuple[Longitude, Latitude]], Field(min_length=2)]


class CurbRule(BaseModel):
    street: Label
    source: Label
    free: StrictBool
    arrival: StrictInt
    departure: StrictInt


class CurbFeature(BaseModel):
    type: Literal["Feature"]
    id: Label
    geometry: CurbLine
    properties: CurbRule


class CurbExport(BaseModel):
    type: Literal["FeatureCollection"]
    features: list[CurbFeature]


@lru_cache(maxsize=1)
def _read_export(path: Path, modified_ns: int, size: int) -> list[CurbFeature]:
    features = CurbExport.model_validate_json(path.read_bytes()).features
    if len({feature.id for feature in features}) != len(features):
        raise ValueError("Duplicate feature ID")
    if any(f.properties.arrival >= f.properties.departure for f in features):
        raise ValueError("Invalid rule interval")
    return features


def _within_half_mile(line: CurbLine, lng: float, lat: float) -> bool:
    # Project each edge into local miles and find its nearest point to the address.
    miles_per_lng_degree = 69.1 * math.cos(math.radians(lat))
    points = [((x - lng) * miles_per_lng_degree, (y - lat) * 69.1) for x, y in line.coordinates]
    for (x, y), (end_x, end_y) in zip(points, points[1:]):
        dx, dy = end_x - x, end_y - y
        length_squared = dx * dx + dy * dy
        t = min(1, max(0, -(x * dx + y * dy) / length_squared)) if length_squared else 0
        if math.hypot(x + t * dx, y + t * dy) <= 0.5:
            return True
    return False


@router.get("/streets")
def nearby_streets(
    lat: Annotated[float, Query(ge=-90, le=90)],
    lng: Annotated[float, Query(ge=-180, le=180)],
    arrival: int,
    departure: int,
):
    if arrival >= departure:
        raise HTTPException(422, "Departure must be after arrival.")
    filename = os.environ.get("REXS_PARKING_GEOJSON")
    if not filename:
        return {"type": "FeatureCollection", "available": False, "features": []}
    path = Path(filename)
    try:
        stat = path.stat()
        features = _read_export(path, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError):
        raise HTTPException(503, "The configured street parking export could not be loaded.") from None
    matches = [
        feature.model_dump()
        for feature in features
        if feature.properties.free
        and feature.properties.arrival <= arrival < departure <= feature.properties.departure
        and _within_half_mile(feature.geometry, lng, lat)
    ]
    return {"type": "FeatureCollection", "available": True, "features": matches}
