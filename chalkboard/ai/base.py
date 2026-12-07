from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

EMBED_DIMENSIONS = 1024
Vector = list[float]
# Caps runaway structured output; the largest legitimate answer is 60 syllabus units or 30 chapters with
# 200-character titles, about 4000 tokens.
GENERATE_MAX_TOKENS = 8192


@runtime_checkable
class LLMClient(Protocol):
    def generate(self, prompt: str, schema: dict, max_tokens: int = ...) -> dict: ...

    def chat(self, messages: list[dict[str, str]]) -> str: ...


@runtime_checkable
class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[Vector]: ...


@runtime_checkable
class ModelClient(LLMClient, Embedder, Protocol): ...


@dataclass(frozen=True)
class OllamaConfig:
    url: str
    embed_model: str
    write_model: str


class HealthState(StrEnum):
    OK = "ok"
    UNREACHABLE = "unreachable"
    MODEL_MISSING = "model_missing"


@dataclass(frozen=True)
class Health:
    state: HealthState
    missing: tuple[str, ...] = ()
    seconds: float | None = (
        None  # round-trip time of the check when the server answered
    )

    @property
    def pull_commands(self) -> list[str]:
        return [f"ollama pull {m}" for m in self.missing]


class OllamaError(Exception): ...


class OllamaUnreachable(OllamaError): ...


class OllamaTimeout(OllamaError):
    """The server accepted the request but did not answer in time; the job fails at once, never retried or parked."""


class DeadlinePassed(OllamaTimeout):
    """The time limit set with `limit_time` ran out before or during a call."""


class FormatMismatch(OllamaError):
    """The server answered, but not in the requested JSON format."""


class ModelMissing(OllamaError):
    def __init__(self, model: str):
        super().__init__(f"Model {model} is not installed on the Ollama server")
        self.model = model
