"""Apply current domain/path exclusions to historical cards; preserve their evidence and notes."""

from supplier_finder.backend.database.repository import Repository
from supplier_finder.backend.discovery.filters import SourceFilter
from supplier_finder.config.settings import get_settings


def main():
    settings = get_settings()
    repository = Repository(settings.storage_url(), settings.database)
    changed = repository.apply_source_exclusions(SourceFilter(settings.search).rejection)
    repository.engine.dispose()
    print(f"Historical sources moved to excluded: {changed}")


if __name__ == "__main__":
    main()
