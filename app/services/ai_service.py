import asyncio
import logging
import threading
import time
from typing import Any, AsyncIterator, Dict, List, Optional

try:
    from zai import ZhipuAiClient
except ImportError:
    ZhipuAiClient = None

from app.core.config import settings

logger = logging.getLogger(__name__)


class AIError(Exception):
    pass


class AIService:
    def __init__(self):
        self.api_key = settings.ZHIPU_API_KEY
        self.client = None

        if ZhipuAiClient:
            if self.api_key and self.api_key != "your-api-key-here":
                try:
                    self.client = ZhipuAiClient(api_key=self.api_key)
                except Exception as exc:
                    logger.error("Failed to initialize ZhipuAiClient: %s", exc)
            else:
                logger.warning("ZHIPU_API_KEY is missing, AI service is disabled.")
        else:
            logger.error("zai-sdk is not installed. Please install with 'pip install zai-sdk'.")
        self.max_retries = max(0, int(settings.AI_MAX_RETRIES))
        self.retry_base_delay_seconds = max(0.0, float(settings.AI_RETRY_BASE_DELAY_SECONDS))

    def _build_messages(self, prompt: str, persona: str):
        return [
            {"role": "system", "content": persona},
            {"role": "user", "content": prompt},
        ]

    def _stream_call_with_messages(self, messages: List[Dict[str, str]]):
        if not self.client:
            raise AIError("AI 服务未初始化")

        try:
            return self.client.chat.completions.create(
                model="glm-4.7-flash",
                messages=messages,
                thinking={"type": "enabled"},
                stream=True,
                max_tokens=65536,
                temperature=1.0,
            )
        except Exception as exc:
            raise AIError(f"ZhipuAI API call failed: {exc}") from exc

    @staticmethod
    def _extract_text(delta) -> str:
        def _read_field(obj, key):
            if obj is None:
                return None
            if isinstance(obj, dict):
                return obj.get(key)
            return getattr(obj, key, None)

        content = _read_field(delta, "content")
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        if isinstance(content, dict):
            return str(content.get("text", ""))
        if isinstance(content, list):
            pieces = []
            for item in content:
                if isinstance(item, str):
                    pieces.append(item)
                elif isinstance(item, dict):
                    if "text" in item and item["text"]:
                        pieces.append(str(item["text"]))
                    elif "content" in item and item["content"]:
                        pieces.append(str(item["content"]))
            return "".join(pieces)
        return str(content)

    async def generate_response_stream_with_messages(
        self, messages: List[Dict[str, str]]
    ) -> AsyncIterator[str]:
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        if not messages:
            raise AIError("消息列表不能为空")

        def worker():
            emitted_any_chunk = False
            last_error: Optional[Exception] = None
            total_attempts = self.max_retries + 1
            for attempt in range(total_attempts):
                try:
                    logger.info(
                        "[AI] stream attempt=%s/%s",
                        attempt + 1,
                        total_attempts,
                    )
                    response = self._stream_call_with_messages(messages)
                    for chunk in response:
                        delta = chunk.choices[0].delta
                        content_chunk = self._extract_text(delta)
                        if content_chunk:
                            emitted_any_chunk = True
                            asyncio.run_coroutine_threadsafe(queue.put(content_chunk), loop).result()
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc if isinstance(exc, AIError) else AIError(str(exc))
                    logger.exception(
                        "[AI] stream failed attempt=%s/%s emitted_any_chunk=%s",
                        attempt + 1,
                        total_attempts,
                        emitted_any_chunk,
                    )
                    can_retry = (attempt < self.max_retries) and (not emitted_any_chunk)
                    if not can_retry:
                        break
                    delay = self.retry_base_delay_seconds * (2 ** attempt)
                    if delay > 0:
                        time.sleep(delay)
            if last_error is not None:
                asyncio.run_coroutine_threadsafe(queue.put(last_error), loop).result()
            asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        threading.Thread(target=worker, daemon=True).start()

        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, Exception):
                raise item
            yield item

    async def generate_response_stream(
        self, prompt: str, persona: str = "You are a helpful assistant."
    ) -> AsyncIterator[str]:
        async for chunk in self.generate_response_stream_with_messages(self._build_messages(prompt, persona)):
            yield chunk

    async def generate_response(self, prompt: str, persona: str = "You are a helpful assistant.") -> str:
        full = []
        async for chunk in self.generate_response_stream(prompt, persona):
            full.append(chunk)
        return "".join(full)


ai_service = AIService()
