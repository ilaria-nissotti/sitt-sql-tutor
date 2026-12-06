"""Talking to an LLM.

Which model to use is configured in `config/models.toml` (one entry per model) and
API keys live in `.env`. Every supported provider speaks the OpenAI chat API,
so switching models only means picking another entry:

    client = LLMClient.from_name("groq-gpt-oss")
    text = client.complete([{"role": "user", "content": "Hello"}])
"""

from __future__ import annotations

import os
import re
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from sitt.paths import ENV_FILE, MODELS_FILE

# Read API keys from .env (if present) into environment variables.
load_dotenv(ENV_FILE)

Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": "..."}


class LLMError(Exception):
    """Configuration problem or failed API call. The message says what to fix."""


@dataclass(frozen=True)
class ModelConfig:
    """One entry of config/models.toml."""

    name: str                       # entry name, e.g. "gemini-flash"
    provider: str = "openai"        # "openai" (any OpenAI-compatible API) or "offline"
    model: str = ""                 # provider's model name
    base_url: str | None = None
    api_key_env: str | None = None  # name of the .env variable holding the key
    temperature: float | str = 0.2  # "default" = don't send it (some models, e.g. Claude Haiku 5.5, reject it)
    max_tokens: int = 800           # upper limit for the reply (incl. hidden reasoning)
    reasoning_effort: str | None = None  # "low" | "medium" | "high" for reasoning models (e.g. gpt-oss)
    # Optional sampling settings; None = not sent, the provider's default applies.
    top_p: float | None = None           # only the most likely words that add up to this share (0-1)
    frequency_penalty: float | None = None   # -2..2: >0 = less likely to repeat words often
    presence_penalty: float | None = None    # -2..2: >0 = less likely to repeat words at all
    seed: int | None = None              # same seed + same input = (mostly) the same reply
    no_training: bool = False       # True only if the provider does not train on what we send (see models.toml)
    price_input: float = 0.0        # USD per 1M prompt tokens (0 = free); used by scripts/judge.py
    price_output: float = 0.0       # USD per 1M reply tokens


def training_allowed() -> bool:
    """True if SITT_ALLOW_TRAINING=1 is set: then models that may train on our data can be used too."""
    return os.getenv("SITT_ALLOW_TRAINING", "").strip() == "1"


@dataclass(frozen=True)
class TokenUsage:
    """Tokens one LLM call used, as reported by the provider."""

    prompt: int = 0      # tokens we sent
    reply: int = 0       # tokens the model wrote (incl. hidden reasoning)

    @property
    def total(self) -> int:
        return self.prompt + self.reply


def load_model_configs(path: Path = MODELS_FILE) -> tuple[dict[str, ModelConfig], str]:
    """Read config/models.toml. Returns ({name: config}, default model name)."""
    if not path.exists():
        raise LLMError(f"Model configuration not found: {path}")
    with path.open("rb") as f:
        data = tomllib.load(f)

    configs = {}
    for name, entry in data.get("models", {}).items():
        known = {k: v for k, v in entry.items() if k in ModelConfig.__dataclass_fields__}
        unknown = set(entry) - set(known)
        if unknown:
            raise LLMError(f"models.toml [{name}]: unknown setting(s) {sorted(unknown)}")
        configs[name] = ModelConfig(name=name, **known)

    default = data.get("default") or next(iter(configs), None)
    if default not in configs:
        raise LLMError(f"models.toml: default model '{default}' is not defined.")
    return configs, default


def get_model_config(name: str | None = None) -> ModelConfig:
    """Config for one model by name (None = the default from models.toml)."""
    configs, default = load_model_configs()
    name = name or default
    if name not in configs:
        raise LLMError(f"Unknown model '{name}'. Defined in models.toml: {', '.join(configs)}")
    return configs[name]


class LLMClient:
    """Sends chat messages to the configured model and returns the reply text."""

    def __init__(self, config: ModelConfig, max_retries: int = 3):
        self.config = config
        self.max_retries = max_retries
        self.last_usage = TokenUsage()   # tokens used by the most recent call
        self._client = None

        # Student queries and task texts go to the provider: never to one that may train on them.
        if not config.no_training and not training_allowed():
            raise LLMError(
                f"Model '{config.name}' is blocked: its provider may use what we send for training. "
                f"Choose a model marked no_training = true in config/models.toml "
                f"(e.g. groq-gpt-oss, openai-mini, claude-haiku, ollama-llama)."
            )

        if config.provider == "offline":
            return
        if config.provider != "openai":
            raise LLMError(f"Model '{config.name}': unknown provider '{config.provider}'.")

        from openai import OpenAI  # imported lazily: not needed for the offline model

        api_key = "not-needed"   # local servers like Ollama accept any key
        if config.api_key_env:
            api_key = os.getenv(config.api_key_env, "").strip()
            if not api_key:
                raise LLMError(
                    f"Model '{config.name}' needs an API key: set {config.api_key_env} in your .env "
                    f"file (see .env.example), or use --model offline to test without an LLM."
                )
        self._client = OpenAI(base_url=config.base_url, api_key=api_key)

    @classmethod
    def from_name(cls, name: str | None = None) -> "LLMClient":
        """Build a client for a models.toml entry (None = default model)."""
        return cls(get_model_config(name))

    @property
    def name(self) -> str:
        return self.config.name

    def complete(self, messages: list[Message]) -> str:
        """Send messages and return the reply. Retries on short rate limits and network errors.

        The tokens used are stored in `self.last_usage`.
        """
        self.last_usage = TokenUsage()
        if self._client is None:   # offline model
            return ("[offline placeholder hint] No LLM was called. Choose a real model with "
                    "--model to get actual hints.")

        from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError

        options = {"max_tokens": self.config.max_tokens}
        if self.config.temperature != "default":
            options["temperature"] = self.config.temperature
        if self.config.reasoning_effort:
            options["reasoning_effort"] = self.config.reasoning_effort
        for name in ("top_p", "frequency_penalty", "presence_penalty", "seed"):
            if getattr(self.config, name) is not None:
                options[name] = getattr(self.config, name)

        for attempt in range(1, self.max_retries + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self.config.model, messages=messages, **options)
                if response.usage:
                    self.last_usage = TokenUsage(prompt=response.usage.prompt_tokens or 0,
                                                 reply=response.usage.completion_tokens or 0)
                return (response.choices[0].message.content or "").strip()
            except (RateLimitError, APIConnectionError, APITimeoutError) as error:
                # A daily quota won't recover within seconds: fail at once instead of retrying.
                daily = isinstance(error, RateLimitError) and re.search(r"per day|\bTPD\b|\bRPD\b", str(error))
                if attempt == self.max_retries or daily:
                    raise LLMError(f"{self.name}: {error}") from error
                time.sleep(5 * attempt)   # free tiers rate-limit; wait and try again
            except APIStatusError as error:
                if error.status_code >= 500 and attempt < self.max_retries:
                    time.sleep(5 * attempt)
                    continue
                # gpt-oss sometimes tries to call a built-in tool we don't offer; Groq then
                # rejects the reply. It's random, so simply asking again usually works.
                if "called a tool" in str(error) and attempt < self.max_retries:
                    continue
                raise LLMError(f"{self.name}: {error}") from error
        raise LLMError(f"{self.name}: no response")  # not reached


class FallbackClient:
    """Several models in order: if one fails (daily limit, outage, missing key), the next one answers.

        client = FallbackClient(["groq-gpt-oss", "groq-gpt-oss-20b", "groq-qwen"])
        client.complete(messages)      # same interface as LLMClient
        client.name                    # the model that gave the last answer

    Used by the student app when SITT_MODEL lists several models, separated by commas. A short rate
    limit makes the earlier models move on at once (one try each) instead of waiting; only the last
    model retries. Raises LLMError only when every model failed.
    """

    def __init__(self, names: list[str], max_retries: int = 3):
        if not names:
            raise LLMError("No model given.")
        self.names = list(names)
        self.max_retries = max_retries
        self._clients: dict[str, LLMClient] = {}
        self._current = self.names[0]
        self.last_usage = TokenUsage()

    def _client(self, name: str) -> LLMClient:
        if name not in self._clients:
            last = name == self.names[-1]
            self._clients[name] = LLMClient(get_model_config(name), max_retries=self.max_retries if last else 1)
        return self._clients[name]

    @property
    def name(self) -> str:
        return self._current

    @property
    def config(self) -> ModelConfig:
        return get_model_config(self._current)

    def complete(self, messages: list[Message]) -> str:
        errors = []
        for name in self.names:
            try:
                client = self._client(name)       # may raise: e.g. blocked model or missing API key
                reply = client.complete(messages)
            except LLMError as error:
                errors.append(str(error))
                continue
            self._current, self.last_usage = name, client.last_usage
            return reply
        self.last_usage = TokenUsage()
        raise LLMError("No model could answer. " + " | ".join(errors))


def model_names(setting: str) -> list[str]:
    """The models of a setting like SITT_MODEL: one name, or several separated by commas."""
    return [name.strip() for name in str(setting or "").split(",") if name.strip()]
