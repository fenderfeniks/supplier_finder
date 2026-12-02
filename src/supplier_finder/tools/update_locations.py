"""Build an offline autocomplete index from a pinned, publicly available name list."""

import json
import re
from collections import Counter
from datetime import date

import httpx

from supplier_finder.config.settings import ROOT, get_settings


def build_index(
    cities: list[dict], regions: list[dict], overrides: dict[str, str] | None = None
) -> list[dict]:
    def region_name(value: str) -> str:
        value = value.strip()
        if value.endswith(" Республика") and not value.removesuffix(" Республика").endswith(("ая", "яя")):
            value = "Республика " + value.removesuffix(" Республика")
        for before, after in (
            (" Автономная Область", " автономная область"),
            (" Автономный Округ", " автономный округ"),
            (" Область", " область"),
            (" Край", " край"),
        ):
            value = value.replace(before, after)
        value = re.sub(
            r"\b(Автономная|Автономный|Область|Округ|Край)\b", lambda match: match.group().lower(), value
        )
        return value.removesuffix(" Город")

    overrides = overrides or {}
    region_names = {
        str(row["code"]): overrides.get(str(row["code"]), region_name(row["title"])) for row in regions
    }
    unique_cities = {(str(row["region_code"]), row["title"].strip()): row for row in cities}
    counts = Counter(name for _, name in unique_cities)
    entries = []
    for (code, name), row in unique_cities.items():
        region = region_names[code]
        entries.append(
            {
                "id": "city:" + str(row["kladr_code"]),
                "label": f"{name} — {region}",
                "query": f"{name}, {region}" if counts[name] > 1 else name,
                "kind": "city",
                "region": region,
            }
        )
    entries.sort(key=lambda row: row["label"].casefold())
    entries += [
        {"id": "region:" + code, "label": name + " — регион", "query": name, "kind": "region", "region": name}
        for code, name in sorted(region_names.items(), key=lambda pair: pair[1].casefold())
    ]
    if len({row["id"] for row in entries}) != len(entries):
        raise ValueError("В справочнике обнаружены повторяющиеся идентификаторы")
    return entries


def main():
    cfg = get_settings()
    source = cfg.locations
    base = f"https://raw.githubusercontent.com/{source.source_repo}/{source.source_revision}/"
    with httpx.Client(timeout=cfg.runtime.api_timeout_seconds, trust_env=False) as client:
        responses = [client.get(base + name) for name in ("cities.json", "regions.json")]
        for response in responses:
            response.raise_for_status()
    entries = build_index(responses[0].json(), responses[1].json(), source.region_overrides)
    target = ROOT / source.data_file
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "source": f"https://github.com/{source.source_repo}",
        "revision": source.source_revision,
        "snapshot": source.source_snapshot,
        "downloaded_at": date.today().isoformat(),
        "note": "Нормализованы только названия и идентификаторы. Не официальный адресный реестр.",
        "entries": entries,
    }
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Offline locations: {sum(row['kind'] == 'city' for row in entries)} cities, "
        f"{sum(row['kind'] == 'region' for row in entries)} regions"
    )


if __name__ == "__main__":
    main()
