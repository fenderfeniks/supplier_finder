import json
from collections.abc import Callable, Iterator

from supplier_finder.backend.domain.models import Page
from supplier_finder.backend.providers.http import ProviderError


def estimate_tokens(payload: dict) -> int:
    """Conservative UTF-8 byte budget, not an exact model tokenizer.

    Includes messages and response schema; output and safety reserves are added
    by the caller. Byte-level budgeting intentionally overestimates typical text.
    """
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def plan_parts(
    pages: list[Page], *, max_chars: int, overlap: int, fits: Callable[[Page], bool]
) -> Iterator[Page]:
    for page in pages:
        start = 0
        while start < len(page.text):
            low, high, size = 1, min(max_chars, len(page.text) - start), 0
            while low <= high:
                middle = (low + high) // 2
                if fits(Page(url=page.url, text=page.text[start : start + middle])):
                    size, low = middle, middle + 1
                else:
                    high = middle - 1
            if not size:
                raise ProviderError("Извлечение: схема и резервы не помещаются в настроенное окно контекста.")
            yield Page(url=page.url, text=page.text[start : start + size])
            if start + size == len(page.text):
                break
            start += max(1, size - min(overlap, size // 4))
