import json
import time
from collections import deque
from uuid import uuid4

from pydantic import ValidationError

from supplier_finder.backend.domain.models import Page, SupplierExtraction
from supplier_finder.backend.extraction.context import estimate_tokens, plan_parts
from supplier_finder.backend.extraction.merge import merge_parts
from supplier_finder.backend.providers.http import ProviderError, ProviderRateLimitError, post_json
from supplier_finder.backend.validation.rules import validate_extraction
from supplier_finder.config.settings import ROOT, Settings


class OutputTruncatedError(ProviderError):
    pass


class LLMExtractor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.last_model = ""
        self.last_models: list[str] = []
        self.last_extraction_id = ""
        self.last_parts_count = 0
        self.last_warnings: list[str] = []
        self.last_incomplete = False
        self.last_rate_limited = False
        self.last_calls: list[dict] = []
        self.template = (ROOT / settings.llm.prompt_file).read_text(encoding="utf-8")

    @staticmethod
    def strict_schema() -> dict:
        schema = SupplierExtraction.model_json_schema()

        def enforce(value):
            if isinstance(value, dict):
                value.pop("default", None)
                if value.get("type") == "object":
                    value["additionalProperties"] = False
                    value["required"] = list(value.get("properties", {}))
                for child in list(value.values()):
                    enforce(child)
            elif isinstance(value, list):
                for child in value:
                    enforce(child)

        enforce(schema)
        return schema

    def extract(self, pages: list[Page], category: str, region: str, deadline: float) -> SupplierExtraction:
        cfg = self.settings
        if cfg.model_issue():
            raise ProviderError(cfg.model_issue())
        self.last_model = ""
        self.last_models = []
        self.last_extraction_id = str(uuid4())
        self.last_parts_count = 0
        self.last_warnings = []
        self.last_incomplete = False
        self.last_rate_limited = False
        self.last_calls = []

        def fits(page):
            payload = self._payload([page], category, region, 9999)
            return (
                estimate_tokens(payload) + cfg.llm.max_tokens + cfg.llm.safety_tokens
                <= cfg.llm.context_window_tokens
            )

        queue = deque(
            (part, 0)
            for part in plan_parts(
                pages, max_chars=cfg.llm.chunk_chars, overlap=cfg.llm.chunk_overlap_chars, fits=fits
            )
        )
        parts = []
        while queue:
            if len(self.last_calls) >= cfg.llm.max_calls or time.monotonic() >= deadline:
                self.last_warnings.append("Не все части обработаны: исчерпан лимит запросов или времени.")
                self.last_incomplete = True
                break
            page, depth = queue.popleft()
            try:
                data = self._request([page], category, region, deadline)
                clean, warnings = validate_extraction(data, [page])
                self.last_warnings.extend(warnings)
                parts.append(clean)
            except ProviderRateLimitError as exc:
                self.last_rate_limited = True
                self.last_incomplete = True
                self.last_warnings.append(str(exc))
                if not parts:
                    raise
                break
            except OutputTruncatedError as exc:
                if depth < cfg.llm.split_retry_depth and len(page.text) >= 2 * cfg.llm.min_chunk_chars:
                    middle = len(page.text) // 2
                    overlap = min(cfg.llm.chunk_overlap_chars, middle // 4)
                    queue.appendleft((Page(url=page.url, text=page.text[middle - overlap :]), depth + 1))
                    queue.appendleft((Page(url=page.url, text=page.text[: middle + overlap]), depth + 1))
                else:
                    self.last_warnings.append(str(exc))
                    self.last_incomplete = True
            except ProviderError as exc:
                self.last_warnings.append(str(exc))
                self.last_incomplete = True
        self.last_parts_count = len(parts)
        if not parts:
            raise ProviderError(
                self.last_warnings[0] if self.last_warnings else "Извлечение: нет текста для обработки."
            )
        merged, conflicts = merge_parts(parts)
        self.last_warnings.extend(conflicts)
        self.last_incomplete = self.last_incomplete or bool(conflicts)
        return merged

    def _payload(self, pages: list[Page], category: str, region: str, part_number: int) -> dict:
        cfg = self.settings
        prompt = self.template.format(
            category_description=cfg.categories[category].description,
            region=region,
            schema=json.dumps(SupplierExtraction.model_json_schema(), ensure_ascii=False),
            pages=json.dumps([page.model_dump() for page in pages], ensure_ascii=False),
        )
        prompt += (
            f"\nID обработки: {self.last_extraction_id}. Часть: {part_number}. Извлекай только из этой части."
        )
        payload = {
            "model": cfg.llm.model,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
            "messages": [
                {"role": "system", "content": "Извлекай только подтверждённые факты в JSON."},
                {"role": "user", "content": prompt},
            ],
        }
        if cfg.llm.response_format == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "supplier_extraction",
                    "strict": True,
                    "schema": self.strict_schema(),
                },
            }
        elif cfg.llm.response_format != "prompt":
            payload["response_format"] = {"type": cfg.llm.response_format}
        if cfg.llm.provider == "openrouter":
            if cfg.llm.fallback_models:
                payload.pop("model")
                payload["models"] = list(dict.fromkeys([cfg.llm.model, *cfg.llm.fallback_models]))
            payload["reasoning"] = {"enabled": cfg.llm.reasoning_enabled}
            payload["provider"] = {"require_parameters": cfg.llm.require_parameters}
            if cfg.llm.free_only:
                payload["provider"]["max_price"] = {"prompt": 0, "completion": 0, "request": 0}
        return payload

    def _request(self, pages: list[Page], category: str, region: str, deadline: float) -> SupplierExtraction:
        cfg = self.settings
        payload = self._payload(pages, category, region, len(self.last_calls) + 1)
        call = {
            "part": len(self.last_calls) + 1,
            "estimated_input_tokens": estimate_tokens(payload),
            "status": "error",
        }
        self.last_calls.append(call)
        response = post_json(
            cfg.llm.base_url.rstrip("/") + "/chat/completions",
            {"Authorization": f"Bearer {cfg.llm_key.get_secret_value()}"},
            payload,
            name="Извлечение",
            timeout=cfg.llm.timeout_seconds,
            runtime=cfg.runtime,
            deadline=deadline,
        )
        try:
            self.last_model = str(response.get("model") or cfg.llm.model)
            if self.last_model not in self.last_models:
                self.last_models.append(self.last_model)
            usage = response.get("usage") or {}
            call.update(
                model=self.last_model,
                finish_reason=response["choices"][0].get("finish_reason"),
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
            )
            if response["choices"][0].get("finish_reason") == "length":
                raise OutputTruncatedError("Извлечение: ответ части обрезан лимитом вывода.")
            content = response["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("No text")
            content = content.strip()
            if content.startswith("```json") and content.endswith("```"):
                content = content[7:-3].strip()
            elif content.startswith("```") and content.endswith("```"):
                content = content[3:-3].strip()
            result = SupplierExtraction.model_validate_json(content)
            call["status"] = "ok"
            return result
        except (KeyError, IndexError, TypeError, ValidationError):
            raise ProviderError("Извлечение: модель не вернула данные по ожидаемой схеме.") from None
