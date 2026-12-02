import time

import httpx
import pytest

from supplier_finder.backend.providers.http import ProviderError, post_json


def test_keepalive_chunks_cannot_extend_response_forever(monkeypatch, settings):
    class SlowResponse(httpx.SyncByteStream):
        def __iter__(self):
            yield b" "
            time.sleep(0.03)
            yield b"{}"

    original = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=SlowResponse()))
    monkeypatch.setattr(
        "supplier_finder.backend.providers.http.httpx.Client",
        lambda **kwargs: original(transport=transport, **kwargs),
    )
    with pytest.raises(ProviderError, match="время ожидания"):
        post_json(
            "https://example.org/",
            {},
            {},
            name="Модель",
            timeout=0.01,
            runtime=settings.runtime,
            deadline=time.monotonic() + 5,
        )


def test_response_size_is_limited(monkeypatch, settings):
    original = httpx.Client
    settings.runtime.provider_max_response_bytes = 10
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 100))
    monkeypatch.setattr(
        "supplier_finder.backend.providers.http.httpx.Client",
        lambda **kwargs: original(transport=transport, **kwargs),
    )
    with pytest.raises(ProviderError, match="размер"):
        post_json(
            "https://example.org/",
            {},
            {},
            name="Модель",
            timeout=1,
            runtime=settings.runtime,
            deadline=time.monotonic() + 5,
        )
