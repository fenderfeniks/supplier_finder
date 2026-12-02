"""Streamlit presentation layer; business logic lives entirely in backend/."""

import hmac

import pandas as pd
import streamlit as st

from supplier_finder.backend.database.repository import Repository
from supplier_finder.backend.export.csv_export import export_csv
from supplier_finder.backend.services.collection import CollectionService
from supplier_finder.config.settings import get_settings
from supplier_finder.frontend.components.cards import show_card
from supplier_finder.frontend.components.location_scroll import install_location_scroll
from supplier_finder.frontend.components.locations import location_picker


@st.cache_resource
def get_repository() -> Repository:
    settings = get_settings()
    return Repository(settings.storage_url(), settings.database)


def check_access(settings) -> None:
    password = settings.access_password.get_secret_value()
    if settings.on_render and settings.app.require_password_on_render and not password:
        st.error("Для опубликованного сервиса задайте APP_ACCESS_PASSWORD в настройках окружения Render.")
        st.stop()
    if password and not st.session_state.get("authenticated", False):
        st.subheader("Доступ к прототипу")
        with st.form("login"):
            supplied = st.text_input("Пароль", type="password")
            submitted = st.form_submit_button("Войти")
        if submitted:
            if hmac.compare_digest(supplied.encode(), password.encode()):
                st.session_state.authenticated = True
                st.rerun()
            else:
                st.error("Неверный пароль")
        st.stop()


def collection_tab(settings, repository):
    st.subheader("Найти и собрать")
    st.write("Собираем сведения с открытых сайтов. У каждой карточки — статус проверки и источники.")
    missing = settings.missing_credentials()
    if missing:
        st.info("Сбор пока не настроен: добавьте " + ", ".join(missing) + " в .env или окружение сервера.")
    model_issue = settings.model_issue()
    if model_issue:
        st.info(model_issue)
    with st.form("collection"):
        category = st.selectbox(
            "Категория", list(settings.categories), format_func=lambda key: settings.categories[key].label
        )
        region = location_picker(settings, label="Город или регион", key="collect_location")
        only_new = st.checkbox(
            "Искать только новых поставщиков",
            key="only_new",
            help="Пропускать сайты с сохранённой карточкой для этой категории и региона. "
            "Снимите отметку, чтобы обновлять сведения. Сайты без сохранённой карточки могут проверяться снова.",
        )
        target = st.number_input(
            "Целевое число подтверждённых поставщиков",
            min_value=1,
            max_value=settings.app.max_target,
            value=settings.app.default_target,
        )
        submitted = st.form_submit_button(
            "Собрать поставщиков", disabled=bool(missing or model_issue), type="primary"
        )
    st.caption(
        f"До {settings.search.max_rounds} раундов, {settings.search.max_sites} сайтов, "
        f"{settings.crawl.max_pages_per_site} страниц на сайт. "
        "Результатов может быть меньше запрошенного. PDF и сайты, требующие JavaScript, пока пропускаются."
    )
    if submitted:
        try:
            with st.status("Собираем сведения…", expanded=True) as status:
                result = CollectionService(settings, repository).collect(
                    category,
                    region,
                    int(target),
                    progress=lambda message: st.write(message),
                    only_new=only_new,
                )
                st.session_state.last_result = result.model_dump(mode="json")
                status.update(
                    label="Сбор завершён" if result.cards else "Сбор завершён без карточек",
                    state="complete" if result.cards or not result.errors else "error",
                    expanded=False,
                )
        except ValueError as exc:
            st.warning(str(exc))
        except Exception:
            st.error(
                "Сбор прерван. Завершённые карточки доступны во вкладке базы; проверьте настройки сервисов."
            )
    result = st.session_state.get("last_result")
    if result:
        st.info(result["stopped_reason"])
        if result.get("only_new"):
            st.caption(
                f"Режим новых поставщиков · в базе учтено сайтов: {result.get('known_domains_count', 0)}"
            )
        cards = result["cards"]
        columns = st.columns(3)
        for column, state in zip(columns, ("suitable", "needs_review", "excluded")):
            column.metric(settings.frontend.status_labels[state], sum(c["status"] == state for c in cards))
        st.caption(
            f"Сайтов найдено: {result['sites_seen']} · раундов: {result['rounds']} · "
            f"время: {result['elapsed_seconds']} с"
        )
        if cards:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Компания": c["data"]["registration_name"]["value"]
                            if c["data"]["registration_name"]
                            else c["domain"],
                            "Статус": settings.frontend.status_labels[c["status"]],
                            "Сайт": c["website"],
                            "Причина": "; ".join(c["reasons"]),
                        }
                        for c in cards
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
            st.caption("Карточки, источники и экспорт доступны во вкладке «База поставщиков».")
        if result["errors"]:
            with st.expander("Пропущенные сайты и ошибки сервисов"):
                for error in result["errors"]:
                    st.text(error)
        with st.expander("Поисковые запросы и отсев"):
            for query in result.get("search_queries", []):
                st.text(query)
            for rejected in result.get("rejected_results", []):
                st.text(f"{rejected['url']}: {rejected['reason']}")


def database_tab(settings, repository):
    st.subheader("Собранные поставщики")
    try:
        saved_regions = repository.list_regions(settings.locations.saved_region_limit)
    except Exception:
        st.error("База временно недоступна. Повторите запрос позже.")
        return
    with st.form("database_filters"):
        columns = st.columns(3)
        category = columns[0].selectbox(
            "Категория",
            ["", *settings.categories],
            format_func=lambda key: settings.categories[key].label if key else "Все категории",
        )
        region = location_picker(
            settings,
            label="Город или регион запроса",
            key="database_location",
            include_all=True,
            saved_regions=saved_regions,
            container=columns[1],
        )
        status = columns[2].selectbox(
            "Статус",
            ["", *settings.frontend.status_labels],
            format_func=lambda key: settings.frontend.status_labels.get(key, "Все статусы"),
        )
        st.form_submit_button("Показать / обновить")
    try:
        rows = repository.list_cards(
            category or None, region or None, status or None, settings.frontend.max_visible_suppliers
        )
    except Exception:
        st.error("База временно недоступна. Повторите запрос позже.")
        return
    if not rows:
        st.info("По выбранным условиям карточек пока нет. Запустите сбор или измените фильтры.")
    else:
        st.caption(
            f"Показано {len(rows)}, максимум {settings.frontend.max_visible_suppliers}. "
            "Порядок — по дате обновления, без рейтинга компаний."
        )
        st.download_button(
            "Скачать выборку CSV",
            data=export_csv(
                rows,
                settings.frontend.status_labels,
                {key: value.label for key, value in settings.categories.items()},
            ),
            file_name=settings.frontend.csv_filename,
            mime="text/csv",
        )
        for row in rows:
            show_card(row, settings, repository, key_prefix="database")
    with st.expander("Последние запуски"):
        for run in repository.recent_runs():
            category_label = (
                settings.categories[run["category"]].label
                if run["category"] in settings.categories
                else run["category"]
            )
            st.text(
                f"{run['started_at'][:19]} UTC · {run['region']} · "
                f"{category_label} · {settings.frontend.run_status_labels.get(run['state'], run['state'])}"
            )
            if run["result"].get("stopped_reason"):
                st.text(run["result"]["stopped_reason"])


def main():
    try:
        settings = get_settings()
    except RuntimeError:
        st.error("Не удалось прочитать конфигурацию. Проверьте configs/app.yaml и .env.")
        st.stop()
    st.set_page_config(page_title=settings.app.title, page_icon="📦", layout="wide")
    check_access(settings)
    install_location_scroll(settings)
    st.title("Поставщики")
    st.caption("Поиск и сбор сведений для закупок · прототип")
    try:
        repository = get_repository()
    except Exception:
        st.error("Не удалось открыть базу. Проверьте DATABASE_URL. На Render требуется внешняя PostgreSQL.")
        st.stop()
    collect, database = st.tabs(["Собрать поставщиков", "База поставщиков"])
    with collect:
        collection_tab(settings, repository)
    with database:
        database_tab(settings, repository)


if __name__ == "__main__":
    main()
