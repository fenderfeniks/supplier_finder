import json
from functools import lru_cache

from pydantic import BaseModel

from supplier_finder.config.settings import ROOT


class Location(BaseModel):
    id: str
    label: str
    query: str
    kind: str
    region: str


@lru_cache(maxsize=4)
def load_locations(data_file: str) -> tuple[Location, ...]:
    data = json.loads((ROOT / data_file).read_text(encoding="utf-8"))
    locations = tuple(Location.model_validate(row) for row in data["entries"])
    if not locations or len({row.id for row in locations}) != len(locations):
        raise ValueError("Некорректный справочник географии")
    return locations


def location_options(locations: tuple[Location, ...], saved_regions=()) -> dict[str, Location]:
    options = {location.id: location for location in locations}
    known_queries = {location.query.casefold() for location in locations}
    for region in saved_regions:
        if region.casefold() not in known_queries:
            key = "saved:" + region
            options[key] = Location(
                id=key, label=region + " — сохранённый запрос", query=region, kind="saved", region=""
            )
    return options
