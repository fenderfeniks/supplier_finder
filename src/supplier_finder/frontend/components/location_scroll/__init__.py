"""Keep native location autocomplete results at the top after typing."""

from pathlib import Path

from streamlit.components.v2 import component


def _scroll_component():
    return component(
        "supplier_finder_location_scroll",
        js=Path(__file__).with_name("scroll.mjs").read_text(encoding="utf-8"),
    )


def install_location_scroll(settings):
    _scroll_component()(
        key="location_scroll_behavior",
        height=0,
        data={
            "labels": ["Город или регион", "Город или регион запроса"],
            "resetWindowMs": settings.frontend.location_scroll_reset_ms,
        },
    )
