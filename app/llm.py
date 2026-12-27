# Step 9: talking to the LLM, the AI model that writes Genie's replies and picks its tools.
# Groq accepts OpenAI's request format, so the `openai` library talks to it: only the web address and
# the key are Groq's. To swap the provider or a model, edit PROVIDERS and MODELS below.

import logging
import os
import time

from openai import APIConnectionError, APIError, AsyncOpenAI, RateLimitError

PROVIDERS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key_name": "GROQ_API_KEY"},
}

# Tried in this order. If one is rate limited, too slow or fails, Genie continues with the next one.
# "settings" are extra request fields only that model needs. Qwen writes its hidden thinking into the
# reply unless told otherwise, and Groq refuses that together with tools, so we ask it to hide it.
# "max_output": on Groq's free plan Qwen may write only 1,000 tokens a minute, and Groq refuses any
# request that asks for more, so Qwen gets a smaller limit than the default below.
MODELS = [
    {"provider": "groq", "name": "openai/gpt-oss-120b", "settings": {}},
    {"provider": "groq", "name": "qwen/qwen3.8-27b", "settings": {"reasoning_format": "hidden"}, "max_output": 500},
    {"provider": "groq", "name": "openai/gpt-oss-20b", "settings": {}},
]

TIMEOUT_SECONDS = 20         # a model that takes longer than this counts as "too slow"
REST_SECONDS = 60            # after a failure, skip that model for a minute (Groq's limits are per minute)
MAX_WAIT_SECONDS = 10        # rate limited, and Groq says to wait this long or less: wait, then retry once
MAX_OUTPUT_TOKENS = 1024     # unless the model sets its own max_output; includes the model's hidden thinking
REASONING_EFFORT = "low"     # less hidden thinking: faster and fewer tokens. All three models accept "low".

log = logging.getLogger("genie")
_clients = {}                # provider -> its client, made once and reused
_resting_until = {}          # model name -> the time when we may try it again


class ModelFailed(Exception):
    """This model couldn't answer right now. Genie moves on to the next model."""


class EmptyAnswer(ModelFailed):
    """The model answered with no text and no tool call. Genie asks the same model once more."""


class RateLimited(ModelFailed):
    """Groq said "too many requests". `wait` = the seconds it asked us to wait, or None if it didn't say."""

    def __init__(self, wait):
        super().__init__(f"rate limited, wait {wait} s")
        self.wait = wait


def clean_key(raw, key_name):
    """The key without anything pasted along with it: spaces or new lines anywhere, quotes around it,
    or "GROQ_API_KEY=" in front. A space or new line inside a key makes the request's header invalid,
    so the request fails before it even reaches Groq (an APIConnectionError)."""
    key = "".join((raw or "").split())       # split() cuts at every space, tab and new line; join glues it back
    key = key.strip("\"'")
    key = key.removeprefix(f"{key_name}=")
    return key.strip("\"'")


def api_key(provider):
    """This provider's key from .env (or Render's settings), cleaned. "" if there is none."""
    key_name = PROVIDERS[provider]["key_name"]
    return clean_key(os.getenv(key_name), key_name)


def models_with_key():
    """The models whose provider's key is in .env (or in Render's settings)."""
    return [model for model in MODELS if api_key(model["provider"])]


def available_models():
    """The models we can ask now: those with a key, minus any that are resting after a failure."""
    now = time.monotonic()
    return [model for model in models_with_key() if _resting_until.get(model["name"], 0) <= now]


def rest(model, seconds=None):
    """Skip this model for `seconds` (how long Groq asked us to wait), or REST_SECONDS if we don't know."""
    _resting_until[model["name"]] = time.monotonic() + (seconds or REST_SECONDS)


def _client(provider):
    if provider not in _clients:
        settings = PROVIDERS[provider]
        _clients[provider] = AsyncOpenAI(
            api_key=api_key(provider),
            base_url=settings["base_url"],
            timeout=TIMEOUT_SECONDS,
            max_retries=0,   # the library must not retry on its own: Genie decides when to wait or move on
        )
    return _clients[provider]


def make_reply(text, tool_calls, usage=None):
    """One answer in the same shape, whichever model gave it.
    tool_calls: a list of {"id", "name", "arguments" (a JSON string)}.
    assistant_message: the same answer in the format a model expects to get back in the next request."""
    message = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = [
            {"id": call["id"], "type": "function", "function": {"name": call["name"], "arguments": call["arguments"]}}
            for call in tool_calls
        ]
    return {
        "text": text,
        "tool_calls": tool_calls,
        "assistant_message": message,
        "usage": usage or {"prompt": 0, "completion": 0, "cached": 0},
    }


async def call_model(model, messages, tools, tool_choice="auto"):
    """Ask one model once. Returns make_reply(...).
    Raises RateLimited (with Groq's wait time) or ModelFailed if it can't answer right now.
    `await` lets the server answer other requests while we wait for the model."""
    try:
        response = await _client(model["provider"]).chat.completions.create(
            model=model["name"],
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,        # "auto": the model decides; "required": it must call a tool
            reasoning_effort=REASONING_EFFORT,
            max_completion_tokens=model.get("max_output", MAX_OUTPUT_TOKENS),
            extra_body=model["settings"],   # fields the openai library doesn't know, sent to Groq as they are
        )
    except RateLimitError as error:
        wait = retry_after(error)
        log.warning("model %s is rate limited; Groq asks to wait %s s", model["name"], wait)
        raise RateLimited(wait) from None
    except APIError as error:
        # Too slow (timeout), provider trouble (5xx), or a broken tool call (400).
        # Log only the kind of error and its status code: never the request, which holds the key.
        status = getattr(error, "status_code", "")
        # A connection error wraps the real cause (no internet, a bad header...). Log only the cause's
        # class name: its message can contain the request's headers, and so the key.
        cause = ""
        if isinstance(error, APIConnectionError) and error.__cause__ is not None:
            cause = f"(cause: {type(error.__cause__).__name__})"
        log.warning("model %s failed: %s %s %s", model["name"], type(error).__name__, status, cause)
        raise ModelFailed(f"{type(error).__name__} {status}".strip()) from None

    message = response.choices[0].message
    tool_calls = [
        {"id": call.id, "name": call.function.name, "arguments": call.function.arguments or "{}"}
        for call in (message.tool_calls or [])
        if call.type == "function"
    ]
    if not message.content and not tool_calls:
        # For example, it used up its output tokens while thinking.
        log.warning("model %s gave an empty answer", model["name"])
        raise EmptyAnswer("empty answer")
    return make_reply(message.content, tool_calls, _usage(response.usage))


def retry_after(error):
    """How many seconds Groq asked us to wait, from the "retry-after" header of its 429 answer. None if missing."""
    try:
        return float(error.response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def _usage(usage):
    """Tokens used by one call. cached = prompt tokens the provider remembered from an earlier request."""
    if usage is None:
        return {"prompt": 0, "completion": 0, "cached": 0}
    details = usage.prompt_tokens_details
    return {
        "prompt": usage.prompt_tokens or 0,
        "completion": usage.completion_tokens or 0,
        "cached": (details.cached_tokens if details else 0) or 0,
    }
