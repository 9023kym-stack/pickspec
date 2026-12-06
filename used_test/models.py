import asyncio
import logging

import httpx
from google.adk.models import Gemini
from google.genai import errors as genai_errors
from google.genai import types

logger = logging.getLogger(__name__)

# 기본 모델이 계속 바쁘면(429, 503) 차례로 바꿔 탈 예비 모델들. 없는 모델(404)이면 건너뛴다.
FALLBACK_MODELS = ["gemini-flash-lite-latest", "gemini-flash-latest"]
NETWORK_ERRORS = (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError, httpx.WriteError)


class RetryGemini(Gemini):
    """네트워크가 끊기면 다시 보내고, 서버가 계속 바쁘면 예비 모델로 바꿔 탄다."""

    async def _try_model(self, llm_request, stream):
        # 연결이 순간 끊긴 경우: 1~2초 쉬고 최대 3번 다시 보낸다.
        for attempt in range(3):
            try:
                async for response in super().generate_content_async(llm_request, stream):
                    yield response
                return
            except NETWORK_ERRORS:
                if attempt == 2:
                    raise
                await asyncio.sleep(1 + attempt)

    async def generate_content_async(self, llm_request, stream=False):
        candidates = [llm_request.model or self.model] + [
            m for m in FALLBACK_MODELS if m != (llm_request.model or self.model)
        ]
        last_error = None
        for i, model_name in enumerate(candidates):
            llm_request.model = model_name
            try:
                async for response in self._try_model(llm_request, stream):
                    yield response
                return
            except genai_errors.APIError as e:
                # 바쁨(429, 503)이나 없는 모델(404)일 때만 다음 모델로 넘어간다.
                if e.code not in (404, 429, 503) or i == len(candidates) - 1:
                    raise
                logger.warning("모델 %s 실패(%s). 예비 모델로 전환합니다.", model_name, e.code)
                last_error = e
        if last_error:
            raise last_error


def build_retry_model(model: str = "gemini-3.5-flash-lite") -> RetryGemini:
    """5초 넘게 쉰 연결을 닫고 재시도/예비모델 전환이 적용된 RetryGemini를 만든다."""
    return RetryGemini(
        model=model,
        client_kwargs={
            "http_options": types.HttpOptions(
                async_client_args={"limits": httpx.Limits(keepalive_expiry=5.0)},
                # 서버가 바쁠 때(429, 503 등) 2초, 4초, 8초... 기다리며 최대 5번 다시 보낸다.
                retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2, max_delay=20),
            )
        },
    )
