"""Optional sampling settings (top_p, penalties, seed) and overrides from the testing page."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from sitt.llm import LLMClient, ModelConfig


class _Recorder:
    """Stands in for the OpenAI client: remembers the options of the last request."""

    def __init__(self):
        self.options = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model, messages, **options):
        self.options = options
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content="hint"))])


def _sent(config: ModelConfig) -> dict:
    client = LLMClient(replace(config, provider="offline"))
    client._client = recorder = _Recorder()
    client.complete([{"role": "user", "content": "x"}])
    return recorder.options


BASE = ModelConfig(name="test", model="m", no_training=True)


def test_unset_settings_are_not_sent():
    assert _sent(BASE) == {"max_tokens": 800, "temperature": 0.2}


def test_set_settings_are_sent():
    config = replace(BASE, top_p=0.5, frequency_penalty=0.8, presence_penalty=-0.3, seed=7,
                     reasoning_effort="high", max_tokens=300, temperature=1.1)
    assert _sent(config) == {"max_tokens": 300, "temperature": 1.1, "reasoning_effort": "high",
                             "top_p": 0.5, "frequency_penalty": 0.8, "presence_penalty": -0.3, "seed": 7}


def test_zero_values_are_sent_too():
    """0 is a real choice (e.g. top_p 0 or seed 0), not 'unset'."""
    assert _sent(replace(BASE, seed=0, frequency_penalty=0.0))["seed"] == 0


def test_testing_page_overrides_one_model_entry():
    pytest.importorskip("streamlit")
    from sitt.ui.practice import new_client, settings_label

    client = new_client("offline", (("temperature", 0.9), ("seed", 3)))
    assert client.config.temperature == 0.9 and client.config.seed == 3
    assert settings_label((("temperature", 0.9), ("reasoning_effort", "high"))) == "temp 0.9 · reasoning high"
    assert settings_label(()) == ""
    with pytest.raises(TypeError):
        new_client("offline", (("verbosity", "low"),))
