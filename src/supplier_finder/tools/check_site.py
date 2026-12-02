"""Check real extraction by a direct public URL, separately from search availability."""

import argparse
import json
import time
from pathlib import Path

from supplier_finder.backend.crawling.client import SiteCrawler
from supplier_finder.backend.crawling.urls import domain_key
from supplier_finder.backend.database.repository import Repository
from supplier_finder.backend.providers.extraction import LLMExtractor
from supplier_finder.backend.providers.http import ProviderError
from supplier_finder.backend.validation.rules import make_card
from supplier_finder.config.settings import get_settings


def main() -> int:
    settings = get_settings().model_copy(deep=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--category", required=True, choices=list(settings.categories))
    parser.add_argument("--url", required=True)
    parser.add_argument("--region", default=settings.app.default_region)
    parser.add_argument("--pages", type=int, default=settings.crawl.max_pages_per_site)
    parser.add_argument("--budget", type=float, default=settings.runtime.max_run_seconds)
    parser.add_argument("--output")
    parser.add_argument(
        "--save", action="store_true", help="Save with an explicit direct-link diagnostic note"
    )
    args = parser.parse_args()
    if not 1 <= args.pages <= settings.crawl.max_pages_per_site or args.budget <= 0:
        parser.error("Invalid page count or time budget")
    settings.crawl.max_pages_per_site = args.pages
    started = time.monotonic()
    deadline = started + min(args.budget, settings.runtime.max_run_seconds)
    report = {"url": args.url, "category": args.category, "status": "error", "card": None}
    extractor = LLMExtractor(settings)
    try:
        pages, warnings = SiteCrawler(settings).crawl(args.url, deadline)
        report["loaded_pages"] = [page.url for page in pages]
        if not pages:
            report["reason"] = "; ".join(warnings)
        else:
            data = extractor.extract(pages, args.category, args.region, deadline)
            card = make_card(
                domain_key(pages[0].url), pages[0].url, args.category, args.region, data, pages, warnings
            )
            card.extraction_model = extractor.last_model
            card.extraction_models = extractor.last_models
            card.extraction_id = extractor.last_extraction_id
            card.extraction_parts = extractor.last_parts_count
            card.warnings.extend(extractor.last_warnings)
            if extractor.last_incomplete and card.status != "excluded":
                card.status = "needs_review"
                card.reasons.append("Не все сведения удалось объединить; проверьте ограничения сбора")
            card.warnings.append(
                "Карточка получена при отдельной проверке по прямой ссылке; это не результат автоматического поиска."
            )
            report.update(status="ok", card=card.model_dump(mode="json"))
            if args.save:
                repository = Repository(settings.storage_url(), settings.database)
                report["saved_id"] = repository.save_card(card)
                repository.engine.dispose()
    except ProviderError as exc:
        report["reason"] = str(exc)
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    report["calls"] = extractor.last_calls
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {key: value for key, value in report.items() if key != "card"}
    if report["card"]:
        card = report["card"]
        summary.update(
            card_status=card["status"],
            name=(card["data"]["registration_name"] or {}).get("value"),
            phones=len(card["data"]["phones"]),
            emails=len(card["data"]["emails"]),
            model=card["extraction_model"],
            warnings=card["warnings"],
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
