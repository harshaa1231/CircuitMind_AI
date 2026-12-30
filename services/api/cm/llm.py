"""The only way any code calls a model (README rule 11; BACKEND_SPEC.md §1; MODELS.md §3).

call(task, parts, schema, model_key=…, run=…) → (validated pydantic object, meta)

* Provider adapter: `gemini` (google-genai SDK; PDF + image parts; structured output) or
  `openai_compat` (OpenRouter/Groq/Ollama; text and image parts only, never a PDF).
* Cache: content-addressed (cm.cache). A hit costs no network call and is counted in run.cache_hits.
* Budget: run.model_calls is capped at limits.max_calls_per_run → CallBudgetExceeded.
* Retries: 2 on 429/5xx (2 s, 8 s), then QuotaExceeded / ModelUnavailable. Invalid JSON → one retry → ModelOutputInvalid.
* Never logs prompts, responses, file bytes or keys. Keys come from the environment only.
"""
from __future__ import annotations

import base64
import json
import contextvars
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from cm import cache as cache_mod
from cm import config
from cm.errors import (UserKeyRejected, CacheMiss, CallBudgetExceeded, ModelOutputInvalid, ModelUnavailable, QuotaExceeded, RunCancelled,
                       quota_message)

Part = tuple[bytes, str] | str          # (bytes, mime) or text
# One short retry, then the next model in the chain. Measured 25 Nov 2026 on the public site: waiting out 503 'high
# demand' with (4, 15, 30) s per model cost ~50 s per overloaded model (260 s for one schematic); the chain has five
# models with separate capacity, so moving on is faster than waiting.
BACKOFF = (3,)


@dataclass
class RunAccount:
    """Per-run accounting (CONTRACTS.md §11 cost)."""
    max_calls: int = 12
    model_calls: int = 0
    cache_hits: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    log: list[dict] = field(default_factory=list)      # metadata only: task, model, cached, ms
    answered_by: dict = field(default_factory=dict)     # task → model id that produced the used answer
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)   # passes may run concurrently
    on_event: object = field(default=None, repr=False, compare=False)    # progress callback(dict), e.g. the CLI printer
    cancelled: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)   # Stop

    def event(self, **e) -> None:
        with self.lock:
            self.log.append(e)
        if callable(self.on_event):
            self.on_event(e)

    @classmethod
    def from_config(cls) -> "RunAccount":
        return cls(max_calls=config.models_config()["limits"]["max_calls_per_run"])


def inline_schema(model: type[BaseModel]) -> dict:
    """Pydantic JSON schema with $defs inlined (structured output is most reliable without $ref)."""
    s = model.model_json_schema()
    defs = s.pop("$defs", {})

    def walk(n):
        if isinstance(n, dict):
            if "$ref" in n:
                return walk(defs[n["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in n.items() if k != "title"}
        if isinstance(n, list):
            return [walk(x) for x in n]
        return n
    return walk(s)


# A visitor's own Anthropic key ("sk-ant-…") runs every model step on Claude: Haiku 5.5 (cheapest), Sonnet 5.5 if Haiku
# fails. Measured 25 Nov 2026: Haiku 5.5 read an unseen 10-page datasheet (16 registers, 3 rules) for $0.011.
# Owner's decision (25 Nov 2026): Claude-key runs use Sonnet 5.5 only (Haiku 5.5 read a dense board poorly)
CLAUDE_CHAIN = [{"provider": "anthropic", "model_id": "claude-sonnet-5-5"}]


def user_is_claude() -> bool:
    k = USER_GEMINI_KEY.get()
    return bool(k and k.startswith("sk-ant-"))


# a step that must run on one specific chain (e.g. the Sonnet re-read after a weak Haiku reading)
FORCE_MODELS: contextvars.ContextVar[list | None] = contextvars.ContextVar("force_models", default=None)


def _models_for(model_key: str) -> list[dict]:
    forced_chain = FORCE_MODELS.get()
    if forced_chain:
        return forced_chain
    if user_is_claude():
        return CLAUDE_CHAIN
    forced = os.environ.get("CM_SCHEMATIC_MODEL")
    if forced and model_key in ("schematic", "datasheet"):
        return [{"provider": "gemini", "model_id": forced}]      # clean single-model evaluation: no fallback
    if os.environ.get("CM_ITERATE") == "1" and model_key in ("schematic", "datasheet"):
        model_key = "text"                      # iterate on Flash-Lite; Flash only for confirmation runs
    m = config.models_config()["models"][model_key]
    chain = m if isinstance(m, list) else [m]
    if USER_GEMINI_KEY.get():                    # a visitor's own Gemini key: only that provider, never shared keys
        chain = [c for c in chain if c["provider"] == "gemini"]
    return chain


class _Transient(Exception):
    def __init__(self, status: int):
        self.status = status


def _is_network_error(e: Exception) -> bool:
    names = {c.__name__ for c in type(e).__mro__}
    return bool(names & {"RemoteProtocolError", "ConnectError", "ReadError", "WriteError", "ReadTimeout", "ConnectTimeout",
                         "PoolTimeout", "TimeoutException", "NetworkError", "TransportError", "ConnectionError", "TimeoutError"})


# A visitor's own Gemini key for THIS run only (X-User-Gemini-Key; SECURITY.md §4.3). Held in a context variable set
# per request / per job, never stored, cached, logged or put in a cache key. None → the server's key.
USER_GEMINI_KEY: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_gemini_key", default=None)
# Google issues more than one key format ("AIza…", and newer "AQ.…" keys): any plausible key shape is accepted and
# Google itself decides; a refused key → USER_KEY_REJECTED
USER_KEY_RX = re.compile(r"^[A-Za-z0-9_\-.]{20,200}$")


def _gemini(spec: dict, system: str, parts: list[Part], schema: dict, max_tokens: int) -> tuple[str, dict]:
    from google import genai
    from google.genai import errors, types
    user = None if user_is_claude() else USER_GEMINI_KEY.get()
    key = user or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ModelUnavailable("GEMINI_API_KEY is not configured on this server")
    client = genai.Client(api_key=key)
    contents = [types.Part.from_bytes(data=p[0], mime_type=p[1]) if isinstance(p, tuple) else p for p in parts]
    mr = config.models_config().get("media_resolution")
    cfg = types.GenerateContentConfig(system_instruction=system, temperature=0, max_output_tokens=max_tokens,
                                      response_mime_type="application/json", response_json_schema=schema,
                                      media_resolution=getattr(types.MediaResolution, mr) if mr else None)
    try:
        r = client.models.generate_content(model=spec["model_id"], contents=contents, config=cfg)
    except errors.APIError as e:
        if e.code == 429 or (e.code or 0) >= 500:
            raise _Transient(e.code) from None
        if user and (e.code in (401, 403) or (e.code == 400 and "API key" in str(e))):
            raise UserKeyRejected("Google refused the API key you entered (it may be wrong, revoked, or not enabled "
                                  "for the Gemini API). Check it, or clear it to use the shared free key.") from None
        raise ModelUnavailable(f"model request rejected ({e.code})") from None
    except Exception as e:                    # dropped connection / timeout in the SDK's HTTP layer (measured 24 Nov:
        if _is_network_error(e):              # "Server disconnected without sending a response") → retry like a 503
            raise _Transient(599) from None
        raise
    u = r.usage_metadata
    return r.text or "", {"tokens_in": getattr(u, "prompt_token_count", 0) or 0,
                          "tokens_out": getattr(u, "candidates_token_count", 0) or 0}


def _openai_compat(spec: dict, system: str, parts: list[Part], schema: dict, max_tokens: int) -> tuple[str, dict]:
    import httpx
    key = os.environ.get(spec.get("key_env", ""), "")
    if not key:
        raise ModelUnavailable(f"{spec.get('key_env')} is not configured")
    content: list[dict] = []
    for p in parts:
        if isinstance(p, str):
            content.append({"type": "text", "text": p})
        elif p[1] in ("image/png", "image/jpeg"):
            content.append({"type": "image_url", "image_url": {"url": f"data:{p[1]};base64,{base64.b64encode(p[0]).decode()}"}})
        else:   # never rasterize a PDF ourselves (README rule 1)
            raise ModelUnavailable(f"provider {spec['model_id']} cannot take {p[1]} input")
    body = {"model": spec["model_id"], "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system + "\nReply with JSON only, matching this schema: "
                          + json.dumps(schema)}, {"role": "user", "content": content}],
            "response_format": {"type": "json_object"}}
    try:
        r = httpx.post(spec["base_url"].rstrip("/") + "/chat/completions", json=body, timeout=120,
                       headers={"Authorization": f"Bearer {key}"})
    except httpx.TransportError:
        raise _Transient(599) from None
    if r.status_code == 429 or r.status_code >= 500:
        raise _Transient(r.status_code)
    if r.status_code >= 400:
        raise ModelUnavailable(f"model request rejected ({r.status_code})")
    j = r.json()
    u = j.get("usage", {})
    return j["choices"][0]["message"]["content"], {"tokens_in": u.get("prompt_tokens", 0), "tokens_out": u.get("completion_tokens", 0)}


# ---- Claude (Anthropic API, official SDK): reads PDFs and images natively (a VLM given the file; no OCR in our code) ----
_CLAUDE_DROP = {"minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minItems", "maxItems", "uniqueItems", "default", "pattern", "title"}


def _claude_schema(n):
    """Our JSON schema → what Claude's structured outputs accept: every object closed (additionalProperties: false,
    every property listed in required, optional ones already allow null via anyOf) and no length/number limits
    (pydantic re-checks those on the answer)."""
    if isinstance(n, dict):
        out = {k: ({f: _claude_schema(sub) for f, sub in v.items()} if k == "properties" else _claude_schema(v))
               for k, v in n.items() if k not in _CLAUDE_DROP}
        if out.get("type") == "object" or "properties" in out:
            out["additionalProperties"] = False
            out["required"] = list(out.get("properties", {}))
        return out
    if isinstance(n, list):
        return [_claude_schema(x) for x in n]
    return n


def _anthropic(spec: dict, system: str, parts: list[Part], schema: dict, max_tokens: int) -> tuple[str, dict]:
    import anthropic
    user = USER_GEMINI_KEY.get() if user_is_claude() else None
    key = user or os.environ.get(spec.get("key_env") or "ANTHROPIC_API_KEY")
    if not key:
        raise ModelUnavailable("ANTHROPIC_API_KEY is not configured on this server")
    client = anthropic.Anthropic(api_key=key, max_retries=0)       # retries and fallback are ours (llm.call)
    content = []
    for p in parts:                                                  # files first, then the instructions
        if isinstance(p, tuple):
            data = base64.standard_b64encode(p[0]).decode()
            kind = "document" if p[1] == "application/pdf" else "image"
            content.append({"type": kind, "source": {"type": "base64", "media_type": p[1], "data": data}})
    content += [{"type": "text", "text": p} for p in parts if isinstance(p, str)]
    try:
        with client.messages.stream(model=spec["model_id"], max_tokens=min(max_tokens, 32000), system=system or None,
                                    messages=[{"role": "user", "content": content}],
                                    output_config={"format": {"type": "json_schema", "schema": _claude_schema(schema)}}) as st:
            msg = st.get_final_message()
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        if user:
            raise UserKeyRejected("Anthropic refused the API key you entered (wrong, revoked, or no credit). Check it, or "
                                  "clear it to use the shared free key.") from None
        raise ModelUnavailable("the Anthropic API key was refused") from None
    except anthropic.RateLimitError:
        raise _Transient(429) from None
    except anthropic.APIStatusError as e:
        if e.status_code >= 500:
            raise _Transient(e.status_code) from None
        raise ModelUnavailable(f"model request rejected ({e.status_code}: {str(e.message)[:120]})") from None
    except anthropic.APIConnectionError:
        raise _Transient(599) from None
    if msg.stop_reason == "refusal":
        return "", {}
    text = next((b.text for b in msg.content if b.type == "text"), "")
    u = msg.usage
    return text, {"tokens_in": u.input_tokens or 0, "tokens_out": u.output_tokens or 0}


BACKENDS: dict[str, Callable] = {"gemini": _gemini, "openai_compat": _openai_compat, "anthropic": _anthropic}
SLEEP = time.sleep          # patched in tests


def call(task: str, parts: list[Part], schema: type[BaseModel], *, model_key: str, run: RunAccount,
         system: str = "", cache: cache_mod.Cache | None = None, use_cache: bool = True,
         cache_only: bool = False) -> tuple[BaseModel, dict]:
    """cache_only=True: never call a model; a miss raises CacheMiss (the API uses this for keyless demo requests)."""
    cfg = config.models_config()
    pv = cfg["prompt_versions"].get(task.split(":")[0], "v0")
    js = inline_schema(schema)
    cache = cache or cache_mod.Cache()
    lim = cfg["limits"]
    max_tokens = lim.get("max_output_tokens_vision", lim["max_output_tokens"]) if model_key in ("schematic", "datasheet") \
        else lim["max_output_tokens"]
    last_err: Exception | None = None
    statuses: set[int] = set()
    chain = _models_for(model_key)
    for n, spec in enumerate(chain, 1):
        if run.cancelled.is_set():
            raise RunCancelled("stopped by the person running it")
        if spec.get("key_env") and not os.environ.get(spec["key_env"]):
            continue                                   # optional fallback without a key: skip, don't fail
        if spec["provider"] == "openai_compat" and any(isinstance(p, tuple) and p[1] == "application/pdf" for p in parts):
            continue                                   # image-only providers never get a PDF (we never rasterize)
        k = cache_mod.key(task, pv, spec["model_id"], js, [system, *parts])
        if use_cache:
            hit = cache.get(k)
            if hit is not None:
                if cache.write_dir is not None and not (cache.write_dir / f"{k}.json").exists():
                    cache.put(k, hit)              # `cm demo-cache`: promote a local hit into the committed demo cache
                with run.lock:
                    run.cache_hits += 1
                run.event(task=task, model=spec["model_id"], cached=True, ms=0, n=n, of=len(chain))
                run.answered_by[task] = spec["model_id"]
                return schema.model_validate(hit["response"]), {"model": spec["model_id"], "cached": True, "key": k}
        if cache_only:
            continue
        for attempt_json in range(2):                       # invalid JSON → one retry
            text, usage = None, {}
            for i in range(len(BACKOFF) + 1):               # 429/5xx → 2 retries
                if run.cancelled.is_set():
                    raise RunCancelled("stopped by the person running it")
                run.event(task=task, model=spec["model_id"], phase="trying", n=n, of=len(chain), attempt=i + 1)
                with run.lock:
                    if run.model_calls >= run.max_calls:
                        raise CallBudgetExceeded(f"more than {run.max_calls} model calls in one run")
                t0 = time.monotonic()
                try:
                    text, usage = BACKENDS[spec["provider"]](spec, system, parts, js, max_tokens)
                    with run.lock:
                        run.model_calls += 1      # a response came back (valid or not); 429/503 refusals don't count
                    run.event(task=task, model=spec["model_id"], status=200, cached=False, ms=int((time.monotonic() - t0) * 1000), n=n, of=len(chain))
                    break
                except _Transient as e:
                    last_err = e
                    statuses.add(e.status)
                    run.event(task=task, model=spec["model_id"], status=e.status, ms=int((time.monotonic() - t0) * 1000), n=n, of=len(chain))
                    if e.status == 429:
                        break                     # quota for THIS model is used up: go to the next model now
                    if i < len(BACKOFF):
                        SLEEP(BACKOFF[i])
                except ModelUnavailable as e:
                    # this model rejected the request (e.g. 400: an option it doesn't support): try the next model
                    last_err = e
                    run.event(task=task, model=spec["model_id"], status="rejected", ms=int((time.monotonic() - t0) * 1000))
                    break
            if text is None:
                break                                        # try the next provider in the list
            with run.lock:
                run.tokens_in += usage.get("tokens_in", 0)
                run.tokens_out += usage.get("tokens_out", 0)
            try:
                obj = schema.model_validate(json.loads(text))
            except (json.JSONDecodeError, ValidationError) as e:
                last_err = e
                run.event(task=task, model=spec["model_id"], invalid=type(e).__name__, chars=len(text))
                continue
            if use_cache:
                cache.put(k, {"task": task, "prompt_version": pv, "model": spec["model_id"],
                              "response": obj.model_dump(mode="json")})
            run.answered_by[task] = spec["model_id"]
            return obj, {"model": spec["model_id"], "cached": False, "key": k}
        else:
            raise ModelOutputInvalid(f"the model returned output that does not match the {task} schema twice")
    if cache_only:
        raise CacheMiss("no saved model answer for this, and a live model call isn't allowed for this request")
    if statuses and statuses <= {429}:            # every model in the chain said "daily quota used up"
        raise QuotaExceeded(quota_message())
    status = last_err.status if isinstance(last_err, _Transient) else None
    raise ModelUnavailable(f"the model service is unavailable (last status {status}); demo boards still work from cache")
