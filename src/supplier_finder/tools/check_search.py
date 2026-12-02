"""Run one live discovery query per category, without crawling or invoking an LLM."""

import argparse
import json
import time
from pathlib import Path

from supplier_finder.backend.discovery.queries import queries_for_round
from supplier_finder.backend.providers.http import ProviderError
from supplier_finder.backend.providers.search import create_search_provider
from supplier_finder.config.settings import get_settings


def main():
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", choices=list(settings.categories))
    parser.add_argument("--region", default=settings.app.default_region)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = {"provider": settings.search.provider, "region": args.region, "checks": []}
    for category in [args.category] if args.category else settings.categories:
        query = queries_for_round(settings, category, args.region, 0)[0]
        provider = create_search_provider(settings)
        started = time.monotonic()
        check = {"category": category, "query": query}
        try:
            candidates = provider.search(query, started + settings.runtime.api_timeout_seconds)
            check.update(
                candidates=[item.model_dump(mode="json") for item in candidates],
                rejections=provider.last_rejections,
            )
        except ProviderError as exc:
            check["error"] = str(exc)
        check["elapsed_seconds"] = round(time.monotonic() - started, 1)
        report["checks"].append(check)
        print(category, "candidates:", len(check.get("candidates", [])), check.get("error", ""), flush=True)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
