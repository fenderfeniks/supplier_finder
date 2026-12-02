import streamlit as st

from supplier_finder.backend.domain.models import SupplierCard
from supplier_finder.backend.export.csv_export import FACT_LABELS


def show_card(row: dict, settings, repository, *, key_prefix: str):
    card = SupplierCard.model_validate(row["card"])
    data = card.data
    title = data.registration_name.value if data.registration_name else card.domain
    with st.expander(f"{title} · {settings.frontend.status_labels[card.status]}"):
        st.text("; ".join(card.reasons))
        st.link_button("Открыть сайт", card.website, key=f"{key_prefix}_website_{row['id']}")
        st.caption(f"Регион запроса: {card.requested_region} · Проверено: {card.checked_at[:19]} UTC")
        facts = [
            ("Компания", data.registration_name),
            *(("Телефон", fact) for fact in data.phones),
            *(("Почта", fact) for fact in data.emails),
            ("Контактная страница", data.contact_form),
            *((label, getattr(data, field)) for field, label in FACT_LABELS.items()),
        ]
        for index, (label, fact) in enumerate(facts):
            if fact is None:
                if label not in {"Компания", "Контактная страница"}:
                    st.caption(f"{label}: не указано / не найдено")
                continue
            st.markdown(f"**{label}**")
            st.text(fact.value)
            st.caption("Подтверждающий фрагмент:")
            st.text(fact.quote)
            st.link_button("Источник", fact.source_url, key=f"{key_prefix}_source_{row['id']}_{index}")
        if not data.phones:
            st.caption("Телефон: не найден")
        if not data.emails:
            st.caption("Почта: не найдена")
        if card.warnings:
            st.caption("Ограничения сбора")
            for warning in card.warnings:
                st.text(warning)
        st.caption(
            "Ссылки и цитаты подтверждают происхождение данных. Подлинность документов не проверялась."
        )
        with st.form(f"{key_prefix}_notes_{row['id']}"):
            notes = st.text_area(
                "Заметки менеджера", value=row["notes"], max_chars=settings.app.max_notes_length
            )
            if st.form_submit_button("Сохранить заметку"):
                try:
                    repository.save_notes(row["id"], notes)
                    st.success("Заметка сохранена")
                except Exception:
                    st.error("Не удалось сохранить заметку. Проверьте подключение к базе.")
