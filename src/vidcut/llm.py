"""Asking a local model through Ollama's HTTP API.

The prompt carries someone's transcript, so the request must stay on this machine. Only a
loopback address is accepted, even from OLLAMA_HOST; proxy settings are ignored (urllib would
otherwise send the request through HTTP_PROXY); redirects aren't followed; and the reply has a
size cap and a time limit. The answer is held to a JSON schema and checked again by suggest.parse.
"""

import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Mapping
from urllib.parse import urlsplit

from vidcut.suggest import SuggestError

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "phi4-mini"
TIMEOUT = 900.0  # seconds; a long talk on a CPU takes minutes
MAX_REPLY = 1024 * 1024  # bytes of Ollama's reply, which wraps the answer
MODEL_NAME = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,80}$")

_LINE = {"type": "integer", "minimum": 0}
_TEXT = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {
        "chapters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"line": _LINE, "title": _TEXT},
                "required": ["line", "title"],
                "additionalProperties": False,
            },
        },
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"first": _LINE, "last": _LINE, "title": _TEXT, "reason": _TEXT},
                "required": ["first", "last", "title", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["chapters", "clips"],
    "additionalProperties": False,
}


def host(env: Mapping[str, str] = os.environ) -> str:
    """Ollama's address from OLLAMA_HOST, refused unless it's this machine."""
    raw = env.get("OLLAMA_HOST", "").strip() or DEFAULT_HOST
    if "://" not in raw:
        raw = "http://" + raw
    refuse = SuggestError(
        f"OLLAMA_HOST={raw!r}: vidcut only talks to Ollama on this machine "
        "(http://127.0.0.1, localhost or ::1), because the prompt holds the transcript"
    )
    try:
        u = urlsplit(raw)
        port = u.port or 11434
    except ValueError as e:
        raise refuse from e
    if u.scheme != "http" or u.username or u.password or u.path not in ("", "/"):
        raise refuse
    if u.query or u.fragment or not u.hostname:
        raise refuse
    name = u.hostname
    if name == "localhost":
        return f"http://127.0.0.1:{port}"  # no name lookup to trust
    try:
        ip = ipaddress.ip_address(name)
    except ValueError as e:
        raise refuse from e
    if ip.is_unspecified:  # 0.0.0.0 is how the server is told to listen everywhere
        return f"http://127.0.0.1:{port}"
    if not ip.is_loopback:
        raise refuse
    return f"http://[{ip}]:{port}" if ip.version == 6 else f"http://{ip}:{port}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises HTTPError for the 3xx


def _opener() -> urllib.request.OpenerDirector:
    # built per request: urllib's default proxy handler reads HTTP_PROXY when it's made
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def context_size(prompt: str) -> int:
    """Ollama's default context is a few thousand tokens and it cuts longer prompts silently."""
    need = len(prompt) // 3 + 2048  # about 3 characters a token, plus room for the answer
    return min(max(4096, -(-need // 2048) * 2048), 65536)


def ask(
    prompt: str,
    model: str = DEFAULT_MODEL,
    timeout: float = TIMEOUT,
    env: Mapping[str, str] = os.environ,
) -> str:
    if not MODEL_NAME.match(model):
        raise SuggestError(f"model name {model!r} isn't one Ollama uses")
    base = host(env)
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": SCHEMA,
        "options": {"temperature": 0, "num_ctx": context_size(prompt)},
    }
    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _opener().open(req, timeout=timeout) as r:
            raw = r.read(MAX_REPLY + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise SuggestError(f"Ollama has no model {model!r}; run: ollama pull {model}") from e
        raise SuggestError(f"Ollama at {base} answered HTTP {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SuggestError(
            f"can't reach Ollama at {base} ({reason}). Install it from ollama.com, start it, "
            f"then run: ollama pull {model}"
        ) from e
    if len(raw) > MAX_REPLY:
        raise SuggestError(f"Ollama's reply is larger than {MAX_REPLY} bytes")
    try:
        content = json.loads(raw)["message"]["content"]
    except (ValueError, KeyError, TypeError) as e:
        raise SuggestError("Ollama's reply isn't the chat format vidcut expects") from e
    if not isinstance(content, str):
        raise SuggestError("Ollama's reply isn't the chat format vidcut expects")
    return content
