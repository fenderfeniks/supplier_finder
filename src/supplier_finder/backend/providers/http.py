import json
import time

import httpx

from supplier_finder.config.settings import RuntimeConfig


class ProviderError(RuntimeError):
    """Safe user-facing error; never contains response bodies, keys or request URLs."""


class ProviderRateLimitError(ProviderError):
    """A 429 stops the run instead of exhausting more provider requests."""


def post_json(
    endpoint: str,
    headers: dict,
    payload: dict,
    *,
    name: str,
    timeout: float,
    runtime: RuntimeConfig,
    deadline: float,
) -> dict:
    for attempt in range(runtime.provider_attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderError("Исчерпан бюджет времени запуска.")
        try:
            call_deadline = min(deadline, time.monotonic() + timeout)
            with httpx.Client(timeout=min(timeout, remaining), trust_env=False) as client:
                with client.stream("POST", endpoint, headers=headers, json=payload) as response:
                    status_code = response.status_code
                    content = bytearray()
                    if status_code < 400:
                        for chunk in response.iter_bytes():
                            if time.monotonic() >= call_deadline:
                                raise ProviderError(f"{name}: превышено время ожидания ответа.")
                            content.extend(chunk)
                            if len(content) > runtime.provider_max_response_bytes:
                                raise ProviderError(f"{name}: ответ превышает допустимый размер.")
            if status_code == 429:
                raise ProviderRateLimitError(
                    f"{name}: достигнут лимит запросов или квота API (429). Повторите позже."
                )
            if status_code in (500, 502, 503, 504):
                if attempt + 1 < runtime.provider_attempts:
                    time.sleep(min(runtime.retry_delay_seconds, max(0, deadline - time.monotonic())))
                    continue
            if status_code >= 400:
                raise ProviderError(f"{name}: ошибка API ({status_code}). Проверьте ключ и квоты.")
            if time.monotonic() >= call_deadline:
                raise ProviderError(f"{name}: превышено время ожидания ответа.")
            result = json.loads(content)
            if not isinstance(result, dict):
                raise ValueError("Expected object")
            return result
        except (httpx.HTTPError, ValueError):
            if attempt + 1 == runtime.provider_attempts:
                raise ProviderError(f"{name}: сервис не ответил или вернул некорректный ответ.") from None
    raise ProviderError(f"{name}: исчерпаны попытки.")
