import csv
import io

from supplier_finder.backend.domain.models import SupplierCard

FACT_LABELS = {
    "address": "Адрес",
    "service_regions": "Регион работы",
    "delivery": "Доставка",
    "minimum_order": "Минимальный заказ",
    "price": "Товар, цена и единица",
    "certificates": "Документы (заявлены на сайте)",
    "category_evidence": "Подтверждение категории",
    "region_evidence": "Подтверждение региона",
}


def safe_cell(value: object) -> str:
    text = str(value or "")
    # Prevent spreadsheet formula execution, including leading control/space characters.
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def export_csv(rows: list[dict], labels: dict[str, str], categories: dict[str, str]) -> bytes:
    output = io.StringIO(newline="")
    headers = [
        "Компания",
        "Категория",
        "Регион запроса",
        "Статус",
        "Причины",
        "Сайт",
        "Телефоны",
        "Почта",
        "Контактная страница",
        *FACT_LABELS.values(),
        "Источники",
        "Проверено UTC",
        "Заметки",
    ]
    writer = csv.writer(output, delimiter=";")
    writer.writerow(headers)
    for row in rows:
        card = SupplierCard.model_validate(row["card"])
        data = card.data
        values = [
            data.registration_name.value if data.registration_name else card.domain,
            categories.get(card.category, card.category),
            card.requested_region,
            labels[card.status],
            "; ".join(card.reasons),
            card.website,
            ", ".join(f.value for f in data.phones),
            ", ".join(f.value for f in data.emails),
            data.contact_form.value if data.contact_form else "",
        ]
        values.extend(getattr(data, name).value if getattr(data, name) else "" for name in FACT_LABELS)
        sources = list(
            dict.fromkeys(
                f.source_url
                for f in [
                    data.registration_name,
                    *data.phones,
                    *data.emails,
                    data.contact_form,
                    *(getattr(data, name) for name in FACT_LABELS),
                ]
                if f
            )
        )
        values.extend([" | ".join(sources), card.checked_at, row.get("notes", "")])
        writer.writerow([safe_cell(v) for v in values])
    return output.getvalue().encode("utf-8-sig")
