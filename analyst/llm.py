"""All LLM calls go through here, for both backends:

- "ollama":     a local model on this Mac (free, offline, private, but small and slow on 8 GB)
- "openrouter": cloud models through OpenRouter's OpenAI-compatible API (needs a free key)

The rest of the app only calls chat() / chat_stream(), so it doesn't care which
backend is active. Errors become LLMUnavailable with a message that says how to fix them.
"""

import os
import time
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache

import httpx
import ollama
import openai
from dotenv import load_dotenv

import config

load_dotenv(config.ENV_FILE)   # puts OPENROUTER_API_KEY from .env into os.environ


class LLMUnavailable(RuntimeError):
    pass


class ModelBusy(LLMUnavailable):
    """This one model can't answer now, but another might."""


@dataclass(frozen=True)
class Model:
    label: str      # name shown in the app, e.g. "Gemma 4 31B · OpenRouter (free)"
    backend: str    # "ollama" or "openrouter"
    name: str       # model id, e.g. "google/gemma-4-31b-it:free"


def get_model(label: str) -> Model:
    backend, name = config.MODEL_CHOICES[label]
    return Model(label, backend, name)


# Each thread has its own choice, and Streamlit runs every visitor in a thread of their own. With one shared
# setting, a visitor picking a cloud model could redirect someone else's private session to the cloud.
_active: ContextVar[Model] = ContextVar("active model", default=get_model(config.DEFAULT_MODEL))


def active() -> Model:
    return _active.get()


def use(label: str) -> None:
    """Switch the model for later chat() calls in this thread (the app calls this at the start of every run)."""
    _active.set(get_model(label))
    _answered_by.set("")


def check_ready() -> None:
    """Raise LLMUnavailable if the active model can't be used right now."""
    if active().backend == "ollama":
        _check_ollama(active().name)
    else:
        _check_openrouter_key(_openrouter_key())


def chat(system: str, user: str) -> str:
    """Send one system + user message and return the full reply."""
    if active().backend == "ollama":
        return _ollama_call(system, user, stream=False).message.content.strip()
    return _first_available(system, user)


# Which model wrote the last reply in this thread, and until when a busy model is tried last
_answered_by: ContextVar[str] = ContextVar("answered by", default="")
_busy_until: dict[str, float] = {}


def answered_by() -> str:
    """The model that wrote the last reply. It can differ from active() when that one was busy."""
    return _answered_by.get() or active().name


def _first_available(system: str, user: str) -> str:
    """Ask the chosen cloud model, then the other cloud models if it's busy. Local models are never mixed in:
    someone who chose one did so to keep their data on this computer."""
    names = [active().name]
    if config.SWITCH_WHEN_BUSY:
        names += [name for backend, name in config.MODEL_CHOICES.values() if backend == "openrouter" and name != names[0]]
    now = time.monotonic()
    names.sort(key=lambda name: _busy_until.get(name, 0) > now)      # stable, so otherwise the order is kept
    for name in names:
        try:
            response = _openrouter_call(name, system, user, stream=False)
            text = (response.choices[0].message.content or "").strip() if response.choices else ""
            if not text:
                raise ModelBusy(f"'{name}' sent an empty reply. Try again, or pick another model in the sidebar.")
        except ModelBusy as e:
            _busy_until[name] = time.monotonic() + config.BUSY_PAUSE
            problem = e
            continue
        _answered_by.set(name)
        return text
    if len(names) == 1:
        raise problem
    raise LLMUnavailable("All the free AI models are busy or not answering right now. Try again in a few minutes.")


def chat_stream(system: str, user: str) -> Iterator[str]:
    """Like chat(), but yields the reply piece by piece as it's generated (for the UI)."""
    if active().backend == "ollama":
        for part in _ollama_call(system, user, stream=True):
            yield part.message.content
        return
    for chunk in _openrouter_call(active().name, system, user, stream=True):
        if chunk.choices and chunk.choices[0].delta.content:
            yield chunk.choices[0].delta.content


def _messages(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# --- Ollama (local) -----------------------------------------------------------

OLLAMA_NOT_RUNNING = "Ollama is not running. Start it with:  brew services start ollama"


@lru_cache(maxsize=1)
def get_ollama_client() -> ollama.Client:
    return ollama.Client(host=config.OLLAMA_HOST)


def ollama_available() -> bool:
    """True if an Ollama server answers (never the case on hosted servers like Streamlit Cloud)."""
    try:
        get_ollama_client().list()
        return True
    except Exception:
        return False


def _check_ollama(model: str) -> None:
    try:
        installed = {m.model for m in get_ollama_client().list().models}
    except ConnectionError:
        raise LLMUnavailable(OLLAMA_NOT_RUNNING) from None
    if model not in installed:
        raise LLMUnavailable(f"Model '{model}' is not downloaded. Run:  ollama pull {model}")


def _ollama_call(system: str, user: str, stream: bool):
    try:
        return get_ollama_client().chat(
            model=active().name,
            messages=_messages(system, user),
            stream=stream,
            options={
                "temperature": config.LLM_TEMPERATURE,
                # Ollama's default context is small; without this, long prompts get silently cut off.
                "num_ctx": config.LLM_CONTEXT_TOKENS,
            },
        )
    except ConnectionError:
        raise LLMUnavailable(OLLAMA_NOT_RUNNING) from None
    except ollama.ResponseError as e:
        if e.status_code == 404:
            raise LLMUnavailable(
                f"Model '{active().name}' is not downloaded. Run:  ollama pull {active().name}"
            ) from None
        raise


# --- OpenRouter (cloud) -------------------------------------------------------

NO_KEY = ("No OpenRouter API key found. Create a free key at https://openrouter.ai/keys, then add "
          "this line to the .env file in the project folder (or, when hosted on Streamlit Cloud, to the "
          "app's Settings → Secrets):  OPENROUTER_API_KEY=sk-or-...")


def _openrouter_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise LLMUnavailable(NO_KEY)
    return key


@lru_cache(maxsize=4)
def _check_openrouter_key(key: str) -> None:
    """Ask OpenRouter whether the key is valid. Cached, so the app doesn't re-check on every click."""
    try:
        response = httpx.get(f"{config.OPENROUTER_BASE_URL}/key",
                             headers={"Authorization": f"Bearer {key}"}, timeout=10)
    except httpx.HTTPError:
        raise LLMUnavailable("Can't reach OpenRouter. Check your internet connection.") from None
    if response.status_code == 401:
        raise LLMUnavailable("OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env.")


@lru_cache(maxsize=4)
def get_openrouter_client(key: str) -> openai.OpenAI:
    return openai.OpenAI(
        api_key=key,
        base_url=config.OPENROUTER_BASE_URL,
        timeout=60,      # free models are sometimes slow; after this, trying another one is quicker
        max_retries=0,
        default_headers={"X-Title": "AI Data Analyst"},   # shows the app name on OpenRouter
    )


def _openrouter_call(model: str, system: str, user: str, stream: bool):
    try:
        return get_openrouter_client(_openrouter_key()).chat.completions.create(
            model=model,
            messages=_messages(system, user),
            temperature=config.LLM_TEMPERATURE,
            stream=stream,
        )
    except openai.AuthenticationError:
        raise LLMUnavailable("OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env.") from None
    except openai.RateLimitError as e:
        # Popular free models share one pool across all OpenRouter users; that's not your own limit.
        if "upstream" in str(e.body):
            raise ModelBusy(
                f"'{model}' is busy right now (its free pool is shared by everyone on OpenRouter). "
                "Try again in a minute, or pick another model in the sidebar."
            ) from None
        raise LLMUnavailable(
            "Free-model limit reached (OpenRouter allows about 20 requests a minute and 50 a day on free "
            "models). Wait a minute, or pick another model in the sidebar."
        ) from None
    except openai.NotFoundError:
        raise ModelBusy(
            f"'{model}' is no longer available on OpenRouter (free models change often). "
            "Pick another model, or update MODEL_CHOICES in config.py."
        ) from None
    except openai.APITimeoutError:
        raise ModelBusy(f"'{model}' didn't answer within a minute. Try again, or pick another model.") from None
    except openai.APIConnectionError:
        raise LLMUnavailable("Can't reach OpenRouter. Check your internet connection.") from None
    except openai.APIStatusError as e:
        # e.g. 402/403: some free models need "Allow free model training" in OpenRouter's privacy settings.
        raise LLMUnavailable(f"OpenRouter error {e.status_code} for {model}: {e.message}") from None
