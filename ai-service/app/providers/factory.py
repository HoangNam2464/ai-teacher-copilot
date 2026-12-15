from typing import Dict, List, Optional, Type
from app.core.config import settings
from app.providers.base import BaseAIProvider
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.mock_provider import MockAIProvider
from app.providers.fallback_provider import FallbackAIProvider

class UnsupportedProviderError(ValueError):
    """Raised when an unrecognized AI provider is requested."""
    pass

class AIProviderFactory:
    """
    Factory & Resolver for AI Providers.
    Supports dynamic registration, configuration-driven resolution,
    and client instance caching.
    """

    def __init__(self):
        self._registry: Dict[str, Type[BaseAIProvider]] = {
            "gemini": GeminiProvider,
            "openai": OpenAIProvider,
            "mock": MockAIProvider,
        }
        self._instances: Dict[str, BaseAIProvider] = {}

    def register_provider(self, name: str, provider_cls: Type[BaseAIProvider]) -> None:
        """
        Register a new or custom AI provider class at runtime.
        Enables business logic and test suites to inject alternative providers
        without modifying core code.
        """
        normalized = name.strip().lower()
        if not issubclass(provider_cls, BaseAIProvider):
            raise TypeError(f"Provider class {provider_cls} must inherit from BaseAIProvider")
        self._registry[normalized] = provider_cls
        if normalized in self._instances:
            del self._instances[normalized]

    def resolve(self, provider_name: Optional[str] = None) -> BaseAIProvider:
        """
        Resolve an AI provider instance based on an explicit provider_name
        or the application settings (settings.AI_PROVIDER).
        """
        target = (provider_name or settings.AI_PROVIDER).strip().lower()
        if target == "mock" and settings.FASTAPI_ENV.strip().lower() in {"prod", "production"}:
            raise UnsupportedProviderError("Mock AI provider is unavailable in production.")

        if target in self._instances:
            return self._instances[target]

        if target not in self._registry:
            supported = ", ".join(f"'{k}'" for k in self._registry.keys())
            raise UnsupportedProviderError(
                f"Unsupported AI Provider: '{target}'. Supported providers are: {supported}."
            )

        if target == "openai":
            instance = OpenAIProvider(
                api_key=settings.OPENAI_API_KEY,
                model_name=getattr(settings, "OPENAI_MODEL", "gpt-4o-mini"),
            )
        elif target == "gemini":
            fallback_models = [
                m.strip()
                for m in getattr(settings, "GEMINI_FALLBACK_MODELS", "").split(",")
                if m.strip()
            ]
            instance = GeminiProvider(
                api_key=settings.GEMINI_API_KEY,
                model_name=settings.GEMINI_MODEL,
                embedding_model=settings.GEMINI_EMBEDDING_MODEL,
                embedding_dimension=settings.EMBEDDING_DIMENSION,
                fallback_models=fallback_models,
                max_retries=getattr(settings, "GEMINI_MAX_RETRIES", 2),
                retry_base_delay=getattr(settings, "GEMINI_RETRY_BASE_DELAY_SECONDS", 1.5),
            )
        elif target == "mock":
            instance = MockAIProvider(
                embedding_dimension=getattr(settings, "EMBEDDING_DIMENSION", 768),
            )
        else:
            provider_cls = self._registry[target]
            instance = provider_cls()

        self._instances[target] = instance
        return instance

    def create_fallback_provider(
        self,
        primary_name: Optional[str] = None,
        fallback_name: Optional[str] = None,
    ) -> FallbackAIProvider:
        """
        Create a FallbackAIProvider combining a primary and secondary provider.
        Enables transparent error fallback if the primary provider encounters an AIProviderError.
        """
        primary = self.resolve(primary_name or settings.AI_PROVIDER)
        fb_target = fallback_name or getattr(settings, "AI_FALLBACK_PROVIDER", None)
        if not fb_target:
            fb_target = "openai" if (primary_name or settings.AI_PROVIDER).lower() == "gemini" else "gemini"
        fallback = self.resolve(fb_target)
        return FallbackAIProvider(primary=primary, fallback=fallback)

    def list_supported_providers(self) -> List[str]:
        """Return list of all registered provider names."""
        return list(self._registry.keys())

    def clear_cache(self) -> None:
        """Clear cached provider instances."""
        self._instances.clear()

# Global factory singleton
provider_factory = AIProviderFactory()

def get_ai_provider(provider_name: Optional[str] = None) -> BaseAIProvider:
    """
    Convenience resolver function for services, ingestion, retrieval, and route handlers.
    Resolves provider from config or explicit parameter. If AI_FALLBACK_PROVIDER is set
    and no explicit provider is requested, automatically returns a FallbackAIProvider.
    """
    if provider_name is None and getattr(settings, "AI_FALLBACK_PROVIDER", "").strip():
        return provider_factory.create_fallback_provider(
            primary_name=settings.AI_PROVIDER,
            fallback_name=settings.AI_FALLBACK_PROVIDER.strip(),
        )
    return provider_factory.resolve(provider_name)
