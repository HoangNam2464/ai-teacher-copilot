import json
from typing import Any, Dict, List, Optional
import google.generativeai as genai
from google.api_core import exceptions as google_exceptions
import httpx
import pydantic

from app.providers.base import BaseAIProvider
from app.providers.exceptions import (
    AIProviderError,
    AuthenticationError,
    InvalidRequestError,
    RateLimitError,
    ServiceUnavailableError,
)


class GeminiProvider(BaseAIProvider):
    """
    Adapter for Google Gemini LLM and Embedding models.
    Supports asynchronous structured generation and dense vector embeddings.
    """

    def __init__(
        self,
        api_key: str = "",
        model_name: str = "gemini-3.5-flash",
        embedding_model: str = "gemini-embedding-001",
        embedding_dimension: int = 768,
    ):
        super().__init__()
        self.api_key = api_key.strip() if api_key else ""
        self.model_name = model_name
        self.embedding_model = f"models/{embedding_model.removeprefix('models/')}"
        self.embedding_dimension = embedding_dimension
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

    async def generate_structured_output(
        self,
        system_prompt: str,
        user_prompt: str,
        response_schema: Any,
        context_chunks: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        self._ensure_authenticated()

        try:
            # Combine system and user prompt with context if available inside <sources> tags (Rule 7.3)
            base_prompt = f"{system_prompt}\n\n{user_prompt}"
            full_prompt = self.format_prompt_with_sources(base_prompt, context_chunks)
            model = self.model_name.removeprefix("models/")
            # The legacy SDK converts schemas to a protobuf that rejects Pydantic defaults.
            async with httpx.AsyncClient(timeout=90) as client:
                response = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": self.api_key},
                    json={
                        "contents": [{"parts": [{"text": full_prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "responseJsonSchema": response_schema.model_json_schema(),
                        },
                    },
                )
            response.raise_for_status()
            candidates = response.json().get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            output_text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
            if not output_text.strip():
                raise InvalidRequestError("Gemini returned empty response text.", provider="gemini")

            return response_schema.model_validate_json(output_text)

        except httpx.HTTPStatusError as e:
            status_code = e.response.status_code
            error_type = {
                400: InvalidRequestError,
                401: AuthenticationError,
                403: AuthenticationError,
                429: RateLimitError,
            }.get(status_code, ServiceUnavailableError)
            raise error_type(f"Gemini generation returned HTTP {status_code}.", provider="gemini", original_error=e) from e
        except httpx.RequestError as e:
            raise ServiceUnavailableError("Gemini generation request failed.", provider="gemini", original_error=e) from e
        except (json.JSONDecodeError, pydantic.ValidationError) as e:
            raise InvalidRequestError(
                f"Failed to validate Gemini structured output against schema: {e}",
                provider="gemini",
                original_error=e,
            )
        except Exception as e:
            if isinstance(e, AIProviderError):
                raise
            raise AIProviderError(f"Unexpected error in Gemini provider: {e}", provider="gemini", original_error=e)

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
