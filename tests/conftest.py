import http.client
import json
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def master_cv_text() -> str:
    return (ROOT / "data.example" / "master_resume.md").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _default_example_data(monkeypatch):
    """Ensure tests run cleanly in a fresh clone with NO `data/` directory present."""
    example = ROOT / "data.example"
    if not (ROOT / "data").exists():
        from src import config, discovery, evaluator, hunt, llm, outreach, pdf_engine, strengths, tailor

        monkeypatch.setattr(config, "DATA_DIR", example)
        monkeypatch.setattr(config, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(config, "RESUME_PATH", example / "master_resume.md")
        monkeypatch.setattr(config, "STRENGTHS_PATH", example / "strengths.yaml")
        monkeypatch.setattr(llm, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(discovery, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(evaluator, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(evaluator, "RESUME_PATH", example / "master_resume.md")
        monkeypatch.setattr(hunt, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(outreach, "RESUME_PATH", example / "master_resume.md")
        monkeypatch.setattr(pdf_engine, "DATA_DIR", example)
        monkeypatch.setattr(pdf_engine, "RESUME_PATH", example / "master_resume.md")
        monkeypatch.setattr(pdf_engine, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(strengths, "STRENGTHS_PATH", example / "strengths.yaml")
        monkeypatch.setattr(tailor, "PREFS_PATH", example / "preferences.yaml")
        monkeypatch.setattr(tailor, "RESUME_PATH", example / "master_resume.md")


class FakeLLM:
    """Routes llm_client.chat_json / chat_text calls to canned handlers chosen by a marker in the system prompt.

    A handler is a value, a list (consumed one call at a time, last one repeats) or a callable(system, user, kwargs).
    """

    MARKERS = {
        "analysis": "recruiter-side analyst",
        "evidence": "You map a job posting",
        "writer": ("You write cover letters", "Du schreibst Anschreiben"),
        "revise": ("You revise a cover letter", "Du überarbeitest"),
        "proofread": "Korrektor",
        "verify": "strict fact-checker for a cover letter",
        "select": "ATS resume strategist",
        "summary_retry": "write the profile summary of a resume",
        "rephrase": "lightly rephrase resume bullets",
        "check": "strict fact-checker for resume text",
        "evaluate": "CareerOS-style senior recruitment analyst",
    }

    def __init__(self):
        self.handlers: dict = {}
        self.calls: list[dict] = []

    def on(self, name: str, handler):
        self.handlers[name] = handler
        return self

    def _route(self, system: str, user: str, kw: dict):
        for name, markers in self.MARKERS.items():
            markers = (markers,) if isinstance(markers, str) else markers
            if any(m in system for m in markers):
                self.calls.append({"stage": name, "system": system, "user": user, **kw})
                h = self.handlers.get(name)
                if h is None:
                    raise AssertionError(f"no fake handler for stage '{name}'")
                if callable(h):
                    return h(system, user, kw)
                if isinstance(h, list):
                    return h.pop(0) if len(h) > 1 else h[0]
                return h
        raise AssertionError(f"unrouted LLM call: {system[:80]}")

    def chat_json(self, system, user, **kw):
        out = self._route(system, user, kw)
        return json.loads(out) if isinstance(out, str) else out

    def chat_text(self, system, user, **kw):
        return self._route(system, user, kw)

    def stages(self) -> list[str]:
        return [c["stage"] for c in self.calls]


@pytest.fixture
def llm_fake(monkeypatch):
    from src import llm
    fake = FakeLLM()
    monkeypatch.setattr(llm, "chat_json", fake.chat_json)
    monkeypatch.setattr(llm, "chat_text", fake.chat_text)
    monkeypatch.setattr(llm, "resolve_model", lambda task=None: "fake-model")
    return fake


@pytest.fixture
def temp_db(tmp_path):
    import src.db as db
    original = db.DB_PATH
    db.DB_PATH = tmp_path / "t.db"
    db.init_db()
    yield db
    db.DB_PATH = original


@pytest.fixture
def gui_env(tmp_path, monkeypatch):
    """A live GuiServer on a random port with a temp DB/output dir and a fake pipeline (no LLM)."""
    from src import db, gui, tailor

    original = db.DB_PATH
    db.DB_PATH = tmp_path / "gui.db"
    db.init_db()
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(tailor, "OUTPUT_DIR", out)
    seen = []

    def pipeline(payload, log):
        seen.append(payload)
        print("printed by a module")                       # captured into the run log
        log("step one")
        if payload.get("text", "").startswith("FAIL"):
            raise RuntimeError("boom")
        job_id = payload["job_id"] or db.insert_job("Cloud Engineer", "Muster GmbH", payload["text"], url=None)
        return {"job_id": job_id, "dealbreaker": False, "dealbreaker_reason": None, "score": 80, "grade": "B"}

    server = gui.GuiServer("127.0.0.1", 0, pipeline=pipeline, token="tok123")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        hdrs = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
        conn.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body, headers=hdrs)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, data

    yield SimpleEnv(call=call, out=out, seen=seen, server=server)
    server.shutdown()
    server.server_close()
    db.DB_PATH = original


class SimpleEnv:
    def __init__(self, **kw):
        self.__dict__.update(kw)
