"""Backend tests (no model needed: uses the mock backend). Run: .venv/bin/python -m pytest -q tests/test_backend.py"""
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("MYAI_MODEL", "mock")
os.environ.setdefault("MYAI_MOCK_DELAY", "0.05")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MYAI_DATA_DIR", str(tmp_path / "data"))
    import importlib
    from app import config, agent, server
    importlib.reload(config)
    importlib.reload(agent)
    importlib.reload(server)
    from fastapi.testclient import TestClient
    return TestClient(server.create_app())


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def mean(xs):\n    return sum(xs) / (len(xs) - 1)\n")
    (repo / "test_calc.py").write_text("from calc import mean\n\ndef test_mean():\n    assert mean([2, 4, 6]) == 4\n")
    return repo


def wait(client, tid, statuses, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/tasks/{tid}").json()
        if s["status"] in statuses:
            return s
        time.sleep(0.1)
    raise AssertionError(f"timeout; last status {s['status']}")


def test_redaction():
    from app.redact import redact
    secret = "sk-" + "a" * 30
    out = redact(f"key={secret} Authorization: Bearer abcdefghijklmnop12345 https://user:pw123456@host/x ghp_" + "b" * 30)
    assert secret not in out and "abcdefghijklmnop12345" not in out and "pw123456" not in out and "ghp_bbbb" not in out
    assert "[REDACTED]" in out
    assert redact("plain text, 42 apples") == "plain text, 42 apples"


def test_arabic_retrieval():
    from app.docs import bm25_rank, normalize
    assert normalize("أَحْمَد") == normalize("احمد")
    docs = ["تأسست الشركة في عام ١٩٩٥ في جدة", "يبلغ عدد الموظفين ٣٠٠ موظف", "افتتح فرع الرياض في ٢٠١٨"]
    scores = bm25_rank("متى افتتح فرع الرياض؟", docs)
    assert max(range(3), key=lambda i: scores[i]) == 2


def test_chat_stream_and_persistence(client):
    ch = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{ch['id']}/messages", json={"content": "hello"}) as r:
        body = "".join(r.iter_text())
    assert '"type": "token"' in body and '"type": "end"' in body
    msgs = client.get(f"/api/chats/{ch['id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"] and "mock" in msgs[1]["content"]
    # regenerate replaces the last answer
    with client.stream("POST", f"/api/chats/{ch['id']}/regenerate") as r:
        "".join(r.iter_text())
    assert len(client.get(f"/api/chats/{ch['id']}").json()["messages"]) == 2


def test_document_upload_and_citation(client, tmp_path):
    ch = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{ch['id']}/documents", files={"file": ("notes.md", "# Budget\nThe budget is 42 dollars.\n# Team\nFive people.", "text/markdown")})
    assert r.status_code == 200 and r.json()["n_units"] == 2
    with client.stream("POST", f"/api/chats/{ch['id']}/messages", json={"content": "What is the budget?"}) as resp:
        body = "".join(resp.iter_text())
    assert "notes.md, § Budget" in body
    bad = client.post(f"/api/chats/{ch['id']}/documents", files={"file": ("x.exe", b"MZ\x00\x00", "application/octet-stream")})
    assert bad.status_code == 415


def test_project_task_fix_verify_apply(client, tmp_path):
    repo = make_repo(tmp_path)
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": f'"{sys.executable}" -m pytest -q',
                                        "instruction": "Fix mean. MOCK_EDIT calc.py|(len(xs) - 1)|len(xs)"}).json()
    s = wait(client, t["id"], {"done", "failed", "error"})
    assert s["status"] == "done" and s["report"]["tests_passed"] is True
    assert "(len(xs) - 1)" in (repo / "calc.py").read_text()  # real folder untouched before apply
    ev = client.get(f"/api/tasks/{t['id']}/timeline").json()
    seqs = [e["seq"] for e in ev]
    assert seqs == sorted(set(seqs))
    ends = [e for e in ev if e["kind"] == "cmd_end"]
    assert ends[0]["exit_code"] != 0 and ends[-1]["exit_code"] == 0       # failing test, then passing
    assert any(e["kind"] == "read" and e["path"] == "calc.py" for e in ev)
    assert any(e["kind"] == "edit" and "+    return sum(xs) / len(xs)" in e["diff"] for e in ev)
    # replay from the middle returns only later events
    mid = seqs[len(seqs) // 2]
    later = client.get(f"/api/tasks/{t['id']}/timeline", params={"after": mid}).json()
    assert [e["seq"] for e in later] == [x for x in seqs if x > mid]
    # apply refuses if the real file changed meanwhile, then works
    (repo / "calc.py").write_text("changed by user\n")
    r = client.post(f"/api/tasks/{t['id']}/apply")
    assert r.status_code == 409
    (repo / "calc.py").write_text("def mean(xs):\n    return sum(xs) / (len(xs) - 1)\n")
    r = client.post(f"/api/tasks/{t['id']}/apply")
    assert r.status_code == 200 and "len(xs)\n" in (repo / "calc.py").read_text()


def test_sse_replay_with_last_event_id(client, tmp_path):
    repo = make_repo(tmp_path)
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": f'"{sys.executable}" -m pytest -q',
                                        "instruction": "Fix. MOCK_EDIT calc.py|(len(xs) - 1)|len(xs)"}).json()
    wait(client, t["id"], {"done", "failed"})
    total = len(client.get(f"/api/tasks/{t['id']}/timeline").json())
    agents = client.app.state.agents
    task = agents.tasks[t["id"]]
    assert [e["seq"] for e in task.events_after(total - 3)] == [total - 2, total - 1, total]


def test_approval_then_stop_kills_command(client, tmp_path):
    import psutil
    repo = make_repo(tmp_path)
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": f'"{sys.executable}" -m pytest -q',
                                        "instruction": "Run something. MOCK_SLOW_CMD"}).json()
    s = wait(client, t["id"], {"awaiting_approval"})
    assert s["pending"]["name"] == "run_command"
    client.post(f"/api/tasks/{t['id']}/approve", json={"approved": True})
    task = client.app.state.agents.tasks[t["id"]]
    end = time.time() + 20
    while time.time() < end and not any(e["kind"] == "cmd_output" and "tick" in e["text"] for e in task.events_after(0)):
        time.sleep(0.1)
    proc = client.app.state.agents.procs.get(t["id"])
    assert proc is not None and proc.poll() is None
    pid = proc.pid
    client.post(f"/api/tasks/{t['id']}/stop")
    s = wait(client, t["id"], {"stopped"})
    end_ev = [e for e in task.events_after(0) if e["kind"] == "cmd_end"][-1]
    assert end_ev["killed"] == "stopped by user"
    time.sleep(0.5)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    n = len([e for e in task.events_after(0) if e["kind"] == "cmd_output"])
    time.sleep(1.5)
    assert len([e for e in task.events_after(0) if e["kind"] == "cmd_output"]) == n  # no more output after stop


def test_deny_approval(client, tmp_path):
    repo = make_repo(tmp_path)
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": f'"{sys.executable}" -m pytest -q',
                                        "instruction": "MOCK_SLOW_CMD"}).json()
    wait(client, t["id"], {"awaiting_approval"})
    client.post(f"/api/tasks/{t['id']}/approve", json={"approved": False})
    s = wait(client, t["id"], {"done", "failed", "error"})
    assert not any(e["kind"] == "cmd_output" and "tick" in e.get("text", "") for e in client.get(f"/api/tasks/{t['id']}/timeline").json())


def test_path_scoping(client, tmp_path):
    repo = make_repo(tmp_path)
    (tmp_path / "secret.txt").write_text("top secret")
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": "", "instruction": "x"}).json()
    agents = client.app.state.agents
    task = agents.tasks[t["id"]]
    for bad in ["../secret.txt", "/etc/passwd", "C:/Windows/win.ini", "sub/../../secret.txt"]:
        res = agents.run_tool(task, "read_file", {"path": bad})
        assert res.startswith("Error"), bad
        assert "top secret" not in res
    assert agents.run_tool(task, "write_file", {"path": "../evil.py", "content": "x"}).startswith("Error")
    assert not (tmp_path / "evil.py").exists()


def test_refuses_home_and_own_folder(client):
    r = client.post("/api/tasks", json={"folder": str(Path.home()), "instruction": "x"})
    assert r.status_code == 400
    from app import config
    r = client.post("/api/tasks", json={"folder": str(config.ROOT), "instruction": "x"})
    assert r.status_code == 400


def test_secrets_redacted_in_timeline(client, tmp_path):
    repo = make_repo(tmp_path)
    (repo / "conf.py").write_text('API_KEY = "sk-' + "z" * 32 + '"\n')
    t = client.post("/api/tasks", json={"folder": str(repo), "test_cmd": "", "instruction": "x"}).json()
    agents = client.app.state.agents
    task = agents.tasks[t["id"]]
    agents.run_tool(task, "read_file", {"path": "conf.py"})
    saved = task.path.read_text()
    assert "zzzzzzzzzzzzzzzz" not in saved


def test_arabic_pdf_mixed_numbers_in_reading_order():
    from app.docs import extract_units, bm25_rank
    pdf = Path(__file__).resolve().parent.parent / "eval" / "fixtures" / "arabic_report.pdf"
    kind, units = extract_units(pdf, "arabic_report.pdf")
    text = "\n".join(t for _, t in units)
    assert "افتتحت الشركة فرعها في الرياض بتاريخ 15 مارس 2021." in text
    assert "عام 2009 في مدينة جدة." in text
    assert not any("ﹰ" <= c <= "﻿" for c in text)          # no presentation-form glyphs left
    scores = bm25_rank("متى افتتحت الشركة فرعها في الرياض؟", [t for _, t in units])
    assert units[max(range(len(units)), key=lambda i: scores[i])][0] == "p. 3"
