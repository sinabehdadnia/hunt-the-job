import json
import threading

import pytest

from src import db, gui, hunt
from src.sources.common import SourceStats
from tests.test_gui_hints import AUTH, LONG, _wait


def _job(title="Engineer", company="Example"):
    return db.insert_job(title, company, LONG)


def _record(job, path):
    db.update_tailoring(job, str(path), None, None, None)


def test_delete_api_removes_database_history_and_entire_output(gui_env, tmp_path):
    job = _job()
    db.add_job_link(job, "https://jobs.example.org/jobs/1")
    db.add_note(job, "history")
    folder = gui_env.out / f"{job}_example_engineer"
    folder.mkdir()
    resume = folder / "resume.md"
    resume.write_text("resume")
    (folder / "outreach_initial.md").write_text("email")
    (folder / "custom.png").write_text("extra file")
    (folder / "nested").mkdir()
    (folder / "nested" / "partial").write_text("partial")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("safe")
    (folder / "link").symlink_to(outside, target_is_directory=True)
    _record(job, resume)
    assert gui_env.call("DELETE", f"/api/jobs/{job}")[0] == 403
    status, body = gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)
    assert status == 200 and json.loads(body)["warning"]
    assert db.get_job(job) is None and not db.get_history(job)
    assert not db.get_job_links(job)
    assert not folder.exists() and (outside / "keep").read_text() == "safe"
    assert gui_env.call("GET", f"/api/jobs/{job}", headers=AUTH)[0] == 404
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 404


def test_legacy_folder_deletes_nested_and_extra_files(gui_env):
    job = _job()
    folder = gui_env.out / "example_engineer"
    folder.mkdir()
    path = folder / "resume.md"
    path.write_text("resume")
    (folder / "cover_letter.pdf").write_text("partial")
    (folder / "outreach_followup.md").write_text("draft")
    (folder / "preview.png").write_text("preview")
    (folder / "nested").mkdir()
    (folder / "nested" / "extra").write_text("extra")
    _record(job, path)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert not folder.exists()


def test_delete_allows_recorded_id_folder_after_job_title_correction(gui_env):
    job = _job()
    folder = gui_env.out / f"{job}_example_engineer"
    folder.mkdir()
    path = folder / "resume.md"
    path.write_text("old output")
    _record(job, path)
    db.update_job_title(job, "Platform Engineer")
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert not folder.exists()


def test_bulk_delete_removes_jobs_outputs_and_history(gui_env):
    ids = [_job("Alpha"), _job("Beta"), _job("Gamma")]
    folders = {}
    for job, name in zip(ids, ["alpha", "beta", "gamma"], strict=True):
        db.add_job_link(job, f"https://jobs.example.org/jobs/{job}")
        folder = gui_env.out / f"{job}_example_{name}"
        folder.mkdir()
        resume = folder / "resume.md"
        resume.write_text("resume")
        db.update_tailoring(job, str(resume), None, None, None)
        folders[job] = folder
    status, body = gui_env.call("POST", "/api/jobs/delete", {"ids": ids + [ids[0]]}, headers=AUTH)
    assert status == 200
    data = json.loads(body)
    assert data["deleted"] == ids and data["warning"]
    for job in ids:
        assert db.get_job(job) is None and not db.get_history(job)
        assert not db.get_job_links(job)
        assert not folders[job].exists()


def test_bulk_delete_requires_auth_and_valid_ids(gui_env):
    job = _job()
    assert gui_env.call("POST", "/api/jobs/delete", {"ids": [job]})[0] == 403
    for bad in [{}, {"ids": []}, {"ids": "x"}, {"ids": [job, "x"]}, {"ids": [True]}, {"ids": None}]:
        assert gui_env.call("POST", "/api/jobs/delete", bad, headers=AUTH)[0] == 400
    assert db.get_job(job) is not None


def test_bulk_delete_unknown_id_deletes_nothing(gui_env):
    job, other = _job(), _job()
    status, body = gui_env.call("POST", "/api/jobs/delete", {"ids": [job, 99999, other]}, headers=AUTH)
    assert status == 404 and "99999" in json.loads(body)["error"]
    assert db.get_job(job) is not None and db.get_job(other) is not None


def test_bulk_delete_stops_at_unsafe_job_and_reports_prefix(gui_env):
    first, unsafe, last = _job("First"), _job("Unsafe"), _job("Last")
    folder = gui_env.out / "example_unsafe"
    folder.mkdir()
    shared = folder / "resume.md"
    shared.write_text("shared?")
    db.update_tailoring(unsafe, str(shared), None, None, None)
    other = _job("Other")
    db.update_tailoring(other, str(shared), None, None, None)  # ambiguous ownership of the folder
    last_folder = gui_env.out / f"{last}_example_last"
    last_folder.mkdir()
    (last_folder / "resume.md").write_text("keep")
    db.update_tailoring(last, str(last_folder / "resume.md"), None, None, None)
    status, body = gui_env.call("POST", "/api/jobs/delete", {"ids": [first, unsafe, last]}, headers=AUTH)
    assert status == 409
    data = json.loads(body)
    assert data["deleted"] == [first] and "earlier job(s) were deleted" in data["error"]
    assert db.get_job(first) is None
    assert db.get_job(unsafe) is not None and db.get_job(last) is not None and db.get_job(other) is not None
    assert shared.exists() and (last_folder / "resume.md").exists()


def test_bulk_delete_blocked_while_a_run_is_active(gui_env):
    job = _job()
    started, release = threading.Event(), threading.Event()

    def pipeline(payload, log):
        started.set()
        assert release.wait(5)
        return {"job_id": job}

    gui_env.server.runs.pipeline = pipeline
    try:
        _, data = gui_env.call("POST", "/api/runs", {"text": LONG}, headers=AUTH)
        run_id = json.loads(data)["run_id"]
        assert started.wait(5)
        status, body = gui_env.call("POST", "/api/jobs/delete", {"ids": [job]}, headers=AUTH)
        assert status == 409 and "queued and running GUI runs" in json.loads(body)["error"]
        assert db.get_job(job) is not None
    finally:
        release.set()
    assert _wait(gui_env, run_id)["status"] == "done"
    assert gui_env.call("POST", "/api/jobs/delete", {"ids": [job]}, headers=AUTH)[0] == 200
    assert db.get_job(job) is None


@pytest.mark.parametrize("kind", ["shared", "traversal", "outside", "symlink", "wrong_name", "wrong_id"])
def test_ambiguous_or_unsafe_paths_refuse_without_removing_anything(gui_env, tmp_path, kind):
    job = _job()
    folder = gui_env.out / "example_engineer"
    folder.mkdir()
    path = folder / "resume.md"
    path.write_text("keep")
    recorded = path
    if kind == "shared":
        other = _job("Other")
        _record(other, path)
    elif kind == "traversal":
        recorded = folder / ".." / "example_engineer" / "resume.md"
    elif kind == "outside":
        recorded = tmp_path / "resume.md"
        recorded.write_text("outside")
    elif kind == "symlink":
        path.unlink()
        target = tmp_path / "target"
        target.write_text("outside")
        path.symlink_to(target)
    elif kind == "wrong_name":
        recorded = folder / "user.md"
        recorded.write_text("user")
    else:
        folder = gui_env.out / "999_example_engineer"
        folder.mkdir()
        recorded = folder / "resume.md"
        recorded.write_text("other")
    _record(job, recorded)
    status, data = gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)
    assert status == 409 and json.loads(data)["error"]
    assert db.get_job(job) is not None and recorded.exists()


def test_filesystem_failure_keeps_database_and_allows_retry(gui_env, monkeypatch):
    job = _job()
    folder = gui_env.out / f"{job}_example_engineer"
    folder.mkdir()
    path = folder / "resume.md"
    path.write_text("resume")
    _record(job, path)
    original = gui.delete_job.shutil.rmtree
    def fail(target, *args, **kwargs):
        if target == folder:
            raise PermissionError("test denial")
        return original(target, *args, **kwargs)
    monkeypatch.setattr(gui.delete_job.shutil, "rmtree", fail)
    fail.avoids_symlink_attacks = True
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 500
    assert db.get_job(job) is not None and path.exists()
    monkeypatch.setattr(gui.delete_job.shutil, "rmtree", original)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200


def test_legacy_folder_collision_without_other_recorded_paths_is_rejected(gui_env):
    job = _job()
    _job()
    folder = gui_env.out / "example_engineer"
    folder.mkdir()
    path = folder / "resume.md"
    path.write_text("shared?")
    _record(job, path)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 409
    assert path.exists() and db.get_job(job)


def test_unexpected_id_folder_is_rejected(gui_env):
    job = _job()
    folder = gui_env.out / f"{job}_example_engineer"
    folder.mkdir()
    extra = gui_env.out / f"{job}_unrelated"
    extra.mkdir()
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 409
    assert extra.is_dir() and db.get_job(job)


def _report_jobs(env):
    a, b = _job(), _job()
    for job in (a, b):
        db.update_evaluation(job, 80, "B", "ok", [f"pro {job}"], [], [], False)
        folder = env.out / f"{job}_example_engineer"
        folder.mkdir()
        pdf = folder / "resume.pdf"
        pdf.write_text("pdf")
        db.update_tailoring(job, None, str(pdf), None, None)
    rows = [hunt.summarize_job(db.get_job(job)) for job in (a, b)]
    report = hunt.write_report(rows, {}, [
        {"job_id": a, "stage": "tailoring", "error": "failed A"},
        {"job_id": b, "stage": "evaluation", "error": "failed B"},
    ], 75, env.out)
    return a, b, report


def test_report_removes_only_matching_duplicate_name_job_and_failures(gui_env):
    job, other, report = _report_jobs(gui_env)
    original = report.read_text()
    other_row = next(line for line in original.splitlines() if line.startswith(f"| {other} |"))
    other_block = original[original.index("### Example — Engineer", original.index("### Example — Engineer") + 1):
                           original.index("## Failures")]
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    result = report.read_text()
    assert f"| {job} |" not in result and f"- job #{job} " not in result
    assert "· 1 job(s) from today ·" in result
    assert f"output/{job}_example_engineer/" not in result
    assert other_row in result and other_block in result and f"- job #{other} [evaluation]: failed B" in result
    assert (gui_env.out / f"{other}_example_engineer" / "resume.pdf").exists() and db.get_job(other)


def test_report_failure_only_is_removed_and_unrelated_report_is_unchanged(gui_env):
    job = _job()
    other = _job("Other")
    report = hunt.write_report([hunt.summarize_job(db.get_job(other))], {}, [
        {"job_id": job, "stage": "evaluation", "error": "failure"},
        {"job_id": other, "stage": "evaluation", "error": "keep"},
    ], 75, gui_env.out)
    unrelated = gui_env.out / "hunt_report_2025-01-01.md"
    unrelated.write_text("# Hunt report — 2025-01-01\n\nGenerated 00:00 · 0 job(s) from today · "
                         "tailoring threshold 75\n\n## Ranked jobs\n\n" +
                         gui.delete_job.RANK_HEADER + gui.delete_job.RANK_RULE)
    before = unrelated.read_bytes()
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert f"job #{job} " not in report.read_text() and f"job #{other} " in report.read_text()
    assert unrelated.read_bytes() == before


def test_report_with_discovery_section_is_scrubbed(gui_env):
    job = _job()
    report = hunt.write_report([hunt.summarize_job(db.get_job(job))],
                               {"stats": {"board": SourceStats("board", found=2, new=1)}}, [], 75, gui_env.out)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    result = report.read_text()
    assert "| board | 2 | 0 | 0 | 1 | 0 |" in result
    assert not any(line.startswith(f"| {job} |") for line in result.splitlines())


@pytest.mark.parametrize("damage", ["unknown_format", "missing_block", "duplicate_folder", "wrong_heading",
                                    "extra_block_content", "wrong_folder", "symlink"])
def test_ambiguous_reports_refuse_before_changes(gui_env, tmp_path, damage):
    job, other, report = _report_jobs(gui_env)
    text = report.read_text()
    if damage == "unknown_format":
        text += "unrecognized content\n"
    elif damage == "missing_block":
        start = text.index("### Example — Engineer")
        end = text.index("### Example — Engineer", start + 1)
        text = text[:start] + text[end:]
    elif damage == "duplicate_folder":
        text = text.replace(f"| {other}_example_engineer |", f"| {job}_example_engineer |")
    elif damage == "wrong_heading":
        text = text.replace("### Example — Engineer", "### Different — Engineer", 1)
    elif damage == "extra_block_content":
        text = text.replace("- Posting: n/a\n", "- Posting: n/a\n- personal note\n", 1)
    elif damage == "wrong_folder":
        text = text.replace(f"{job}_example_engineer", "someone-elses-folder")
    else:
        target = tmp_path / "external"
        target.write_text("untouched")
        report.unlink()
        report.symlink_to(target)
    if damage != "symlink":
        report.write_text(text)
    before = report.read_bytes()
    status, data = gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)
    assert status == 409 and "report" in json.loads(data)["error"].lower()
    assert report.read_bytes() == before and db.get_job(job) and (gui_env.out / f"{job}_example_engineer").exists()


def test_all_reports_are_preflighted_before_any_change(gui_env):
    job, other, report = _report_jobs(gui_env)
    before = report.read_bytes()
    bad = gui_env.out / "hunt_report_9999-12-31.md"
    bad.write_text("custom report, do not edit")
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 409
    assert report.read_bytes() == before and bad.read_text() == "custom report, do not edit"
    assert db.get_job(job) and db.get_job(other)


def test_retry_after_report_scrub_and_folder_failure(gui_env, monkeypatch):
    job, other, report = _report_jobs(gui_env)
    original = gui.delete_job.shutil.rmtree
    def fail(*args, **kwargs):
        raise PermissionError("blocked")
    fail.avoids_symlink_attacks = True
    monkeypatch.setattr(gui.delete_job.shutil, "rmtree", fail)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 500
    assert db.get_job(job) and f"| {job} |" not in report.read_text()
    monkeypatch.setattr(gui.delete_job.shutil, "rmtree", original)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert db.get_job(job) is None and f"| {other} |" in report.read_text()


def test_report_replacement_does_not_modify_hardlinked_copy(gui_env, tmp_path):
    job, other, report = _report_jobs(gui_env)
    copy = tmp_path / "report-copy"
    copy.hardlink_to(report)
    original = copy.read_bytes()
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert copy.read_bytes() == original and f"| {job} |" not in report.read_text()
    assert db.get_job(other)


def test_report_write_error_preserves_db_and_can_retry(gui_env, monkeypatch):
    job, other, report = _report_jobs(gui_env)
    original = gui.delete_job.os.replace
    before = report.read_bytes()
    def fail(*args):
        raise PermissionError("report blocked")
    monkeypatch.setattr(gui.delete_job.os, "replace", fail)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 500
    assert db.get_job(job) and report.read_bytes() == before
    assert not list(gui_env.out.glob(".hunt-delete-*"))
    monkeypatch.setattr(gui.delete_job.os, "replace", original)
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert db.get_job(other)


def test_submit_waits_for_deletion_and_rechecks_job(gui_env, monkeypatch):
    job = _job()
    entered, release = threading.Event(), threading.Event()
    original = gui.delete_job.delete
    def blocked_delete(job_id, output):
        entered.set()
        assert release.wait(5)
        original(job_id, output)
    monkeypatch.setattr(gui.delete_job, "delete", blocked_delete)
    outcomes = []
    def delete():
        outcomes.append(gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0])
    thread = threading.Thread(target=delete)
    thread.start()
    assert entered.wait(5)
    submit_result = []
    def submit():
        submit_result.append(gui_env.call("POST", "/api/runs", {"job_id": job}, headers=AUTH)[0])
    submit_thread = threading.Thread(target=submit)
    submit_thread.start()
    release.set()
    thread.join(5)
    submit_thread.join(5)
    assert outcomes == [200] and submit_result == [400]


def test_active_and_queued_paste_runs_block_deletion_and_submit_after_delete_fails(gui_env):
    job = _job()
    started, release = threading.Event(), threading.Event()
    def pipeline(payload, log):
        started.set()
        assert release.wait(5)
        return {"job_id": job}
    gui_env.server.runs.pipeline = pipeline
    try:
        _, data = gui_env.call("POST", "/api/runs", {"text": LONG}, headers=AUTH)
        first = json.loads(data)["run_id"]
        assert started.wait(5)
        _, data = gui_env.call("POST", "/api/runs", {"job_id": job}, headers=AUTH)
        second = json.loads(data)["run_id"]
        assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 409
        assert gui_env.call("POST", f"/api/runs/{second}/cancel", {}, headers=AUTH)[0] == 200
        assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 409
    finally:
        release.set()
    assert _wait(gui_env, first)["status"] == "done"
    assert gui_env.call("DELETE", f"/api/jobs/{job}", headers=AUTH)[0] == 200
    assert gui_env.call("GET", f"/api/runs/{first}", headers=AUTH)[0] == 404
    assert gui_env.call("POST", "/api/runs", {"job_id": job}, headers=AUTH)[0] == 400
    with pytest.raises(ValueError):
        gui_env.server.runs.submit({"job_id": job})
