import re

from supplier_finder.backend.crawling.urls import canonical_url
from supplier_finder.backend.domain.models import Fact, Page, SupplierCard, SupplierExtraction


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def validate_extraction(data: SupplierExtraction, pages: list[Page]) -> tuple[SupplierExtraction, list[str]]:
    texts = {canonical_url(page.url): normalized(page.text) for page in pages}
    warnings = []

    def checked(fact: Fact | None, field: str) -> Fact | None:
        if fact is None:
            return None
        try:
            source = canonical_url(fact.source_url)
        except ValueError:
            source = ""
        if source not in texts or normalized(fact.quote) not in texts[source]:
            warnings.append(f"{field}: удалён факт без подтверждения на загруженной странице")
            return None
        if field == "phones":
            digits = re.sub(r"\D", "", fact.value)
            if len(digits) < 7 or digits not in re.sub(r"\D", "", fact.quote):
                warnings.append("phones: контакт не подтверждён цитатой")
                return None
        if field == "emails":
            if (
                not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", fact.value)
                or fact.value.casefold() not in fact.quote.casefold()
            ):
                warnings.append("emails: контакт не подтверждён цитатой")
                return None
        if field == "contact_form":
            try:
                target = canonical_url(fact.value)
                if target not in fact.quote or target not in texts[source]:
                    return None
                # Only forms/contact pages on the fetched supplier's domains.
                from supplier_finder.backend.crawling.urls import domain_key

                if domain_key(target) != domain_key(source):
                    return None
            except ValueError:
                return None
        if field in {"category_evidence", "region_evidence"}:
            # These are evidence fields, not free-form conclusions: an office address
            # must not turn into a model-written promise of delivery.
            value_limit = next(
                item.max_length for item in Fact.model_fields["value"].metadata if hasattr(item, "max_length")
            )
            fact = fact.model_copy(update={"value": fact.quote[:value_limit]})
        return fact.model_copy(update={"source_url": source})

    clean = data.model_copy(deep=True)
    for field in SupplierExtraction.model_fields:
        value = getattr(clean, field)
        if isinstance(value, Fact):
            setattr(clean, field, checked(value, field))
        elif isinstance(value, list):
            setattr(clean, field, [valid for item in value if (valid := checked(item, field)) is not None])
    if clean.category_evidence is None:
        clean.category_match = "unknown"
    if clean.region_evidence is None:
        clean.region_match = "unknown"
    return clean, warnings


def make_card(
    domain: str,
    website: str,
    category: str,
    region: str,
    data: SupplierExtraction,
    pages: list[Page],
    warnings: list[str],
) -> SupplierCard:
    clean, evidence_warnings = validate_extraction(data, pages)
    reasons = []
    rejected = False
    uncertain = False
    if clean.category_match == "rejected":
        reasons.append("Подтверждено несоответствие категории / типу поставщика")
        rejected = True
    elif clean.category_match == "unknown":
        reasons.append("Не подтверждены категория и оптовые поставки")
        uncertain = True
    if clean.region_match == "rejected":
        reasons.append("Подтверждено несоответствие региону")
        rejected = True
    elif clean.region_match == "unknown":
        reasons.append("Работу с выбранным регионом нужно уточнить")
        uncertain = True
    if clean.registration_name is None:
        reasons.append("Название компании не подтверждено")
        uncertain = True
    if not (clean.phones or clean.emails or clean.contact_form):
        reasons.append("Не найден подтверждённый канал связи")
        uncertain = True
    status = "excluded" if rejected else "needs_review" if uncertain else "suitable"
    if not reasons:
        reasons.append("Подтверждены категория, регион и хотя бы один канал связи")
    return SupplierCard(
        domain=domain,
        website=website,
        category=category,
        requested_region=region,
        status=status,
        reasons=reasons,
        data=clean,
        pages=[p.url for p in pages],
        warnings=warnings + evidence_warnings,
    )
