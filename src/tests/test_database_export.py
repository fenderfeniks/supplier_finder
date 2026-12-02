import csv
import io

from supplier_finder.backend.export.csv_export import export_csv, safe_cell


def test_update_preserves_notes_and_deduplicates(repository, card):
    first = repository.save_card(card)
    repository.save_notes(first, "Позвонить в пятницу")
    card.data.minimum_order = None
    second = repository.save_card(card)
    rows = repository.list_cards()
    assert first == second
    assert len(rows) == 1
    assert rows[0]["notes"] == "Позвонить в пятницу"
    assert rows[0]["card"]["data"]["phones"][0]["source_url"] == "https://example.org/"


def test_region_normalized_and_filters_isolate_scope(repository, card):
    repository.save_card(card)
    card.requested_region = "  ЕКАТЕРИНБУРГ "
    repository.save_card(card)
    assert len(repository.list_cards(region="екатеринбург")) == 1
    assert not repository.list_cards(category="packaging")
    card.requested_region = "Москва"
    repository.save_card(card)
    assert len(repository.list_cards()) == 2


def test_csv_encoding_sources_and_formula_injection(repository, card, settings):
    key = repository.save_card(card)
    repository.save_notes(key, '=HYPERLINK("https://evil.example")')
    content = export_csv(repository.list_cards(), settings.frontend.status_labels, {"fish": "Рыба"})
    assert content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))
    assert rows[1][-1].startswith("'=")
    assert rows[1][1] == "Рыба"
    assert "https://example.org/" in rows[1][-3]


def test_formula_prefix_after_whitespace():
    assert safe_cell("  =1+1").startswith("'")
    assert safe_cell("обычная заметка") == "обычная заметка"
