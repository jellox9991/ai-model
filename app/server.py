"""My AI - local web server. Run: python -m app  (binds to 127.0.0.1 by default)."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, docs, llm, prompts
from .agent import AgentManager, ScopeError
from .store import Store

STATIC = Path(__file__).parent / "static"


class Engine:
    """Holds the active backend; rebuilt when the model setting changes."""

    def __init__(self):
        self.lock = threading.Lock()          # one generation at a time
        self.backend: llm.Backend | None = None
        self.backend_key = None
        self.cancels: dict[str, threading.Event] = {}

    def get(self, settings: dict) -> llm.Backend:
        key = (settings["model"], json.dumps(settings.get("ollama")), json.dumps(settings.get("llama_cpp")))
        if self.backend is None or key != self.backend_key:
            if self.backend:
                self.backend.close()
            self.backend = None
            self.backend = llm.make_backend(settings)
            self.backend_key = key
        return self.backend


def create_app() -> FastAPI:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    store = Store(config.DB_FILE)
    engine = Engine()
    agents = AgentManager(engine)
    app = FastAPI(title="My AI", docs_url=None, redoc_url=None)
    app.state.agents = agents

    allowed = ["127.0.0.1", "localhost", "[::1]", "testserver"]
    import os
    if os.environ.get("MYAI_ALLOWED_HOSTS"):
        allowed += os.environ["MYAI_ALLOWED_HOSTS"].split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed)  # blocks DNS-rebinding

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    # ---------------------------------------------------------------- status / settings
    @app.get("/api/status")
    def status():
        s = config.load_settings()
        try:
            entry = config.model_entry(s)
        except KeyError as e:
            return {"assistant_name": s["assistant_name"], "model": None, "backend": {"ok": False, "error": str(e)}}
        try:
            b = engine.get(s)
            st = b.status()
        except llm.BackendError as e:
            st = {"ok": False, "error": str(e)}
        return {"assistant_name": s["assistant_name"], "model": entry, "backend": st,
                "system_prompt_mode": s.get("system_prompt_mode"), "lora": s.get("llama_cpp", {}).get("lora_path")}

    @app.get("/api/settings")
    def get_settings():
        return {"settings": config.load_settings(), "models": config.load_registry(),
                "revised_prompt": prompts.REVISED_PROMPT}

    @app.put("/api/settings")
    async def put_settings(request: Request):
        patch = await request.json()
        if "model" in patch and patch["model"] not in config.load_registry():
            raise HTTPException(400, "Unknown model")
        if "assistant_name" in patch:
            patch["assistant_name"] = (str(patch["assistant_name"]).strip() or "My AI")[:60]
        return {"settings": config.save_settings(patch)}

    # ---------------------------------------------------------------- chats
    @app.get("/api/chats")
    def list_chats():
        return store.list_chats()

    @app.post("/api/chats")
    def new_chat():
        return store.create_chat()

    @app.get("/api/chats/{cid}")
    def get_chat(cid: str):
        chat = store.get_chat(cid)
        if not chat:
            raise HTTPException(404, "Chat not found")
        return {**chat, "messages": store.list_messages(cid), "documents": [{k: v for k, v in d.items() if k != "stored_path"} for d in store.list_documents(cid)]}

    @app.patch("/api/chats/{cid}")
    async def rename_chat(cid: str, request: Request):
        body = await request.json()
        store.rename_chat(cid, str(body.get("title", "")).strip() or "Untitled")
        return {"ok": True}

    @app.delete("/api/chats/{cid}")
    def delete_chat(cid: str):
        for p in store.delete_chat(cid):
            Path(p).unlink(missing_ok=True)
        return {"ok": True}

    # ---------------------------------------------------------------- documents
    @app.post("/api/chats/{cid}/documents")
    async def upload(cid: str, file: UploadFile = File(...)):
        if not store.get_chat(cid):
            raise HTTPException(404, "Chat not found")
        name = Path(file.filename or "upload.txt").name
        safe = re.sub(r"[^\w.\-؀-ۿ ]", "_", name)[:120] or "upload"
        dest = config.UPLOAD_DIR / f"{uuid.uuid4().hex[:8]}_{safe}"
        size = 0
        with dest.open("wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > docs.MAX_UPLOAD_BYTES:
                    f.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, "File is larger than 50 MB")
                f.write(chunk)
        try:
            kind, units = await asyncio.to_thread(docs.extract_units, dest, name)
        except docs.UnsupportedFile as e:
            dest.unlink(missing_ok=True)
            raise HTTPException(415, str(e))
        except Exception as e:
            dest.unlink(missing_ok=True)
            raise HTTPException(422, f"Could not read this file: {type(e).__name__}: {e}")
        chunks = docs.chunk_units(units)
        return store.add_document(cid, name, str(dest), kind, chunks, len(units))

    @app.delete("/api/documents/{did}")
    def delete_document(did: str):
        d = store.get_document(did)
        if d:
            Path(d["stored_path"]).unlink(missing_ok=True)
            store.delete_document(did)
        return {"ok": True}

    # ---------------------------------------------------------------- generation
    def _sse(obj) -> bytes:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode()

    async def _generate(cid: str, request: Request):
        settings = config.load_settings()
        history = store.list_messages(cid)
        last_user = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
        ctx, used = docs.build_context(last_user, store.chat_chunks(cid),
                                       settings["documents"]["max_context_chars"], settings["documents"]["top_k"])
        messages = prompts.build_messages(settings, history, ctx)
        cancel = threading.Event()
        engine.cancels[cid] = cancel
        q: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def worker():
            acquired = engine.lock.acquire(timeout=600)
            try:
                if not acquired:
                    raise llm.BackendError("Another response is still being generated.")
                backend = engine.get(settings)
                for ev in backend.stream(messages, cancel):
                    loop.call_soon_threadsafe(q.put_nowait, ev)
            except llm.Cancelled:
                loop.call_soon_threadsafe(q.put_nowait, {"type": "stopped"})
            except Exception as e:  # report backend problems to the UI
                loop.call_soon_threadsafe(q.put_nowait, {"type": "error", "error": str(e)})
            finally:
                if acquired:
                    engine.lock.release()
                loop.call_soon_threadsafe(q.put_nowait, None)

        threading.Thread(target=worker, daemon=True).start()
        answer, thinking, meta = "", "", {"model": settings["model"], "prompt_mode": settings.get("system_prompt_mode"),
                                          "sources": sorted({f"{c['filename']}, {c['location']}" for c in used})}
        msg = store.add_message(cid, "assistant", "", {**meta, "pending": True})
        yield _sse({"type": "start", "message_id": msg["id"], "sources": meta["sources"]})
        try:
            while True:
                ev = await q.get()
                if ev is None:
                    break
                if ev["type"] == "token":
                    answer += ev["text"]
                elif ev["type"] == "thinking":
                    thinking += ev["text"]
                elif ev["type"] == "done":
                    meta["stats"] = ev["stats"]
                elif ev["type"] == "stopped":
                    meta["stopped"] = True
                elif ev["type"] == "error":
                    meta["error"] = ev["error"]
                yield _sse(ev)
        except asyncio.CancelledError:  # browser went away
            cancel.set()
            meta["stopped"] = True
            raise
        finally:
            if thinking:
                meta["thinking"] = thinking
            store.update_message(msg["id"], answer, meta)
            engine.cancels.pop(cid, None)
        yield _sse({"type": "end"})

    @app.post("/api/chats/{cid}/messages")
    async def send(cid: str, request: Request):
        chat = store.get_chat(cid)
        if not chat:
            raise HTTPException(404, "Chat not found")
        body = await request.json()
        content = str(body.get("content", "")).strip()
        if not content:
            raise HTTPException(400, "Empty message")
        if not store.list_messages(cid) and chat["title"] == "New chat":
            store.rename_chat(cid, re.sub(r"\s+", " ", content)[:60])
        store.add_message(cid, "user", content)
        return StreamingResponse(_generate(cid, request), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/chats/{cid}/regenerate")
    async def regenerate(cid: str, request: Request):
        msgs = store.list_messages(cid)
        if not msgs:
            raise HTTPException(400, "Nothing to regenerate")
        while msgs and msgs[-1]["role"] == "assistant":
            store.delete_message(msgs.pop()["id"])
        if not msgs:
            raise HTTPException(400, "Nothing to regenerate")
        return StreamingResponse(_generate(cid, request), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/chats/{cid}/stop")
    def stop(cid: str):
        ev = engine.cancels.get(cid)
        if ev:
            ev.set()
        return {"ok": True, "was_running": bool(ev)}

    # ---------------------------------------------------------------- project mode
    def _task(tid: str):
        t = agents.tasks.get(tid)
        if not t:
            raise HTTPException(404, "Task not found")
        return t

    @app.get("/api/tasks")
    def list_tasks():
        return sorted((agents.summary(t) for t in agents.tasks.values()), key=lambda x: -x["updated"])

    @app.post("/api/tasks")
    async def create_task(request: Request):
        body = await request.json()
        folder, instruction = str(body.get("folder", "")).strip(), str(body.get("instruction", "")).strip()
        if not folder or not instruction:
            raise HTTPException(400, "Folder and instruction are required.")
        try:
            t = await asyncio.to_thread(agents.create, folder, instruction, str(body.get("test_cmd", "")),
                                        config.load_settings(), body.get("title"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return agents.snapshot(t)

    @app.get("/api/tasks/{tid}")
    def get_task(tid: str):
        return agents.snapshot(_task(tid))

    @app.get("/api/tasks/{tid}/events")
    async def task_events(tid: str, request: Request, after: int = 0):
        t = _task(tid)
        last = request.headers.get("last-event-id")
        if last and last.isdigit():
            after = max(after, int(last))

        async def gen():
            nonlocal after
            yield b"retry: 1500\n\n"
            idle = 0.0
            while True:
                if await request.is_disconnected() or tid not in agents.tasks:
                    return
                evs = t.events_after(after)
                for ev in evs:
                    after = ev["seq"]
                    yield f"id: {ev['seq']}\nevent: ev\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode()
                if evs:
                    idle = 0.0
                else:
                    idle += 0.25
                    if idle >= 10:
                        idle = 0.0
                        yield b": keepalive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/tasks/{tid}/timeline")
    def task_timeline(tid: str, after: int = 0):
        return _task(tid).events_after(after)

    @app.get("/api/tasks/{tid}/changes")
    def task_changes(tid: str):
        t = _task(tid)
        return agents.changed_files(t)

    @app.get("/api/tasks/{tid}/diff")
    def task_diff(tid: str, path: str | None = None):
        t = _task(tid)
        try:
            return {"path": path, "diff": agents.file_diff(t, path) if path else agents.diff(t)}
        except ScopeError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/tasks/{tid}/stop")
    def task_stop(tid: str):
        agents.stop(_task(tid).id)
        return {"ok": True}

    @app.post("/api/tasks/{tid}/approve")
    async def task_approve(tid: str, request: Request):
        body = await request.json()
        try:
            agents.approve(_task(tid).id, bool(body.get("approved")))
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.post("/api/tasks/{tid}/resume")
    def task_resume(tid: str):
        try:
            agents.resume(_task(tid).id)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.post("/api/tasks/{tid}/message")
    async def task_message(tid: str, request: Request):
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "Empty message")
        try:
            agents.follow_up(_task(tid).id, text)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.post("/api/tasks/{tid}/apply")
    def task_apply(tid: str):
        res = agents.apply(_task(tid))
        if not res["ok"]:
            raise HTTPException(409, res)
        return res

    @app.delete("/api/tasks/{tid}")
    def task_delete(tid: str):
        agents.delete(_task(tid).id)
        return {"ok": True}

    @app.exception_handler(llm.BackendError)
    async def backend_error(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    return app


app = create_app() if __name__ != "__main__" else None
