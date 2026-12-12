"""Background job execution queue and pipeline runners for the local Web GUI."""

from __future__ import annotations

import contextlib
import queue
import re
import secrets
import threading
import time

from src import db, delete_job, discovery, llm, tailor
from src.llm.core import load_prefs

LOCAL_TASKS = ("evaluation", "tailoring", "analysis")
PROVIDER_LABELS = {
    "llamacpp": "llama.cpp · local",
    "strata": "Strata · local",
    "vertex": "Vertex AI · Google Cloud",
    "openrouter": "OpenRouter · cloud",
}


def provider_label(name: str) -> str:
    """Display label for a provider, including its configured model when set."""
    model = ""
    with contextlib.suppress(Exception):
        block = load_prefs().get("llm", {}).get(name) or {}
        model = block.get("model") or next(iter((block.get("models") or {}).values()), "")
    base = PROVIDER_LABELS.get(name, name)
    return f"{model} · {base}" if model else base


def default_pipeline(payload: dict, log) -> dict:
    """Run evaluation & tailoring with the provider/model chosen for this run."""
    provider = payload.get("provider") or None
    model = payload.get("model") or None
    if provider:
        log(f"Provider for this run: {provider_label(provider)} (all steps).")
    if model:
        log(f"Model for this run: {model}.")
    with llm.provider_override(provider), llm.model_override(model):
        return _run_pipeline(payload, log)


def run_board_search(payload: dict, log) -> dict:
    """Discover new jobs from configured boards and return newly added rows."""
    result = discovery.run_discovery(
        sources=payload["sources"],
        query=payload["query"],
        location=payload["location"],
        limit=payload["limit"],
        log=log,
    )
    jobs = []
    for jid in result["new_ids"]:
        row = db.get_job(jid)
        if not row:
            continue
        jobs.append({
            "id": row["id"],
            "title": row["title"],
            "company": row["company"],
            "location": row["location"] or "",
            "url": row["url"] or "",
            "source": row["source"] or "",
            "status": row["status"],
        })
    stats = {
        name: {
            "found": st.found,
            "filtered": st.filtered,
            "duplicates": st.duplicates,
            "new": st.new,
            "errors": st.errors,
        }
        for name, st in result["stats"].items()
    }
    return {"kind": "search", "total": result["total"], "stats": stats, "jobs": jobs}


def _run_pipeline(payload: dict, log) -> dict:
    from src import paste
    from src.normalize import title_has_url

    job_id, reevaluate = payload.get("job_id"), False
    imported_title = None
    from_link = False
    if job_id is None:
        r = paste.import_pasted(
            payload["text"],
            payload.get("title") or None,
            payload.get("company") or None,
            payload.get("url") or None,
            payload.get("location") or None,
        )
        job_id = r["id"]
        from_link = bool(r.get("from_link"))
        log(f"{'Imported' if r['new'] else 'Already tracked'}: {r['title']} @ {r['company']} (job #{job_id})")
        if r["ambiguous_links"] and db.get_job_links(job_id):
            log("Multiple links found in the posting; enter the job link explicitly to use it.")
        reevaluate = r["new"] or db.get_job(job_id)["fit_score"] is None
        if not r["new"] and r["title"] != "Unknown Role":
            imported_title = r["title"]
    job = db.get_job(job_id)
    provided = payload.get("provided") or set()
    requested_title = payload.get("title") or (imported_title if title_has_url(job["title"]) else None)
    if requested_title and title_has_url(requested_title):
        raise ValueError("The job title cannot contain a URL; enter the role title.")
    if title_has_url(job["title"]):
        requested_title = requested_title or paste.recover_posting_title(job["raw_text"])
        if not requested_title:
            raise ValueError("The saved job title is a URL. Enter the job title before regenerating.")
    edit_keys = provided & {"company", "location", "text", "cv_hints", "letter_hints"}
    if payload.get("job_id") is not None and (requested_title or edit_keys):
        res = db.update_job_fields(
            job_id,
            title=requested_title or None,
            company=payload["company"] if "company" in provided and payload["company"] else None,
            location=payload["location"] if "location" in provided else None,
            raw_text=payload["text"] if "text" in provided and payload["text"] else None,
            cv_hints=payload["cv_hints"] if "cv_hints" in provided else None,
            letter_hints=payload["letter_hints"] if "letter_hints" in provided else None,
        )
        if res["content_changed"]:
            log("Updated job details. The job will be re-evaluated.")
            reevaluate = True
    elif requested_title and db.update_job_title(job_id, requested_title):
        log("Corrected the job title. Existing documents need regeneration and the job will be re-evaluated.")
        reevaluate = True
    enriched = paste.enrich_job(job_id, None if from_link else (payload.get("url") or None), log=log)
    reevaluate = reevaluate or enriched
    with llm.local_server_session():
        if not llm.ensure_local_server(LOCAL_TASKS, log=log):
            raise RuntimeError("The local LLM server is not reachable or a configured model is missing.")
        result = paste.process_job(
            job_id,
            log=log,
            hints={"cv": payload.get("cv_hints"), "letter": payload.get("letter_hints")},
            make_resume=payload["make_resume"],
            make_letter=payload["make_letter"],
            ignore_dealbreaker=payload["ignore_dealbreaker"],
            reevaluate=reevaluate or payload.get("reevaluate", False),
            force_stale_reeval=False,
        )
    if result.get("error"):
        raise RuntimeError(f"evaluation failed: {result['error']}")
    return {
        "job_id": job_id,
        "dealbreaker": result["dealbreaker"],
        "dealbreaker_reason": result["dealbreaker_reason"],
        "score": result["score"],
        "grade": result["grade"],
    }


class _LineWriter:
    """File-like object that forwards printed lines into a run log."""

    def __init__(self, log):
        self.log, self.buf = log, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.log(line.rstrip())
        return len(s)

    def flush(self):
        pass


class RunManager:
    """Serializes background pipeline/search/apply runs on one worker thread."""

    def __init__(self, pipeline=default_pipeline, search_runner=None):
        self.pipeline = pipeline
        self.search_runner = search_runner or run_board_search
        self.runs: dict[str, dict] = {}
        self.queue: queue.Queue[str] = queue.Queue()
        self.lock = threading.Lock()
        self.worker_id: int | None = None
        threading.Thread(target=self._work, daemon=True).start()

    def submit(self, payload: dict, runner=None) -> str:
        run_id = secrets.token_hex(6)
        with self.lock:
            if payload.get("job_id") is not None and not db.get_job(payload["job_id"]):
                raise ValueError("unknown job")
            self.runs[run_id] = {
                "id": run_id,
                "status": "queued",
                "log": [],
                "error": None,
                "result": None,
                "payload": payload,
                "runner": runner,
                "created": time.time(),
            }
            self.queue.put(run_id)
        return run_id

    def _has_active_runs_locked(self) -> bool:
        return any(r["status"] in ("queued", "running") for r in self.runs.values())

    def delete_job(self, job_id: int) -> None:
        with self.lock:
            if self._has_active_runs_locked():
                raise RuntimeError("Stop or wait for all queued and running GUI runs before deleting a job.")
            delete_job.delete(job_id, tailor.OUTPUT_DIR)
            self._forget_job_locked(job_id)

    def delete_jobs(self, job_ids: list[int]) -> tuple[list[int], tuple[int, Exception] | None]:
        with self.lock:
            if self._has_active_runs_locked():
                raise RuntimeError("Stop or wait for all queued and running GUI runs before deleting jobs.")
            for job_id in job_ids:
                if not db.get_job(job_id):
                    return [], (job_id, LookupError("unknown job"))
            deleted, failure = delete_job.delete_many(job_ids, tailor.OUTPUT_DIR)
            for job_id in deleted:
                self._forget_job_locked(job_id)
            return deleted, failure

    def _forget_job_locked(self, job_id: int) -> None:
        for run_id, run in list(self.runs.items()):
            if run["payload"].get("job_id") == job_id or (run["result"] or {}).get("job_id") == job_id:
                del self.runs[run_id]
            elif isinstance(run["result"], dict) and isinstance(run["result"].get("jobs"), list):
                run["result"]["jobs"] = [j for j in run["result"]["jobs"] if j.get("id") != job_id]

    def get(self, run_id: str, since: int = 0) -> dict | None:
        with self.lock:
            run = self.runs.get(run_id)
            if not run:
                return None
            ahead = sum(1 for r in self.runs.values() if r["status"] == "queued" and r["created"] < run["created"])
            return {
                "id": run_id,
                "status": run["status"],
                "error": run["error"],
                "result": run["result"],
                "log": run["log"][since:],
                "log_total": len(run["log"]),
                "queue_position": ahead,
            }

    def cancel(self, run_id: str) -> str | None:
        with self.lock:
            run = self.runs.get(run_id)
            if not run:
                return None
            if run["status"] == "queued":
                run["status"] = "cancelled"
                run["log"].append("Stopped before it started.")
            elif run["status"] == "running":
                run["cancel_requested"] = True
                run["log"].append("Stopping… (aborting the model call in progress)")
                if self.worker_id is not None:
                    llm.cancel_thread(self.worker_id)
            return run["status"]

    def _work(self):
        self.worker_id = threading.get_ident()
        while True:
            run_id = self.queue.get()
            with self.lock:
                run = self.runs.get(run_id)
                if not run or run["status"] == "cancelled":
                    continue
                llm.reset_cancel(self.worker_id)
                run["status"] = "running"

            def log(line, run=run):
                run["log"].append(re.sub(r"\s+", " ", str(line)).strip())

            try:
                fn = run.get("runner") or self.pipeline
                with contextlib.redirect_stdout(_LineWriter(log)):
                    result = fn(run["payload"], log)
                with self.lock:
                    run["result"], run["status"] = result, "done"
            except llm.Cancelled:
                with self.lock:
                    run["status"] = "cancelled"
                    run["log"].append("Stopped. Nothing was saved for the interrupted step.")
            except Exception as e:
                with self.lock:
                    run["error"], run["status"] = str(e)[:500] or e.__class__.__name__, "error"
            finally:
                llm.reset_cancel(self.worker_id)
