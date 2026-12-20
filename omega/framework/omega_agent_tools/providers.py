"""Explicit chat-only API adapters; never pretend to replace an agent's tools."""
from __future__ import annotations
import json
import os
import re
import time
import urllib.error
from urllib.parse import urlsplit
import urllib.request
from dataclasses import dataclass

@dataclass(frozen=True)
class Provider:
    url: str
    key_env: str | None
    default_model: str | None
    policy: str

PROVIDERS = {
    "custom": Provider("{ZENITH_BASE_URL}/chat/completions", "ZENITH_API_KEY", None, "account-dependent"),
    "openrouter": Provider("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY", "openrouter/free", "free-model"),
    "gemini": Provider("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY", None, "account-dependent"),
    "groq": Provider("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY", None, "account-dependent"),
    "cerebras": Provider("https://api.cerebras.ai/v1/chat/completions", "CEREBRAS_API_KEY", None, "account-dependent"),
    "cloudflare": Provider("https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions", "CLOUDFLARE_API_TOKEN", None, "account-dependent"),
    "ollama": Provider("http://127.0.0.1:11434/v1/chat/completions", None, None, "local"),
    "lmstudio": Provider("http://127.0.0.1:1234/v1/chat/completions", "LM_STUDIO_API_KEY", None, "local"),
}

class ProviderError(ValueError):
    pass

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def configured():
    name = os.getenv("ZENITH_PROVIDER") or ("custom" if "ZENITH_BASE_URL" in os.environ else None)
    if name and name not in PROVIDERS:
        raise ProviderError("Unknown ZENITH_PROVIDER")
    return name


def _custom_url():
    raw = os.getenv("ZENITH_BASE_URL", "")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ProviderError("Invalid ZENITH_BASE_URL") from None
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parts.hostname or parts.username is not None or port == 0
            or not raw.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in raw)
            or any(c in raw for c in "?#\\") or "%" in parts.netloc
            or (parts.scheme != "https" and not (local and parts.scheme == "http"))):
        raise ProviderError("Set ZENITH_BASE_URL to an HTTPS API base or loopback HTTP URL without credentials, query or fragment")
    base = raw.rstrip("/")
    return (base if base.endswith("/chat/completions") else base + "/chat/completions"), local


def request_for(name, payload):
    spec = PROVIDERS[name]
    url, local = _custom_url() if name == "custom" else (endpoint(name), spec.policy == "local")
    token = os.getenv(spec.key_env) if spec.key_env else None
    if not local and not token:
        raise ProviderError(f"Set {spec.key_env}; no credential value is logged")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        if not re.fullmatch(r"[!-~]+", token):
            raise ProviderError(f"Invalid {spec.key_env}")
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(body) > 240000:
        raise ProviderError("Request context limit exceeded")
    return urllib.request.Request(url, body, headers, method="POST")


def model_for(name, model, allow_billable=False):
    if name not in PROVIDERS:
        raise ProviderError("Unknown API")
    spec = PROVIDERS[name]
    local = name == "custom" and _custom_url()[1]
    if not model and (name == "custom" or name == configured()):
        model = os.getenv("ZENITH_MODEL")
    model = model or spec.default_model
    if not model or not re.fullmatch(r"(?:@cf/[A-Za-z0-9][A-Za-z0-9_./-]{0,194}|[A-Za-z0-9][A-Za-z0-9_./:@#-]{0,199})", model):
        raise ProviderError("Select a valid model explicitly")
    if name == "cloudflare" and not re.fullmatch(r"@cf/[A-Za-z0-9][A-Za-z0-9_./-]{0,194}", model):
        raise ProviderError("Choose an explicit Workers AI @cf/ model; third-party unified billing is not supported")
    if name == "openrouter" and model != "openrouter/free" and not model.endswith(":free") and not allow_billable:
        raise ProviderError("Only explicit free OpenRouter models accepted without --allow-billable")
    if spec.policy == "account-dependent" and not local and not allow_billable:
        raise ProviderError("Free quota/account billing cannot be verified; use --allow-billable after checking your plan")
    if (local or spec.policy == "local") and model.lower().endswith(":cloud"):
        raise ProviderError("Cloud model is not supported through the local adapter")
    return model

def endpoint(name, *, required=True):
    spec=PROVIDERS[name]
    if name=="custom":return _custom_url()[0]
    if name!="cloudflare":return spec.url
    account=os.environ.get("CLOUDFLARE_ACCOUNT_ID","")
    if not re.fullmatch(r"[0-9a-fA-F]{32}",account):
        if not required:return spec.url
        raise ProviderError("Set CLOUDFLARE_ACCOUNT_ID to the 32-character account ID")
    return spec.url.format(account_id=account)

def catalog():
    entries = {name: {"policy": spec.policy, "default_model": spec.default_model,
                   "credential_configured": bool(os.environ.get(spec.key_env)) if spec.key_env else None,
                   "endpoint": spec.url,**({"account_id_configured":bool(re.fullmatch(r"[0-9a-fA-F]{32}",os.environ.get("CLOUDFLARE_ACCOUNT_ID","")))} if name=="cloudflare" else {})} for name, spec in PROVIDERS.items()}

    try:
        _, local = _custom_url()
    except ProviderError:
        entries["custom"]["base_configured"] = False
    else:
        entries["custom"]["base_configured"] = True
        if local:
            entries["custom"]["policy"] = "local"
    return entries


def query(name, model, task, *, timeout=90, max_tokens=1024, allow_billable=False, opener=None):
    model = model_for(name, model, allow_billable)
    if not task.strip() or len(task.encode("utf-8")) > 24000 or not 1 <= timeout <= 600 or not 1 <= max_tokens <= 8192:
        raise ProviderError("Invalid prompt, timeout, or token ceiling")
    req = request_for(name, {"model":model, "messages":[
        {"role":"system","content":"You are a chat-only advisory assistant. You have no workspace tools; identify missing information and do not claim you executed changes."},
        {"role":"user","content":task}], "max_tokens":max_tokens, "stream":False})
    # No redirects; avoid routing local requests/credentials through environment proxies.
    opener = opener or urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))
    start = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ProviderError("API response too large")
        result = json.loads(data)
        choice = result["choices"][0]
        text = choice["message"]["content"]
        if choice.get("finish_reason") == "length":
            raise ProviderError("API response reached token ceiling")
        if not isinstance(text,str) or not text.strip():
            raise ProviderError("API returned no text")
        actual = result.get("model")
        usage = result.get("usage")
        usage = {k:v for k,v in usage.items() if k in {"prompt_tokens","completion_tokens","total_tokens"} and type(v) is int and v >= 0} if isinstance(usage,dict) else {}
        return {"provider": name, "requested_model":model, "returned_model":actual if isinstance(actual,str) else None,
                "output":text, "usage":usage, "elapsed_ms":round((time.monotonic()-start)*1000),
                "capability":"advice-only"}
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"API HTTP {exc.code}; no automatic retry or provider switch") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError("API connection failed or timed out; outcome may be unknown; no automatic retry") from None
    except (KeyError, IndexError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
        raise ProviderError("Unexpected API result envelope") from None


def opencode_config(name,model=None,allow_billable=False):
    """Generate a reviewable OpenCode V2 custom provider fragment, not an install."""
    model=model_for(name,model,allow_billable);spec=PROVIDERS[name]
    alias="omega-"+name
    provider={"name":"OMEGA "+name,"package":"@opencode/ai/providers/openai-compatible",
              "settings":{"baseURL":endpoint(name).removesuffix("/chat/completions")},
              "models":{"selected":{"name":model,"modelID":model}}}
    if spec.key_env:provider["env"]=[spec.key_env]
    return {"$schema":"https://opencode.ai/config.json","model":alias+"/selected",
            "providers":{alias:provider}}
