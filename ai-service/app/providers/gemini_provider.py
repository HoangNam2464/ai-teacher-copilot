import asyncio
import json
from typing import Any, Dict, List, Optional, Tuple
import google.generativeai as genai
from google.api_core import exceptions as google_exceptions
import httpx
import pydantic
import structlog

from app.providers.base import BaseAIProvider
from app.providers.exceptions import (
    AIProviderError,
    AuthenticationError,
    InvalidRequestError,
    RateLimitError,
    ServiceUnavailableError,
)

logger = structlog.get_logger()

_TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}
_FALLBACK_ELIGIBLE_HTTP_STATUSES = {404, 429, 500, 502, 503, 504}


class GeminiProvider(BaseAIProvider):
    """
    Adapter for Google Gemini LLM and Embedding models.
    Supports asynchronous structured generation with transient retry/backoff
    and real Gemini model fallback, plus dense vector embeddings.
    """

    def __init__(
        self,
        api_key: str = "",
        model_name: str = "gemini-3.5-flash",
        embedding_model: str = "gemini-embedding-001",
        embedding_dimension: int = 768,
        fallback_models: Optional[List[str]] = None,
        max_retries: int = 0,
        retry_base_delay: float = 1.5,
    ):
        super().__init__()
        self.api_key = api_key.strip() if api_key else ""
        self.model_name = model_name
        self.embedding_model = f"models/{embedding_model.removeprefix('models/')}"
        self.embedding_dimension = embedding_dimension
        self.fallback_models = [m.strip() for m in (fallback_models or []) if m and m.strip()]
        self.max_retries = max(0, int(max_retries))
        self.retry_base_delay = max(0.0, float(retry_base_delay))
        if self.api_key:
            genai.configure(api_key=self.api_key)

    @property
    def provider_name(self) -> str:
        return "gemini"

    def _ensure_authenticated(self) -> None:
        """Validate that API key is configured before making requests."""
        if not self.api_key:
            raise AuthenticationError(
                "Gemini API key is not configured. Please set GEMINI_API_KEY in environment or .env.",
                provider="gemini",
            )

    def _candidate_models(self) -> List[str]:
        """Return ordered deduplicated list of real Gemini models to try."""
        candidates: List[str] = []
        for raw in [self.model_name, *self.fallback_models]:
            normalized = raw.strip().removeprefix("models/")
            if normalized and normalized not in candidates:
                candidates.append(normalized)
        return candidates

    @staticmethod
    def _extract_error_details(response: httpx.Response) -> Tuple[str, str]:
        """Extract concise upstream error status and message without leaking secrets."""
        try:
            body = response.json()
            err = body.get("error") if isinstance(body, dict) else None
            if isinstance(err, dict):
                upstream_status = str(err.get("status") or "")
                upstream_msg = str(err.get("message") or "").strip()
                first_line = upstream_msg.splitlines()[0][:240] if upstream_msg else ""
                return upstream_status, first_line
        except Exception:
            pass
        return "", ""

    @staticmethod
    def _is_daily_quota_exhausted(response: httpx.Response) -> bool:
        """Detect long-window daily quota exhaustion where short sleep retries cannot recover."""
        try:
            text = response.text.lower()
        except Exception:
            return False
        markers = ("per day", "daily", "free_tier_requests", "please retry in ")
        if any(m in text for m in markers):
            # If retry hint is in minutes/hours (e.g. "44m" or "1h"), don't waste time sleeping on same model
            if "per day" in text or "daily" in text or "free_tier_requests" in text:
                return True
        return False

    @staticmethod
    def _map_http_error(status_code: int, model: str, detail: str, original_error: Exception) -> AIProviderError:
        error_type = {
            400: InvalidRequestError,
            401: AuthenticationError,
            403: AuthenticationError,
            429: RateLimitError,
        }.get(status_code, ServiceUnavailableError)
        suffix = f" ({detail})" if detail else ""
        return error_type(
            f"Gemini generation returned HTTP {status_code} for model '{model}'.{suffix}",
            provider="gemini",
            original_error=original_error,
        )

    async def generate_structured_output(
        self,
        system_prompt: str,
        user_prompt: str,
        response_schema: Any,
        context_chunks: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        self._ensure_authenticated()

        # Combine system and user prompt with context if available inside <sources> tags (Rule 7.3)
        base_prompt = f"{system_prompt}\n\n{user_prompt}"
        full_prompt = self.format_prompt_with_sources(base_prompt, context_chunks)
        payload = {
            "contents": [{"parts": [{"text": full_prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": response_schema.model_json_schema(),
            },
        }

        candidates = self._candidate_models()
        last_error: Optional[AIProviderError] = None

        async with httpx.AsyncClient(timeout=90) as client:
            for model_idx, model in enumerate(candidates):
                has_next_model = model_idx < len(candidates) - 1
                for attempt in range(self.max_retries + 1):
                    try:
                        response = await client.post(
                            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                            headers={"x-goog-api-key": self.api_key},
                            json=payload,
                        )
                        response.raise_for_status()
                        candidates_json = response.json().get("candidates") or []
                        parts = candidates_json[0].get("content", {}).get("parts", []) if candidates_json else []
                        output_text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
                        if not output_text.strip():
                            raise InvalidRequestError("Gemini returned empty response text.", provider="gemini")

                        return response_schema.model_validate_json(output_text)

                    except httpx.HTTPStatusError as e:
                        status_code = e.response.status_code
                        upstream_status, detail = self._extract_error_details(e.response)
                        mapped_error = self._map_http_error(status_code, model, detail, e)
                        last_error = mapped_error

                        # Auth / bad-request errors are non-retryable and should fail immediately.
                        if status_code not in _FALLBACK_ELIGIBLE_HTTP_STATUSES:
                            raise mapped_error from e

                        daily_exhausted = status_code == 429 and self._is_daily_quota_exhausted(e.response)
                        can_retry_same_model = (
                            status_code in _TRANSIENT_HTTP_STATUSES
                            and not daily_exhausted
                            and attempt < self.max_retries
                        )

                        if can_retry_same_model:
                            delay = self.retry_base_delay * (2 ** attempt)
                            logger.warning(
                                "gemini_generation_retrying",
                                model=model,
                                status_code=status_code,
                                upstream_status=upstream_status,
                                attempt=attempt + 1,
                                delay_seconds=delay,
                                detail=detail,
                            )
                            if delay > 0:
                                await asyncio.sleep(delay)
                            continue

                        if has_next_model:
                            logger.warning(
                                "gemini_generation_model_fallback",
                                failed_model=model,
                                next_model=candidates[model_idx + 1],
                                status_code=status_code,
                                upstream_status=upstream_status,
                                daily_quota_exhausted=daily_exhausted,
                                detail=detail,
                            )
                            break

                        raise mapped_error from e

                    except httpx.RequestError as e:
                        last_error = ServiceUnavailableError(
                            f"Gemini generation request failed for model '{model}'.",
                            provider="gemini",
                            original_error=e,
                        )
                        if attempt < self.max_retries:
                            delay = self.retry_base_delay * (2 ** attempt)
                            logger.warning(
                                "gemini_generation_request_error_retrying",
                                model=model,
                                attempt=attempt + 1,
                                delay_seconds=delay,
                                error=str(e),
                            )
                            if delay > 0:
                                await asyncio.sleep(delay)
                            continue
                        if has_next_model:
                            logger.warning(
                                "gemini_generation_request_error_fallback",
                                failed_model=model,
                                next_model=candidates[model_idx + 1],
                                error=str(e),
                            )
                            break
                        raise last_error from e

                    except (json.JSONDecodeError, pydantic.ValidationError) as e:
                        raise InvalidRequestError(
                            f"Failed to validate Gemini structured output against schema: {e}",
                            provider="gemini",
                            original_error=e,
                        )
                    except Exception as e:
                        if isinstance(e, AIProviderError):
                            raise
                        raise AIProviderError(
                            f"Unexpected error in Gemini provider: {e}",
                            provider="gemini",
                            original_error=e,
                        )

        if last_error is not None:
            raise last_error
        raise ServiceUnavailableError("Gemini generation failed with no candidate models.", provider="gemini")

    async def generate_embeddings(self, texts: List[str]) -> List[List[float]]:
        self._ensure_authenticated()

        if not texts:
            return []

        try:
            embeddings = []
            for text in texts:
                if not text.strip():
                    raise InvalidRequestError("Cannot generate embedding for empty text", provider="gemini")
                result = await genai.embed_content_async(
                    model=self.embedding_model,
                    content=text,
                    task_type="retrieval_document",
                    output_dimensionality=self.embedding_dimension,
                )
                embeddings.append(result["embedding"])
            return embeddings

        except google_exceptions.PermissionDenied as e:
            raise AuthenticationError(f"Gemini authentication failed: {e}", provider="gemini", original_error=e)
        except google_exceptions.ResourceExhausted as e:
            raise RateLimitError(f"Gemini quota/rate limit exceeded: {e}", provider="gemini", original_error=e)
        except google_exceptions.InvalidArgument as e:
            raise InvalidRequestError(f"Gemini invalid argument: {e}", provider="gemini", original_error=e)
        except google_exceptions.GoogleAPIError as e:
            raise ServiceUnavailableError(f"Gemini API service error: {e}", provider="gemini", original_error=e)
        except Exception as e:
            if isinstance(e, AIProviderError):
                raise
            raise AIProviderError(
                f"Unexpected error in Gemini embedding generation: {e}",
                provider="gemini",
                original_error=e,
            )
