from supplier_finder.backend.domain.models import Fact
from supplier_finder.backend.validation.rules import make_card, validate_extraction
from tests.conftest import sample_data, sample_pages


def test_missing_optional_data_does_not_exclude(card):
    assert card.status == "suitable"
    assert card.data.price is None
    assert card.data.minimum_order is None


def test_unknown_region_requires_review():
    card = make_card(
        "example.org",
        "https://example.org/",
        "fish",
        "Екатеринбург",
        sample_data(region_match="unknown"),
        sample_pages(),
        [],
    )
    assert card.status == "needs_review"


def test_unsupported_quote_removes_fact_and_region_confirmation():
    data = sample_data()
    data.region_evidence.quote = "Доставляем абсолютно везде бесплатно"
    clean, warnings = validate_extraction(data, sample_pages())
    assert clean.region_evidence is None
    assert clean.region_match == "unknown"
    assert warnings


def test_unfetched_source_not_accepted():
    data = sample_data()
    data.registration_name.source_url = "https://other.example/"
    clean, _ = validate_extraction(data, sample_pages())
    assert clean.registration_name is None


def test_phone_and_email_must_appear_in_quote():
    data = sample_data()
    data.phones[0].value = "+7 999 000 00 00"
    data.emails[0].value = "invented@example.org"
    clean, _ = validate_extraction(data, sample_pages())
    assert not clean.phones and not clean.emails


def test_explicit_rejected_category_excludes():
    data = sample_data()
    data.category_match = "rejected"
    card = make_card("example.org", "https://example.org/", "fish", "Екатеринбург", data, sample_pages(), [])
    assert card.status == "excluded"


def test_missing_contact_is_review_not_rejection():
    data = sample_data()
    data.phones = []
    data.emails = []
    card = make_card("example.org", "https://example.org/", "fish", "Екатеринбург", data, sample_pages(), [])
    assert card.status == "needs_review"


def test_unconfirmed_rejection_is_downgraded():
    data = sample_data()
    data.category_match = "rejected"
    data.category_evidence = None
    clean, _ = validate_extraction(data, sample_pages())
    assert clean.category_match == "unknown"


def test_fact_quote_whitespace_normalized():
    data = sample_data()
    data.minimum_order = Fact(
        value="10 кг", source_url="https://example.org/", quote="Минимальный   заказ 10 кг"
    )
    clean, _ = validate_extraction(data, sample_pages())
    assert clean.minimum_order is not None


def test_region_evidence_cannot_add_delivery_claim():
    data = sample_data()
    data.region_evidence.value = "Доставляем бесплатно по всей России"
    clean, _ = validate_extraction(data, sample_pages())
    assert clean.region_evidence.value == "Доставка в Екатеринбург"
    assert "бесплатно" not in clean.region_evidence.value
