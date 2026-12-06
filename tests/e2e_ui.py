"""End-to-end UI test for the My AI web interface (Direct + Project mode), driven through Chromium.

Run:  .venv/bin/python tests/e2e_ui.py

Starts its own server with the mock model on port 8799 and a temporary data folder, then exercises the real UI.
Prints one PASS/FAIL line per check and exits non-zero if any check fails. Screenshots go to docs/screenshots/.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "bin" / "python"
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = ROOT / "docs" / "screenshots"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def run_check(name: str, fn) -> bool:
    """Run fn(); it returns (ok, detail) or raises. Exceptions count as FAIL."""
    try:
        out = fn()
        ok, detail = out if isinstance(out, tuple) else (bool(out), "")
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
        traceback.print_exc(limit=2)
    return check(name, ok, detail)


def api(path: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def wait_server(timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            api("/api/status")
            return True
        except Exception:
            time.sleep(0.2)
    return False


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def launch_chromium(p):
    try:
        return p.chromium.launch()
    except PWError as e:
        # The Python package may expect a newer browser build than the one preinstalled; use what is there.
        base = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers"))
        for cand in [base / "chromium_headless_shell", base / "chromium",
                     *sorted(base.glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")),
                     *sorted(base.glob("chromium-*/chrome-linux64/chrome")), Path("/usr/bin/google-chrome")]:
            if cand.exists():
                print(f"note: default Chromium unavailable ({str(e).splitlines()[0][:80]}); using {cand}")
                return p.chromium.launch(executable_path=str(cand))
        raise


def make_pdf(path: Path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawString(72, 760, "Quarterly report. The budget for the garden project is 4200 dollars.")
    c.showPage()
    c.drawString(72, 760, "Page two: the deadline is the end of March.")
    c.showPage()
    c.save()


def make_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def mean(xs):\n    return sum(xs) / (len(xs) - 1)\n", encoding="utf-8")
    (root / "test_calc.py").write_text("from calc import mean\n\n\ndef test_mean():\n    assert mean([2, 4, 6]) == 4\n", encoding="utf-8")
    return root


def tick_processes() -> list[str]:
    out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if "tick" in l and "import time" in l and "ps -eo" not in l]


def last_assistant_text(page) -> str:
    return page.locator(".msg.assistant .msg-body").last.inner_text()


def wait_stream_done(page, timeout=30000):
    page.wait_for_function("() => !document.querySelector('#send-btn').hidden && !document.querySelector('.msg.assistant .spinner')", timeout=timeout)


def main() -> int:
    if not port_free(PORT):
        print(f"FAIL  port {PORT} is already in use; stop the other server first.")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="myai-e2e-"))
    data_dir = tmp / "data"
    SHOTS.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "MYAI_DATA_DIR": str(data_dir), "MYAI_MODEL": "mock", "MYAI_MOCK_DELAY": "0.6"}
    log = open(tmp / "server.log", "w")
    server = subprocess.Popen([str(PY), "-m", "app", "--port", str(PORT), "--no-browser"], cwd=ROOT, env=env,
                              stdout=log, stderr=subprocess.STDOUT)
    try:
        if not check("server starts", wait_server()):
            return 1
        with sync_playwright() as p:
            browser = launch_chromium(p)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
            page = ctx.new_page()
            page.set_default_timeout(20000)
            js_errors: list[str] = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))
            page.goto(BASE + "/")
            page.wait_for_selector("#status-pill[data-state='ok']")

            direct_tests(page, tmp)
            settings_tests(page)
            project_tests(page, tmp)

            check("no JavaScript errors on the page", not js_errors, "; ".join(js_errors[:3]))
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed." + (" FAILED: " + ", ".join(r[0] for r in failed) if failed else ""))
    return 1 if failed else 0


# ====================================================================== Direct mode
def direct_tests(page, tmp: Path):
    # 1. English message -> streamed reply with code block
    def english():
        page.fill("#prompt", "Show me a tiny Python function please")
        page.keyboard.press("Enter")
        page.wait_for_selector(".msg.assistant .spinner", timeout=5000)   # streaming indicator while tokens arrive
        page.wait_for_selector(".msg.assistant .codeblock pre code")
        wait_stream_done(page)
        code = page.locator(".msg.assistant .codeblock pre code").last.inner_text()
        has_copy = page.locator(".msg.assistant .codeblock .copy-btn").count() > 0
        hl = page.locator(".msg.assistant .codeblock code.hljs").count() > 0
        listed = page.locator("#chat-list .item").count() >= 1
        ok = "def hello" in code and has_copy and hl and listed
        return ok, f"code={code!r} copy={has_copy} hljs={hl} listed={listed}"
    run_check("direct: English message gets a streamed reply with a highlighted code block + Copy", english)
    page.screenshot(path=str(SHOTS / "direct-chat.png"))

    # 2. Regenerate
    def regen():
        first_id = page.locator(".msg.assistant").last.get_attribute("data-id")
        n_before = page.locator(".msg.assistant").count()
        page.locator(".regen-btn").last.click()
        page.wait_for_function("(id) => { const a=[...document.querySelectorAll('.msg.assistant')].pop(); return a && a.dataset.id && a.dataset.id !== id; }", arg=first_id)
        wait_stream_done(page)
        n_after = page.locator(".msg.assistant").count()
        txt = last_assistant_text(page)
        return n_after == n_before and "mock" in txt, f"before={n_before} after={n_after} text={txt[:60]!r}"
    run_check("direct: Regenerate replaces the last answer", regen)

    # 3. Arabic -> RTL
    def arabic():
        page.fill("#prompt", "مرحبا، ما هي عاصمة مصر؟")
        page.keyboard.press("Enter")
        page.wait_for_function("() => { const b=[...document.querySelectorAll('.msg.assistant .msg-body')].pop(); return b && b.innerText.includes('استجابة'); }")
        wait_stream_done(page)
        udir = page.locator(".msg.user .bubble").last.evaluate("e => getComputedStyle(e).direction")
        adir = page.locator(".msg.assistant .msg-body p").last.evaluate("e => getComputedStyle(e).direction")
        attr = page.locator(".msg.user .bubble").last.get_attribute("dir")
        return udir == "rtl" and adir == "rtl" and attr == "auto", f"user={udir} assistant={adir} dir={attr}"
    run_check("direct: Arabic message and reply render right-to-left (dir=auto)", arabic)
    page.screenshot(path=str(SHOTS / "arabic.png"))

    # 4. Stop during a long reply
    def stop():
        page.fill("#prompt", "Please give me a slow and long answer")
        page.keyboard.press("Enter")
        page.wait_for_function("() => { const b=[...document.querySelectorAll('.msg.assistant .msg-body')].pop(); return b && b.innerText.includes('word15'); }")
        page.click("#stop-btn")
        wait_stream_done(page, 10000)
        t1 = last_assistant_text(page)
        page.wait_for_timeout(1500)
        t2 = last_assistant_text(page)
        spinners = page.locator(".spinner").count()
        stopped_note = page.locator(".msg.assistant").last.locator(".note-stopped").count()
        ok = "word15" in t1 and "word399" not in t1 and t1 == t2 and spinners == 0 and stopped_note == 1
        return ok, f"len={len(t1)} stable={t1 == t2} spinners={spinners} note={stopped_note}"
    run_check("direct: Stop keeps the partial answer and removes the spinner", stop)

    # 5. Reload -> chat restored
    def reload():
        cid = page.evaluate("location.hash")
        page.reload()
        page.wait_for_selector("#chat-list .item")
        page.wait_for_selector(".msg.assistant .msg-body")
        users = page.locator(".msg.user").count()
        assistants = page.locator(".msg.assistant").count()
        partial = "word15" in last_assistant_text(page)
        same = page.evaluate("location.hash") == cid
        return users == 3 and assistants == 3 and partial and same, f"users={users} assistants={assistants} partial_kept={partial} hash={same}"
    run_check("direct: after reload the chat is listed and its messages (incl. stopped partial) are visible", reload)

    # 6. Uploads in a fresh chat (no chat selected -> one is created)
    def uploads():
        page.click("#new-chat")
        page.wait_for_function("() => location.hash === '#direct'")
        txt = tmp / "notes.txt"
        txt.write_text("Meeting notes.\nThe budget for the garden is 4200 dollars.\nPlant tomatoes in April.\n", encoding="utf-8")
        pdf = tmp / "report.pdf"
        make_pdf(pdf)
        page.set_input_files("#file-input", [str(txt), str(pdf)])
        page.wait_for_function("() => document.querySelectorAll('#doc-chips .chip:not(.uploading)').length === 2", timeout=20000)
        chips = page.locator("#doc-chips .chip").all_inner_texts()
        joined = " | ".join(chips)
        ok = "notes.txt" in joined and "report.pdf" in joined and "2 pages" in joined and "1 part" in joined
        has_chat = page.evaluate("location.hash").startswith("#chat=")
        return ok and has_chat, f"chips={joined!r} hash_has_chat={has_chat}"
    run_check("direct: uploading a .txt and a PDF shows chips with page/part counts", uploads)

    def doc_question():
        page.fill("#prompt", "What is the budget for the garden?")
        page.keyboard.press("Enter")
        page.wait_for_function("() => { const b=[...document.querySelectorAll('.msg.assistant .msg-body')].pop(); return b && b.innerText.includes('From the document'); }")
        wait_stream_done(page)
        txt = last_assistant_text(page)
        cited = re.search(r"\[(notes\.txt|report\.pdf), [^\]]+\]", txt)
        sources = page.locator(".msg.assistant").last.locator(".source").count()
        return bool(cited) and sources >= 1, f"text tail={txt[-80:]!r} sources={sources}"
    run_check("direct: answer cites the uploaded document [filename, location] and lists sources", doc_question)

    def remove_chip():
        n = page.locator("#doc-chips .chip").count()
        page.locator("#doc-chips .chip").first.locator("button").click()
        page.wait_for_function("(n) => document.querySelectorAll('#doc-chips .chip').length === n - 1", arg=n)
        return True
    run_check("direct: a document chip can be removed", remove_chip)


# ====================================================================== Settings
def settings_tests(page):
    def rename(name):
        page.click("#open-settings")
        page.wait_for_selector("#settings-dialog[open]")
        page.fill("#set-name", name)
        page.click("#settings-save")
        page.wait_for_selector("#settings-dialog", state="hidden")
        page.wait_for_function("(n) => document.querySelector('#brand-name').textContent === n", arg=name)

    def change():
        rename("Nova")
        title = page.title()
        ph = page.get_attribute("#prompt", "placeholder")
        who = page.locator(".msg.assistant .who").first.inner_text()
        saved = api("/api/settings")["settings"]["assistant_name"]
        return title == "Nova" and "Nova" in ph and who == "Nova" and saved == "Nova", f"title={title} ph={ph} who={who} saved={saved}"
    run_check("settings: changing the assistant name updates header, title, placeholder and bubbles", change)

    def back():
        rename("My AI")
        return page.title() == "My AI" and api("/api/settings")["settings"]["assistant_name"] == "My AI"
    run_check("settings: name changed back to My AI", back)


# ====================================================================== Project mode
def feed_seqs(page) -> list[int]:
    return [int(x) for x in page.eval_on_selector_all("#feed .feed-row", "els => els.map(e => e.dataset.seq)")]


def project_tests(page, tmp: Path):
    repo = make_repo(tmp / "demo_repo")
    py = str(PY)
    state: dict = {}

    def start_task():
        page.click("#mode-project")
        page.wait_for_selector("#task-form", state="visible")
        page.fill("#tf-folder", str(repo))
        page.fill("#tf-test", f"{py} -m pytest -q")
        page.fill("#tf-title", "Fix mean")
        page.fill("#tf-instruction", "The mean function is wrong; fix it so the tests pass.\nMOCK_EDIT calc.py|(len(xs) - 1)|len(xs)")
        page.click("#tf-submit")
        page.wait_for_selector("#workspace", state="visible")
        page.wait_for_function("() => location.hash.startsWith('#task=')")
        state["tid"] = page.evaluate("location.hash").split("=", 1)[1]
        return True
    if not run_check("project: task created from the New task form; Live Workspace opens", start_task):
        return
    tid = state["tid"]

    def failing_run():
        page.wait_for_selector(".term-block[data-exit='1']", state="attached", timeout=30000)
        fail_line = page.locator(".term-block[data-exit='1'] .fail-line").all_inner_texts()
        badge = page.locator(".term-block[data-exit='1'] .exit-badge").inner_text()
        ok = any(l.startswith("FAILED") for l in fail_line) and badge == "exit 1"
        return ok, f"badge={badge!r} fail_lines={fail_line[:3]}"
    run_check("project: failing test run streams into the terminal (exit 1, FAILED line)", failing_run)

    # Reload in the middle of the run
    def reload_mid():
        before_status = api(f"/api/tasks/{tid}")["status"]
        page.reload()
        page.wait_for_selector("#workspace", state="visible")
        page.wait_for_function("() => document.querySelectorAll('#feed .feed-row').length > 0")
        restored = page.evaluate("location.hash") == f"#task={tid}" and page.evaluate("document.body.dataset.mode") == "project"
        return restored and before_status != "done", f"restored={restored} status_at_reload={before_status}"
    run_check("project: page reloaded mid-run restores mode + task from the URL", reload_mid)

    def close_reopen():
        st = api(f"/api/tasks/{tid}")
        if not st["running"]:
            return False, f"task already finished before the panel test (status={st['status']})"
        n0 = page.locator("#feed .feed-row").count()
        page.click("#ws-close")
        hidden = page.locator("#workspace").is_hidden()
        page.wait_for_timeout(1500)
        st2 = api(f"/api/tasks/{tid}")
        still = st2["status"] not in ("stopped",) and (st2["running"] or st2["status"] == "done")
        page.click("#ws-reopen")
        page.wait_for_selector("#workspace", state="visible")
        page.wait_for_function("(n) => document.querySelectorAll('#feed .feed-row').length > n", arg=n0, timeout=20000)
        return hidden and still, f"hidden={hidden} status_while_hidden={st2['status']} running={st2['running']}"
    run_check("project: closing/reopening the Live Workspace does not stop the job; feed keeps updating", close_reopen)

    def finished():
        page.wait_for_function("() => document.querySelector('#ws-status').textContent === 'Finished'", timeout=60000)
        page.wait_for_timeout(1200)  # let trailing events arrive
        return True
    run_check("project: status badge shows Finished", finished)

    def no_dupes():
        seqs = feed_seqs(page)
        timeline = api(f"/api/tasks/{tid}/timeline?after=0")
        expected = [e["seq"] for e in timeline if e["kind"] != "cmd_output"]
        ok = len(seqs) == len(set(seqs)) and sorted(seqs) == expected
        return ok, f"rows={len(seqs)} unique={len(set(seqs))} expected={len(expected)}"
    run_check("project: feed resumed after reload with no duplicate rows (unique seq, matches timeline)", no_dupes)

    def read_event():
        row = page.locator("#feed .feed-row[data-kind='read']").first
        return "calc.py" in row.inner_text() and row.locator(".file-link").count() == 1
    run_check("project: read event for calc.py with clickable file name", read_event)

    def edit_diff():
        row = page.locator("#feed .feed-row[data-kind='edit']").first
        row.locator(".feed-line").click()  # expand the event's own diff
        ev_dels = row.locator(".feed-detail tr.del td.code").all_inner_texts()
        ev_adds = row.locator(".feed-detail tr.add td.code").all_inner_texts()
        row.locator(".file-link").click()  # open the file in the Diff viewer
        page.wait_for_selector("#panel-changes:not([hidden]) #diff-view tr.del")
        dels = page.locator("#diff-view tr.del td.code").all_inner_texts()
        adds = page.locator("#diff-view tr.add td.code").all_inner_texts()
        lns = page.locator("#diff-view tr.del td.ln").first.inner_text()
        want_d, want_a = "-    return sum(xs) / (len(xs) - 1)", "+    return sum(xs) / len(xs)"
        files = page.locator("#change-list li").all_inner_texts()
        ok = want_d in dels and want_a in adds and want_d in ev_dels and want_a in ev_adds and lns.strip() == "2" and any("calc.py" in f for f in files)
        return ok, f"dels={dels} adds={adds} ev={ev_dels}/{ev_adds} ln={lns!r} files={files}"
    run_check("project: edit diff shows -/+ lines with line numbers (event diff and file diff)", edit_diff)
    page.screenshot(path=str(SHOTS / "project-diff.png"))

    def passing_run():
        page.click("#tab-terminal")
        ok_blocks = page.locator(".term-block[data-exit='0']").count()
        order = page.eval_on_selector_all(".term-block", "els => els.map(e => e.dataset.exit)")
        ok = ok_blocks >= 1 and order.index("1") < order.index("0")
        return ok, f"exits={order}"
    run_check("project: a later passing test run (exit 0) appears in the terminal", passing_run)
    page.screenshot(path=str(SHOTS / "project-terminal.png"))

    def report():
        rep = page.locator(".report-msg").last
        facts = rep.locator(".facts").inner_text()
        review = rep.locator(".review").inner_text()
        plan_ok = page.locator("#ws-plan li").count() >= 3
        done_stage = page.locator("#ws-stepper li.current").inner_text()
        ok = "calc.py" in facts and "Passed" in facts and "Exit code" in facts and "Verdict" in review and plan_ok and done_stage == "Done"
        return ok, f"facts={facts!r} stage={done_stage} plan={plan_ok}"
    run_check("project: report shown with a facts box (changed files, tests) separate from the model review", report)
    page.click("#tab-activity")
    page.screenshot(path=str(SHOTS / "project-live-workspace.png"))

    # 4. Stop a long approved command
    repo2 = make_repo(tmp / "demo_repo_slow")

    def stop_task():
        page.click("#new-task")
        page.wait_for_selector("#task-form", state="visible")
        page.fill("#tf-folder", str(repo2))
        page.fill("#tf-test", f"{py} -m pytest -q")
        page.fill("#tf-title", "Slow command")
        page.fill("#tf-instruction", "Run the long command. MOCK_SLOW_CMD")
        page.click("#tf-submit")
        page.wait_for_function("() => location.hash.startsWith('#task=') && !document.querySelector('#task-chat').hidden")
        state["tid2"] = page.evaluate("location.hash").split("=", 1)[1]
        page.wait_for_selector("#ws-approval", state="visible", timeout=40000)
        badge = page.locator("#ws-status").inner_text()
        pending = page.locator("#ws-approval-text").inner_text()
        page.click("#ws-approve")
        page.click("#tab-terminal")
        page.wait_for_function("() => [...document.querySelectorAll('.term-out')].some(e => /tick 3\\b/.test(e.textContent))", timeout=30000)
        page.click("#ws-stop")
        page.wait_for_function("() => document.querySelector('#ws-status').textContent === 'Stopped'", timeout=15000)
        stopped_block = page.locator(".term-block[data-exit='stopped']")
        n_stopped = stopped_block.count()
        sbadge = stopped_block.first.locator(".exit-badge").inner_text() if n_stopped else ""
        ticks1 = page.locator(".term-block[data-exit='stopped'] .term-out").first.inner_text().count("tick") if n_stopped else -1
        page.wait_for_timeout(2500)
        ticks2 = page.locator(".term-block[data-exit='stopped'] .term-out").first.inner_text().count("tick") if n_stopped else -2
        procs = tick_processes()
        resume_visible = page.locator("#ws-resume").is_visible()
        ok = (badge == "Waiting for approval" and "tick" in pending and n_stopped == 1 and sbadge == "stopped"
              and ticks1 == ticks2 and 3 <= ticks1 < 60 and not procs and resume_visible)
        return ok, f"badge={badge} pending={pending[:40]!r} stopped_blocks={n_stopped} badge2={sbadge} ticks={ticks1}->{ticks2} procs={procs} resume={resume_visible}"
    run_check("project: approve a long command, Stop -> status Stopped, command ended as stopped, no more ticks, no process left", stop_task)
    page.screenshot(path=str(SHOTS / "stop.png"))

    # 5. Apply on the finished task
    def apply():
        page.locator(f"#task-list .item[data-id='{tid}'] .item-main").click()
        page.wait_for_function("(id) => location.hash === '#task=' + id", arg=tid)
        page.wait_for_function("() => document.querySelector('#ws-status').textContent === 'Finished'")
        page.click("#ws-apply")
        page.wait_for_selector("#confirm-dialog[open]")
        listed = page.locator("#confirm-body").inner_text()
        page.click("#confirm-ok")
        page.wait_for_function("() => [...document.querySelectorAll('.toast')].some(t => t.textContent.startsWith('Applied'))")
        disk = (repo / "calc.py").read_text(encoding="utf-8")
        ok = "calc.py" in listed and "return sum(xs) / len(xs)" in disk and "(len(xs) - 1)" not in disk
        return ok, f"listed={listed[:80]!r} disk={disk!r}"
    run_check("project: Apply (confirmed) writes the fix to the real calc.py", apply)


if __name__ == "__main__":
    sys.exit(main())
