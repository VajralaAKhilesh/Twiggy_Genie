# Step 9: talking to the LLM, the AI model that writes Genie's replies and picks its tools.
# Groq and Gemini both accept OpenAI's request format, so the `openai` library talks to both:
# only the web address and the key change. To swap or add a model, edit PROVIDERS and MODELS below.

import logging
import os
import time

from openai import APIError, AsyncOpenAI

PROVIDERS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key_name": "GROQ_API_KEY"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "key_name": "GEMINI_API_KEY"},
}

# Tried in this order. If one is rate limited, too slow or fails, Genie continues with the next one.
MODELS = [
    {"provider": "groq", "name": "openai/gpt-oss-120b"},
    {"provider": "gemini", "name": "gemini-3.5-flash-lite"},
    {"provider": "groq", "name": "openai/gpt-oss-20b"},
]

TIMEOUT_SECONDS = 20         # a model that takes longer than this counts as "too slow"
REST_SECONDS = 60            # after a failure, skip that model for a minute (Groq's limits are per minute)
MAX_OUTPUT_TOKENS = 1024     # includes the model's hidden thinking; Genie's replies are short
REASONING_EFFORT = "low"     # less hidden thinking: faster and fewer tokens. Groq and Gemini both accept "low".

log = logging.getLogger("genie")
_clients = {}                # provider -> its client, made once and reused
_resting_until = {}          # model name -> the time when we may try it again


class ModelFailed(Exception):
    """This model couldn't answer right now. Genie moves on to the next model."""


def available_models():
    """The models we can use now: those whose key is in .env, minus any that failed in the last minute.
    If every model is resting, try them all anyway rather than give up."""
    with_key = [model for model in MODELS if os.getenv(PROVIDERS[model["provider"]]["key_name"])]
    now = time.monotonic()
    rested = [model for model in with_key if _resting_until.get(model["name"], 0) <= now]
    return rested or with_key


def rest(model):
    """Skip this model for REST_SECONDS."""
    _resting_until[model["name"]] = time.monotonic() + REST_SECONDS


def _client(provider):
    if provider not in _clients:
        settings = PROVIDERS[provider]
        _clients[provider] = AsyncOpenAI(
            api_key=os.environ[settings["key_name"]],
            base_url=settings["base_url"],
            timeout=TIMEOUT_SECONDS,
            max_retries=0,   # don't wait and retry the same model: moving on to the next model is faster
        )
    return _clients[provider]


def make_reply(text, tool_calls, usage=None):
    """One answer in the same shape, whichever model gave it.
    tool_calls: a list of {"id", "name", "arguments" (a JSON string), "extra" (optional)}.
    assistant_message: the same answer in the format a model expects to get back in the next request."""
    message = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": call["id"],
                "type": "function",
                "function": {"name": call["name"], "arguments": call["arguments"]},
                **call.get("extra", {}),   # Gemini's "thought signature", sent back exactly as it came
            }
            for call in tool_calls
        ]
    return {
        "text": text,
        "tool_calls": tool_calls,
        "assistant_message": message,
        "usage": usage or {"prompt": 0, "completion": 0, "cached": 0},
    }


async def call_model(model, messages, tools):
    """Ask one model once. Returns make_reply(...). Raises ModelFailed if it can't answer right now.
    `await` lets the server answer other requests while we wait for the model."""
    try:
        response = await _client(model["provider"]).chat.completions.create(
            model=model["name"],
            messages=messages,
            tools=tools,
            reasoning_effort=REASONING_EFFORT,
            max_completion_tokens=MAX_OUTPUT_TOKENS,
        )
    except APIError as error:
        # Rate limited (429), too slow (timeout), provider trouble (5xx), or a broken tool call (400).
        # Log only the kind of error and its status code: never the request, which holds the key.
        status = getattr(error, "status_code", "")
        log.warning("model %s failed: %s %s", model["name"], type(error).__name__, status)
        raise ModelFailed(f"{type(error).__name__} {status}".strip()) from None

    message = response.choices[0].message
    tool_calls = [
        {
            "id": call.id,
            "name": call.function.name,
            "arguments": call.function.arguments or "{}",
            # Keep only Gemini's signature field; other providers may reject extra fields they don't know.
            "extra": {key: value for key, value in (call.model_extra or {}).items() if key == "extra_content"},
        }
        for call in (message.tool_calls or [])
        if call.type == "function"
    ]
    if not message.content and not tool_calls:
        raise ModelFailed("empty answer")   # for example, it used up MAX_OUTPUT_TOKENS while thinking
    return make_reply(message.content, tool_calls, _usage(response.usage))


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
