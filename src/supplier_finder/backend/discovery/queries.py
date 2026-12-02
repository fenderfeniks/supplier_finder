from supplier_finder.config.settings import SearchConfig, Settings


def apply_search_constraints(query: str, config: SearchConfig) -> str:
    """Operators are a search hint; result validation is always performed separately."""
    tokens = query.split()
    existing = {token.casefold() for token in tokens}
    exclusions = ["-site:" + domain for domain in config.query_excluded_domains]
    exclusions.extend("-" + term for term in config.excluded_terms)
    tokens.extend(term for term in exclusions if term.casefold() not in existing)
    return " ".join(tokens)


def queries_for_round(settings: Settings, category: str, region: str, round_index: int) -> list[str]:
    count = settings.search.queries_per_round
    start = round_index * count
    terms = settings.categories[category].search_terms
    templates = settings.search.query_templates[start : start + count]
    return [
        apply_search_constraints(
            template.format(product=terms[(start + offset) % len(terms)], region=" ".join(region.split())),
            settings.search,
        )
        for offset, template in enumerate(templates)
    ]
