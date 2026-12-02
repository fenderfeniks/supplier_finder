import pytest
from pydantic import SecretStr

from supplier_finder.backend.database.repository import Repository
from supplier_finder.backend.domain.models import Fact, Page, SupplierExtraction
from supplier_finder.backend.validation.rules import make_card
from supplier_finder.config.settings import get_settings


@pytest.fixture
def settings(tmp_path):
    cfg = get_settings().model_copy(deep=True)
    cfg.tavily_key = SecretStr("test-search-key")
    cfg.firecrawl_key = SecretStr("test-firecrawl-key")
    cfg.search.provider = "duckduckgo"
    cfg.llm_key = SecretStr("test-llm-key")
    cfg.llm.model = "test/model:free"
    cfg.access_password = SecretStr("")
    cfg.database_url = SecretStr(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    cfg.on_render = False
    cfg.runtime.lock_file = str(tmp_path / "collection.lock")
    cfg.search.queries_per_round = 1
    return cfg


@pytest.fixture
def repository(settings):
    repo = Repository(settings.storage_url())
    yield repo
    repo.engine.dispose()


def sample_pages(domain="example.org"):
    return [
        Page(
            url=f"https://{domain}/",
            text=(
                "Компания Рыбный склад. Оптовые поставки рыбы и морепродуктов для бизнеса. "
                "Доставка в Екатеринбург. Телефон +7 (343) 123-45-67. Почта sales@example.org. "
                "Минимальный заказ 10 кг. ООО Рыбный склад."
            ),
        )
    ]


def sample_data(domain="example.org", region_match="confirmed"):
    def fact(value, quote):
        return Fact(value=value, quote=quote, source_url=f"https://{domain}/")

    return SupplierExtraction(
        registration_name=fact("Рыбный склад", "Компания Рыбный склад"),
        category_match="confirmed",
        category_evidence=fact("Оптовый поставщик рыбы", "Оптовые поставки рыбы и морепродуктов для бизнеса"),
        region_match=region_match,
        region_evidence=fact("Доставка в Екатеринбург", "Доставка в Екатеринбург")
        if region_match != "unknown"
        else None,
        phones=[fact("+7 (343) 123-45-67", "Телефон +7 (343) 123-45-67")],
        emails=[fact("sales@example.org", "Почта sales@example.org")],
    )


@pytest.fixture
def card():
    return make_card(
        "example.org", "https://example.org/", "fish", "Екатеринбург", sample_data(), sample_pages(), []
    )
