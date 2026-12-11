import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from vidcut import llm
from vidcut.suggest import SuggestError


class Fake:
    """A stand-in HTTP server on a free local port that records what it was sent."""

    def __init__(self, reply=None, status=200, headers=None, delay=0.0, raw=None):
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                fake.requests.append({"path": self.path, "body": body, "line": self.requestline})
                time.sleep(delay)
                data = raw if raw is not None else json.dumps(reply or {}).encode()
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_GET = do_CONNECT = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def env(self):
        return {"OLLAMA_HOST": f"127.0.0.1:{self.port}"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve():
    started = []

    def start(**kw):
        f = Fake(**kw)
        started.append(f)
        return f

    yield start
    for f in started:
        f.close()


def chat(content: str) -> dict:
    return {"model": "phi4-mini", "message": {"role": "assistant", "content": content}}


@pytest.mark.parametrize(
    ("value", "base"),
    [
        ("", "http://127.0.0.1:11434"),
        ("127.0.0.1", "http://127.0.0.1:11434"),
        ("127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("http://localhost:11434/", "http://127.0.0.1:11434"),
        ("127.5.5.5:1", "http://127.5.5.5:1"),
        ("[::1]:11434", "http://[::1]:11434"),
        ("0.0.0.0", "http://127.0.0.1:11434"),
    ],
)
def test_ollama_host_on_this_machine(value, base):
    assert llm.host({"OLLAMA_HOST": value}) == base


@pytest.mark.parametrize(
    "value",
    [
        "example.com",
        "ollama.internal:11434",
        "10.0.0.5",
        "192.168.1.20:11434",
        "8.8.8.8",
        "[2001:db8::1]:11434",
        "https://127.0.0.1:11434",
        "http://user:pw@127.0.0.1:11434",
        "http://127.0.0.1:11434/proxy?to=evil",
        "127.0.0.1:99999",
        "file:///etc/passwd",
        "127.0.0.1.nip.io",
    ],
)
def test_ollama_host_elsewhere_is_refused(value):
    with pytest.raises(SuggestError, match="only talks to Ollama on this machine"):
        llm.host({"OLLAMA_HOST": value})


def test_ask_sends_the_prompt_schema_and_settings(serve):
    f = serve(reply=chat('{"chapters": [], "clips": []}'))
    prompt = "x" * 30_000
    assert llm.ask(prompt, env=f.env) == '{"chapters": [], "clips": []}'
    (req,) = f.requests
    assert req["path"] == "/api/chat"
    sent = json.loads(req["body"])
    assert sent["model"] == "phi4-mini" and sent["stream"] is False
    assert sent["messages"] == [{"role": "user", "content": prompt}]
    assert sent["format"] == llm.SCHEMA
    assert sent["options"]["temperature"] == 0
    assert sent["options"]["num_ctx"] >= 30_000 // 3 + 2048


def test_context_size_grows_with_the_prompt_within_limits():
    assert llm.context_size("") == 4096
    assert llm.context_size("x" * 60_000) == 22528
    assert llm.context_size("x" * 10**7) == 65536


def test_proxy_settings_are_ignored(serve, monkeypatch):
    proxy = serve(reply=chat("from the proxy"))
    f = serve(reply=chat("from ollama"))
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.port}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert llm.ask("hi", env=f.env) == "from ollama"
    assert proxy.requests == []


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirects_are_not_followed(serve, code):
    # urllib follows 301-303 for a POST (as a GET) unless told not to
    elsewhere = serve(reply=chat("redirected"))
    f = serve(status=code, headers={"Location": f"http://127.0.0.1:{elsewhere.port}/api/chat"})
    with pytest.raises(SuggestError, match=f"HTTP {code}"):
        llm.ask("hi", env=f.env)
    assert elsewhere.requests == []


def test_missing_model_says_how_to_pull_it(serve):
    f = serve(status=404, reply={"error": "model 'phi4-mini' not found"})
    with pytest.raises(SuggestError, match="ollama pull phi4-mini"):
        llm.ask("hi", env=f.env)


def test_ollama_not_running_is_one_clear_message(serve):
    f = serve()
    env = f.env
    f.close()  # nothing listens there now
    with pytest.raises(SuggestError, match="can't reach Ollama at http://127.0.0.1"):
        llm.ask("hi", env=env, timeout=5)


def test_a_slow_reply_times_out(serve):
    f = serve(reply=chat("late"), delay=2.0)
    with pytest.raises(SuggestError, match="can't reach Ollama"):
        llm.ask("hi", env=f.env, timeout=0.5)


@pytest.mark.parametrize(
    "raw",
    [b"not json", b"[]", b'{"message": null}', b'{"message": {"content": 5}}', b'{"done": true}'],
)
def test_a_reply_in_the_wrong_format_is_refused(serve, raw):
    f = serve(raw=raw)
    with pytest.raises(SuggestError, match="chat format"):
        llm.ask("hi", env=f.env)


def test_an_oversized_reply_is_refused(serve, monkeypatch):
    monkeypatch.setattr(llm, "MAX_REPLY", 100)
    f = serve(reply=chat("x" * 500))
    with pytest.raises(SuggestError, match="larger than 100 bytes"):
        llm.ask("hi", env=f.env)


@pytest.mark.parametrize("name", ["", "Phi4", "phi4 mini", "../x", "a" * 90, "-rf"])
def test_odd_model_names_are_refused_before_sending(serve, name):
    f = serve(reply=chat("{}"))
    with pytest.raises(SuggestError, match="isn't one Ollama uses"):
        llm.ask("hi", model=name, env=f.env)
    assert f.requests == []
