"""Run against an explicitly created, disposable local Compose test database only."""

import os
from uuid import uuid4

from sqlalchemy.engine import make_url

from supplier_finder.backend.database.repository import Repository
from supplier_finder.backend.domain.models import RunResult, SupplierCard, SupplierExtraction


def main():
    # Never operate on the application's actual database.
    url = make_url(os.environ["DATABASE_URL"]).set(database="supplier_finder_test")
    assert url.host == "db", "Only the local Compose database is allowed"
    repository = Repository(url.render_as_string(hide_password=False))
    card = SupplierCard(
        domain=f"{uuid4().hex}.invalid",
        website="https://example.invalid/",
        category="fish",
        requested_region="Тест БД",
        status="needs_review",
        reasons=["Тест"],
        data=SupplierExtraction(),
    )
    key = repository.save_card(card)
    repository.save_notes(key, "Проверка кириллицы и сохранения заметок")
    assert repository.save_card(card) == key
    found = next(row for row in repository.list_cards(region="Тест БД") if row["id"] == key)
    assert found["notes"] == "Проверка кириллицы и сохранения заметок"
    assert found["card"]["domain"] == card.domain
    run = RunResult(run_id=str(uuid4()), cards=[card])
    repository.start_run(run.run_id, "fish", "Тест БД")
    repository.finish_run(run)
    assert repository.recent_runs()[0]["state"] == "completed"
    repository.engine.dispose()
    print("PostgreSQL: create, JSON round-trip, upsert, notes and run history passed")


if __name__ == "__main__":
    main()
