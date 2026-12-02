import time

import pytest

from supplier_finder.backend.domain.models import Fact, Page, SupplierExtraction
from supplier_finder.backend.extraction.context import estimate_tokens, plan_parts
from supplier_finder.backend.extraction.merge import merge_parts
from supplier_finder.backend.providers.extraction import LLMExtractor
from supplier_finder.backend.providers.http import ProviderError
from tests.conftest import sample_data, sample_pages


def response(data=None, reason="stop"):
    return {
        "model": "test/actual:free",
        "choices": [
            {
                "finish_reason": reason,
                "message": {"content": (data or SupplierExtraction()).model_dump_json()},
            }
        ],
    }


def test_parts_share_id_and_merge_only_evidence_from_each_part(monkeypatch, settings):
    pages = sample_pages() + sample_pages("contacts.example.org")
    first, second = sample_data(), sample_data("contacts.example.org")
    first.phones, first.emails = [], []
    second.registration_name = None
    second.category_match = second.region_match = "unknown"
    second.category_evidence = second.region_evidence = None
    calls = []

    def post(endpoint, headers, payload, **kwargs):
        calls.append(payload)
        return response(first if len(calls) == 1 else second)

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", post)
    extractor = LLMExtractor(settings)
    result = extractor.extract(pages, "fish", "Екатеринбург", time.monotonic() + 10)
    assert len(calls) == extractor.last_parts_count == 2
    assert all(extractor.last_extraction_id in item["messages"][1]["content"] for item in calls)
    assert all(item["reasoning"] == {"enabled": False} for item in calls)
    assert result.registration_name.value == "Рыбный склад"
    assert result.phones[0].source_url == "https://contacts.example.org/"
    assert result.region_match == "confirmed"
    assert not extractor.last_incomplete
    assert extractor.last_models == ["test/actual:free"]


def test_actual_payload_budget_includes_schema_and_output_reserve(monkeypatch, settings):
    settings.llm.chunk_chars = 6000
    extractor = LLMExtractor(settings)
    overhead = estimate_tokens(
        extractor._payload([Page(url="https://example.org", text="")], "fish", "Екатеринбург", 9999)
    )
    settings.llm.context_window_tokens = (
        overhead + settings.llm.max_tokens + settings.llm.safety_tokens + 1000
    )
    calls = []

    def post(endpoint, headers, payload, **kwargs):
        calls.append(payload)
        assert (
            estimate_tokens(payload) + settings.llm.max_tokens + settings.llm.safety_tokens
            <= settings.llm.context_window_tokens
        )
        return response()

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", post)
    extractor.extract(
        [Page(url="https://example.org", text="Рыба " * 400)], "fish", "Екатеринбург", time.monotonic() + 10
    )
    assert len(calls) > 1


def test_planner_covers_text_with_overlap_and_retains_source_url():
    text = "".join(chr(0x410 + i % 32) for i in range(1000))
    parts = list(
        plan_parts(
            [Page(url="https://example.org", text=text)],
            max_chars=250,
            overlap=20,
            fits=lambda p: len(p.text.encode("utf-8")) <= 400,
        )
    )
    assert all(p.url == "https://example.org" for p in parts)
    assert all(len(p.text) <= 200 for p in parts)
    assert parts[0].text == text[:200]
    assert parts[1].text == text[180:380]
    assert parts[-1].text.endswith(text[-20:])
    with pytest.raises(ProviderError, match="окно контекста"):
        list(
            plan_parts(
                [Page(url="https://example.org", text="abc")], max_chars=250, overlap=20, fits=lambda p: False
            )
        )


def test_truncated_output_retries_smaller_parts_with_same_id(monkeypatch, settings):
    calls = []

    def post(endpoint, headers, payload, **kwargs):
        calls.append(payload)
        return response(reason="length") if len(calls) == 1 else response(sample_data())

    monkeypatch.setattr("supplier_finder.backend.providers.extraction.post_json", post)
    page = sample_pages()[0]
    page.text += " дополнительный текст" * 100
    extractor = LLMExtractor(settings)
    data = extractor.extract([page], "fish", "Екатеринбург", time.monotonic() + 10)
    assert len(calls) == 3
    assert extractor.last_parts_count == 2
    assert data.phones
    assert all(extractor.last_extraction_id in p["messages"][1]["content"] for p in calls)
    assert extractor.last_calls[0]["finish_reason"] == "length"


def test_successful_part_survives_failure_and_call_limit(monkeypatch, settings):
    settings.llm.max_calls = 1
    monkeypatch.setattr(
        "supplier_finder.backend.providers.extraction.post_json", lambda *a, **k: response(sample_data())
    )
    extractor = LLMExtractor(settings)
    data = extractor.extract(sample_pages() * 2, "fish", "Екатеринбург", time.monotonic() + 10)
    assert data.registration_name
    assert extractor.last_parts_count == 1
    assert extractor.last_incomplete
    assert "Не все части" in extractor.last_warnings[-1]


def test_merge_deduplicates_contacts_and_marks_conflicting_values():
    first, second = sample_data(), sample_data()
    second.registration_name = Fact(
        value="Другая компания", quote="Другая компания", source_url="https://example.org"
    )
    second.region_match = "rejected"
    merged, warnings = merge_parts([first, second])
    assert merged.registration_name is None
    assert merged.region_match == "unknown" and merged.region_evidence is None
    assert len(merged.phones) == len(merged.emails) == 1
    assert len(warnings) == 2


def test_all_parts_fail_without_leaking_response(monkeypatch, settings):
    monkeypatch.setattr(
        "supplier_finder.backend.providers.extraction.post_json",
        lambda *a, **k: {"choices": [{"message": {"content": "secret payload"}}]},
    )
    with pytest.raises(ProviderError) as caught:
        LLMExtractor(settings).extract(sample_pages(), "fish", "Екатеринбург", time.monotonic() + 10)
    assert "secret" not in str(caught.value)
