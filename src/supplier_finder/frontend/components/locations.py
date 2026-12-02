import streamlit as st

from supplier_finder.backend.domain.locations import load_locations, location_options


def location_picker(settings, *, label: str, key: str, include_all=False, saved_regions=(), container=st):
    options = location_options(load_locations(settings.locations.data_file), saved_regions)
    keys = list(options)
    if include_all:
        keys.insert(0, "")
        default = 0
    else:
        default = next(
            (i for i, value in enumerate(keys) if options[value].query == settings.app.default_region), 0
        )
    selected = container.selectbox(
        label,
        keys,
        index=default,
        key=key,
        format_func=lambda value: options[value].label if value else "Все города и регионы",
        help="Начните вводить название города или региона. У одноимённых городов указан регион.",
    )
    return options[selected].query if selected else None
