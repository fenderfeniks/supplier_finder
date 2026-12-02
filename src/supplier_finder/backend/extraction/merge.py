import re

from supplier_finder.backend.domain.models import SupplierExtraction
from supplier_finder.backend.validation.rules import normalized


def merge_parts(parts: list[SupplierExtraction]) -> tuple[SupplierExtraction, list[str]]:
    """Merge validated facts only; conflicting scalar values stay unknown."""
    result = SupplierExtraction()
    warnings = []
    matches = {"category_match", "region_match", "category_evidence", "region_evidence"}
    for field in SupplierExtraction.model_fields:
        if field in matches:
            continue
        values = [getattr(part, field) for part in parts if getattr(part, field)]
        if field in {"phones", "emails"}:
            unique = {}
            for items in values:
                for fact in items:
                    key = re.sub(r"\D", "", fact.value) if field == "phones" else fact.value.casefold()
                    unique.setdefault(key, fact)
            limit = next(
                x.max_length
                for x in SupplierExtraction.model_fields[field].metadata
                if hasattr(x, "max_length")
            )
            setattr(result, field, list(unique.values())[:limit])
        else:
            unique = {normalized(fact.value): fact for fact in reversed(values)}
            if len(unique) == 1:
                setattr(result, field, next(iter(unique.values())))
            elif len(unique) > 1:
                warnings.append(f"{field}: части содержат разные значения; требуется уточнение")
    for prefix in ("category", "region"):
        known = [part for part in parts if getattr(part, prefix + "_match") != "unknown"]
        states = {getattr(part, prefix + "_match") for part in known}
        if len(states) == 1:
            setattr(result, prefix + "_match", next(iter(states)))
            setattr(result, prefix + "_evidence", getattr(known[0], prefix + "_evidence"))
        elif len(states) > 1:
            warnings.append(f"{prefix}: части содержат противоречивые подтверждения; требуется уточнение")
    return result, warnings
