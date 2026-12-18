"""Embedding provider abstraction backed by the centralized AI Gateway."""

from collections.abc import Iterable, Sequence
from typing import Protocol, runtime_checkable

from pydantic import SecretStr

from app.config import Settings, get_settings, is_api_key_configured
from app.gateway.callbacks import GatewayError
from app.gateway.client import AIGateway
from app.gateway.models import GatewayCallContext
from app.security.leakage import assert_no_leaks
from app.store.repository import OperationalRepository

DEFAULT_EMBEDDING_DIM = 1536


class EmbeddingUnavailableError(RuntimeError):
    """Raised when vector embeddings cannot be generated (missing key, outage, budget, etc.)."""

    def __init__(self, message: str, *, reason_code: str = "embedding_unavailable") -> None:
        super().__init__(message)
        self.reason_code = reason_code


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Protocol implemented by embedding backends (OpenAI via AIGateway or local test doubles)."""

    @property
    def model_name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def get_default_embedding_model(settings: Settings | None = None) -> str:
    """Return the embedding model configured in .env via Settings."""
    resolved = settings or get_settings()
    return resolved.openai_embedding_model.strip()


class OpenAIEmbeddingProvider:
    """Embedding provider delegating to AIGateway for settings, leak checks, and cost tracking."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        timeout: float | None = None,
        settings: Settings | None = None,
        forbidden_values: Iterable[str] = (),
        repo: OperationalRepository | None = None,
        gateway: AIGateway | None = None,
        sensitive: bool = False,
    ) -> None:
        base_settings = settings or (gateway.settings if gateway else get_settings())
        updates: dict[str, object] = {}
        if api_key is not None:
            updates["openai_api_key"] = SecretStr(api_key)
        if model is not None:
            updates["openai_embedding_model"] = model
        if dimensions is not None:
            updates["openai_embedding_dimensions"] = dimensions
        if timeout is not None:
            updates["openai_timeout_seconds"] = timeout

        self._settings = base_settings.model_copy(update=updates) if updates else base_settings
        self._model = get_default_embedding_model(self._settings)
        self._dimensions = self._settings.openai_embedding_dimensions
        self._forbidden_values = tuple(forbidden_values)
        self._sensitive = sensitive
        self._gateway = gateway or AIGateway(
            settings=self._settings,
            repo=repo,
            forbidden_values=self._forbidden_values,
        )

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def configured(self) -> bool:
        return is_api_key_configured(self._settings.openai_api_key.get_secret_value())

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        items = list(texts)
        if not items:
            return []

        assert_no_leaks(items, forbidden_values=self._forbidden_values)
        try:
            result = self._gateway.embed_texts(
                items,
                model=self._model,
                dimensions=self._dimensions,
                context=GatewayCallContext(sensitive=self._sensitive),
                forbidden_values=self._forbidden_values,
            )
            return result.vectors
        except GatewayError as exc:
            raise EmbeddingUnavailableError(str(exc), reason_code=exc.reason_code) from exc

    def embed_query(self, text: str) -> list[float]:
        vectors = self.embed_texts([text])
        return vectors[0]
