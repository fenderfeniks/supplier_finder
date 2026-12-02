import streamlit as st
from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from supplier_finder.config.settings import ROOT


def prepare_ui(monkeypatch, settings):
    settings.tavily_key = SecretStr("")
    settings.llm_key = SecretStr("")
    monkeypatch.setattr("supplier_finder.config.settings.get_settings", lambda: settings)
    st.cache_resource.clear()
    return AppTest.from_file(str(ROOT / "src/supplier_finder/frontend/app.py"), default_timeout=15)


def test_ui_opens_without_keys(monkeypatch, settings):
    app = prepare_ui(monkeypatch, settings).run()
    assert not app.exception
    assert len(app.tabs) == 2
    assert any("Сбор пока не настроен" in message.value for message in app.info)
    collect = next(button for button in app.button if button.label == "Собрать поставщиков")
    assert collect.disabled
    city_select = app.selectbox(key="collect_location")
    database_select = app.selectbox(key="database_location")
    assert "Екатеринбург" in next(label for label in city_select.options if label.startswith("Екатеринбург"))
    assert len(city_select.options) > 1000
    assert len(database_select.options) == len(city_select.options) + 1
    assert app.checkbox(key="only_new").value is False


def test_new_mode_is_passed_when_form_is_submitted(monkeypatch, settings):
    from supplier_finder.backend.domain.models import RunResult

    app = prepare_ui(monkeypatch, settings)
    settings.llm_key = SecretStr("test-key")
    calls = []

    def collect(self, *args, **kwargs):
        calls.append(kwargs)
        return RunResult(run_id="ui-test", only_new=kwargs["only_new"], known_domains_count=3)

    monkeypatch.setattr("supplier_finder.backend.services.collection.CollectionService.collect", collect)
    app.run()
    app.checkbox(key="only_new").check()
    next(button for button in app.button if button.label == "Собрать поставщиков").click().run()
    assert not app.exception
    assert calls[0]["only_new"] is True
    assert any("в базе учтено сайтов: 3" in item.value for item in app.caption)


def test_ui_multiple_scopes_and_notes(monkeypatch, settings, repository, card):
    repository.save_card(card)
    card.category = "packaging"
    repository.save_card(card)
    app = prepare_ui(monkeypatch, settings).run()
    assert not app.exception
    app.text_area[0].set_value("Уточнить доставку")
    note_button = next(button for button in app.button if button.label == "Сохранить заметку")
    note_button.click().run()
    assert not app.exception
    assert repository.list_cards()[0]["notes"] == "Уточнить доставку"


def test_public_deployment_requires_access_password(monkeypatch, settings):
    settings.on_render = True
    app = prepare_ui(monkeypatch, settings).run()
    assert not app.exception
    assert any("APP_ACCESS_PASSWORD" in message.value for message in app.error)
