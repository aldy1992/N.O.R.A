import asyncio
import faulthandler
import importlib
import json
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import jarvis_brain as _brain
from . import tts_engine as _tts
from . import world_data as _world
from .jarvis_brain import (
    BACKEND_DEBUG_LOGS,
    RUNTIME_CONFIG,
    TACTICAL_NOTES,
    WEATHER_CACHE,
    clear_all_memories,
    delete_memory_fact,
    fetch_weather,
    load_memories,
    load_longterm_memory,
    load_self_lessons,
    load_world_knowledge_cache,
    log_backend_event,
    process_jarvis_input,
    refresh_world_knowledge_snapshot,
    reset_conversation_context,
    save_memory_fact,
    save_runtime_config,
    warm_up_llm_connection,
)
from .system_control import (
    close_app_or_tab,
    get_system_telemetry,
    launch_windows_app,
    open_website,
    search_web,
)
from .tiktok_live import TIKTOK_BRIDGE
from .tts_engine import AVAILABLE_VOICES, DEFAULT_VOICE, clear_tts_state, get_elevenlabs_last_error, prewarm_tts, synthesize_speech

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(title="N.O.R.A. Neural Omniscient Robotic Assistant HUD API", version="10.0.0")


@app.on_event("startup")
async def on_startup():
    """Pre-warm the IPv4 TLS Keep-Alive connection, default female neural voice, and event-loop stall watchdog."""
    import asyncio
    faulthandler.enable(file=sys.stderr, all_threads=True)
    _beat = [time.monotonic()]

    async def _loop_heartbeat():
        while True:
            _beat[0] = time.monotonic()
            await asyncio.sleep(1.0)

    def _stall_watchdog():
        dumped = False
        while True:
            time.sleep(2.0)
            gap = time.monotonic() - _beat[0]
            if gap > 5.0 and not dumped:
                dumped = True
                print(f"[WATCHDOG] Event loop stalled for {gap:.1f}s! Thread tracebacks:", file=sys.stderr, flush=True)
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
            elif gap <= 2.0:
                dumped = False

    asyncio.create_task(_loop_heartbeat())
    threading.Thread(target=_stall_watchdog, daemon=True).start()
    asyncio.create_task(warm_up_llm_connection())
    async def _world_sync_loop():
        while True:
            try:
                await refresh_world_knowledge_snapshot(force=False)
            except Exception:
                pass
            await asyncio.sleep(1800)
    asyncio.create_task(_world_sync_loop())
    asyncio.create_task(_live_hot_reload_loop())
    TIKTOK_BRIDGE._ensure_worker()
    try:
        active_v = RUNTIME_CONFIG.get("voice", DEFAULT_VOICE)
        boot_txt = "Halo, aku Nora." if (str(active_v).startswith("id-") or str(active_v).startswith("elevenlabs:") or str(active_v).startswith("gemini:") or "Multilingual" in str(active_v)) else "Hello, I'm Nora."
        prewarm_tts(
            boot_txt,
            active_v,
            elevenlabs_api_key=RUNTIME_CONFIG.get("elevenlabs_api_key", ""),
            gemini_api_key=RUNTIME_CONFIG.get("api_key", ""),
        )
    except Exception:
        pass


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def disable_static_cache(request, call_next):
    """Prevent browser disk-cache mismatches on HTML/JS/CSS updates."""
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/js/") or p.startswith("/css/") or p.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


class ChatRequest(BaseModel):
    message: str


class MemoryRequest(BaseModel):
    fact: str


class ConfigUpdateRequest(BaseModel):
    provider: Optional[str] = None
    api_key: Optional[str] = None
    elevenlabs_api_key: Optional[str] = None
    model: Optional[str] = None
    ollama_url: Optional[str] = None
    ollama_model: Optional[str] = None
    voice: Optional[str] = None
    user_title: Optional[str] = None
    wake_word_enabled: Optional[bool] = None


class QuickActionRequest(BaseModel):
    action_type: str
    target: str


@app.get("/api/telemetry")
async def api_telemetry():
    """Return real-time Windows PC hardware telemetry and tactical notes."""
    data = await asyncio.to_thread(get_system_telemetry)
    data["weather"] = WEATHER_CACHE
    data["notes"] = TACTICAL_NOTES[:8]
    data["config"] = {
        "provider": RUNTIME_CONFIG["provider"],
        "voice": RUNTIME_CONFIG["voice"],
        "user_title": RUNTIME_CONFIG["user_title"],
        "has_api_key": bool(RUNTIME_CONFIG.get("api_key")),
    }
    return data


@app.get("/api/logs")
async def api_get_logs():
    """Return recent backend debug & error trace logs for copy-pasting."""
    return {"logs": BACKEND_DEBUG_LOGS[-60:]}


@app.post("/api/logs/clear")
async def api_clear_logs():
    """Clear backend debug logs."""
    BACKEND_DEBUG_LOGS.clear()
    log_backend_event("INFO", "LOG_SYSTEM", "Backend logs cleared by user.")
    return {"status": "CLEARED"}


@app.get("/api/weather")
async def api_weather(city: str = ""):
    """Fetch and cache real-time atmospheric weather data."""
    return await fetch_weather(city)


def _split_speech_chunks(text: str, max_len: int = 240, first_chunk_len: int = 115) -> list[str]:
    """Split a reply into speakable chunks, keeping chunk 0 short for instant audio start (~0.4s) while remaining chunks pre-fetch."""
    import re

    def _one(flat: str, limit_first: bool = False) -> list[str]:
        flat = re.sub(r"\s+", " ", flat or "").strip()
        if not flat:
            return []
        sents = [s for s in re.split(r"(?<=[.!?])\s+", flat) if s.strip()] or [flat]
        chunks: list[str] = []
        cur = ""
        for s in sents:
            t = s.strip()
            if not t:
                continue
            lim = first_chunk_len if (limit_first and not chunks) else max_len
            if len((cur + " " + t).strip()) <= lim:
                cur = (cur + " " + t).strip()
                continue
            if cur:
                chunks.append(cur)
            cur = ""
            lim = max_len
            while len(t) > lim:
                idx = t.rfind(" ", 0, lim)
                if idx < 60:
                    idx = lim
                chunks.append(t[:idx].strip())
                t = t[idx:].strip()
            cur = t
        if cur:
            chunks.append(cur)
        return chunks

    out: list[str] = []
    for i, para in enumerate(re.split(r"\n\s*\n", text or "")):
        out.extend(_one(para, limit_first=(i == 0 and not out)))
    return out


@app.post("/api/chat")
async def api_chat(req: ChatRequest):
    """Process voice or text directive, pre-warm first TTS chunk for instant playback, and return comprehensive Nora response."""
    TIKTOK_BRIDGE.note_local_activity()
    result = await process_jarvis_input(req.message)
    TIKTOK_BRIDGE.note_local_activity()
    if result.get("reply"):
        chunks = _split_speech_chunks(result["reply"], 150, first_chunk_len=105)
        result["tts_chunks"] = chunks
        if chunks:
            prewarm_tts(
                chunks[0],
                RUNTIME_CONFIG.get("voice", DEFAULT_VOICE),
                elevenlabs_api_key=RUNTIME_CONFIG.get("elevenlabs_api_key", ""),
                gemini_api_key=RUNTIME_CONFIG.get("api_key", ""),
            )
    return result


@app.post("/api/chat/reset")
async def api_chat_reset():
    """Reset active conversation history while keeping long-term AI memory."""
    reset_conversation_context()
    return {"status": "RESET"}


@app.get("/api/memory")
async def api_get_memory():
    """Return persistent long-term AI memories."""
    facts = load_memories()
    return {"count": len(facts), "memories": facts}


@app.post("/api/memory")
async def api_save_memory(req: MemoryRequest):
    """Manually commit a new persistent fact to long-term AI memory."""
    facts = save_memory_fact(req.fact)
    return {"status": "SAVED", "count": len(facts), "memories": facts}


@app.delete("/api/memory")
async def api_delete_memory(q: Optional[str] = Query(None)):
    """Delete matching memory entries by keyword, or clear all if q='*'."""
    if q == "*":
        clear_all_memories()
        return {"status": "CLEARED", "removed": "all", "memories": []}
    kept, removed = delete_memory_fact(q or "")
    return {"status": "UPDATED", "removed": removed, "memories": kept}


@app.get("/api/memory/brain")
async def api_get_brain_memory():
    """Inspect persistent cross-session conversation memory and live self-learned mistake corrections."""
    lt = load_longterm_memory()
    sl = load_self_lessons()
    return {
        "longterm": {
            "total_turns": lt.get("total_turns", 0),
            "archived_count": len(lt.get("archived_turns") or []),
            "remembered_facts": lt.get("remembered_facts") or [],
            "recent_archived": (lt.get("archived_turns") or [])[-12:],
            "episode_summaries": (lt.get("episode_summaries") or [])[-8:],
        },
        "self_learning": {
            "total_audited": sl.get("total_audited", 0),
            "total_issues_caught": sl.get("total_issues_caught", 0),
            "active_lessons": sl.get("lessons") or [],
            "recent_mistakes": (sl.get("mistake_log") or [])[-10:],
        },
    }


@app.post("/api/quick-action")
async def api_quick_action(req: QuickActionRequest):
    """Trigger quick HUD button actions (open app, open site, run search, close source tab)."""
    title = RUNTIME_CONFIG.get("user_title", "")
    t_sfx = f", {title}" if title else ""
    if req.action_type == "close_web_source":
        res = close_app_or_tab(req.target or "google")
        return {"reply": "", "action": res}
    if req.action_type == "app":
        res = launch_windows_app(req.target)
        reply = f"Launching {req.target.title()} right away{t_sfx}."
    elif req.action_type == "web":
        res = open_website(req.target)
        reply = f"Opening {res['name']} on your display{t_sfx}."
    else:
        res = search_web(req.target, engine="google")
        reply = f"Searching for {req.target}{t_sfx}."

    return {"reply": reply, "action": res}


@app.get("/api/tts")
async def api_tts(
    text: str = Query(..., min_length=1, max_length=4000),
    voice: Optional[str] = Query(None),
):
    """Synthesize British English neural voice using Microsoft Edge-TTS."""
    selected_voice = voice or RUNTIME_CONFIG.get("voice", DEFAULT_VOICE)
    try:
        audio_bytes = await synthesize_speech(
            text=text,
            voice=selected_voice,
            elevenlabs_api_key=RUNTIME_CONFIG.get("elevenlabs_api_key", ""),
            gemini_api_key=RUNTIME_CONFIG.get("api_key", ""),
        )
        if not audio_bytes:
            log_backend_event("ERROR", "TTS_ENGINE", f"Empty audio stream for voice={selected_voice}")
            return JSONResponse({"error": "No audio generated"}, status_code=500)
        return Response(
            content=audio_bytes,
            media_type="audio/wav" if audio_bytes[:4] == b"RIFF" else "audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        log_backend_event("ERROR", "TTS_ENGINE_EXCEPTION", str(exc), {"voice": selected_voice, "text": text[:80]})
        return JSONResponse({"error": str(exc)}, status_code=503)


@app.get("/api/world-knowledge")
async def api_get_world_knowledge():
    """Inspect latest world knowledge snapshot cached in Nora's brain."""
    return load_world_knowledge_cache()


@app.post("/api/world-knowledge/refresh")
async def api_refresh_world_knowledge():
    """Manually sync latest global & Indonesian news, tech, science, markets, and BMKG into Nora's brain."""
    return await refresh_world_knowledge_snapshot(force=True)


_BACKEND_WATCH_FILES = {
    "world_data": (BASE_DIR / "backend" / "world_data.py", _world),
    "tts_engine": (BASE_DIR / "backend" / "tts_engine.py", _tts),
    "jarvis_brain": (BASE_DIR / "backend" / "jarvis_brain.py", _brain),
}
_FRONTEND_CSS_FILE = FRONTEND_DIR / "css" / "hud.css"
_FRONTEND_PAGE_FILES = [
    FRONTEND_DIR / "index.html",
    FRONTEND_DIR / "js" / "app.js",
    FRONTEND_DIR / "js" / "hud_core.js",
    FRONTEND_DIR / "js" / "sfx.js",
]
_WATCH_MTIMES: Dict[str, int] = {}
_LAST_HOT_RELOAD: Dict[str, str] = {"backend": "none", "frontend": "none"}


def _sync_reloaded_refs() -> None:
    """Rebind module function globals inside main.py after in-place importlib.reload()."""
    for name in (
        "BACKEND_DEBUG_LOGS", "RUNTIME_CONFIG", "TACTICAL_NOTES", "WEATHER_CACHE",
        "clear_all_memories", "delete_memory_fact", "fetch_weather", "load_memories",
        "load_world_knowledge_cache", "load_longterm_memory", "load_self_lessons", "log_backend_event", "process_jarvis_input",
        "refresh_world_knowledge_snapshot", "reset_conversation_context",
        "save_memory_fact", "save_runtime_config", "warm_up_llm_connection",
    ):
        if hasattr(_brain, name):
            globals()[name] = getattr(_brain, name)
    for name in (
        "AVAILABLE_VOICES", "DEFAULT_VOICE", "clear_tts_state", "get_elevenlabs_last_error",
        "prewarm_tts", "synthesize_speech",
    ):
        if hasattr(_tts, name):
            globals()[name] = getattr(_tts, name)


def _perform_hot_reload(force: bool = False) -> Dict[str, List[str]]:
    reloaded_be: List[str] = []
    reloaded_fe: List[str] = []

    for mod_key, (fpath, mod_obj) in _BACKEND_WATCH_FILES.items():
        if not fpath.exists():
            continue
        mtime = fpath.stat().st_mtime_ns
        prev = _WATCH_MTIMES.get(str(fpath))
        if prev is None and not force:
            _WATCH_MTIMES[str(fpath)] = mtime
            continue
        if force or mtime != prev:
            try:
                src = fpath.read_text(encoding="utf-8")
                compile(src, str(fpath), "exec")
                importlib.reload(mod_obj)
                _WATCH_MTIMES[str(fpath)] = mtime
                reloaded_be.append(mod_key)
            except Exception as exc:
                _LAST_HOT_RELOAD["backend"] = f"error:{mod_key}:{type(exc).__name__}"

    if reloaded_be:
        _sync_reloaded_refs()
        _LAST_HOT_RELOAD["backend"] = ",".join(reloaded_be)
        log_backend_event("INFO", "HOT_RELOAD", f"Live backend modules reloaded without restart: {', '.join(reloaded_be)}")

    if _FRONTEND_CSS_FILE.exists():
        css_m = _FRONTEND_CSS_FILE.stat().st_mtime_ns
        prev_c = _WATCH_MTIMES.get(str(_FRONTEND_CSS_FILE))
        if prev_c is None and not force:
            _WATCH_MTIMES[str(_FRONTEND_CSS_FILE)] = css_m
        elif prev_c is not None and css_m != prev_c:
            _WATCH_MTIMES[str(_FRONTEND_CSS_FILE)] = css_m
            reloaded_fe.append("css")
            TIKTOK_BRIDGE._broadcast("frontend_reload", {"kind": "css", "v": int(css_m // 1000000)})

    page_changed = False
    for pfile in _FRONTEND_PAGE_FILES:
        if not pfile.exists():
            continue
        pm = pfile.stat().st_mtime_ns
        prev_p = _WATCH_MTIMES.get(str(pfile))
        if prev_p is None and not force:
            _WATCH_MTIMES[str(pfile)] = pm
        elif prev_p is not None and pm != prev_p:
            _WATCH_MTIMES[str(pfile)] = pm
            page_changed = True
            reloaded_fe.append(pfile.name)

    if page_changed:
        _LAST_HOT_RELOAD["frontend"] = ",".join(reloaded_fe)
        TIKTOK_BRIDGE._broadcast("frontend_reload", {"kind": "page", "v": int(time.time() * 1000)})
    elif reloaded_fe:
        _LAST_HOT_RELOAD["frontend"] = ",".join(reloaded_fe)

    return {"backend": reloaded_be, "frontend": reloaded_fe}


async def _live_hot_reload_loop() -> None:
    await asyncio.sleep(1.0)
    _perform_hot_reload(force=False)
    while True:
        try:
            _perform_hot_reload(force=False)
        except Exception:
            pass
        await asyncio.sleep(1.5)


@app.get("/api/hot-reload")
async def api_hot_reload_status():
    return {"status": "WATCHING", "last": _LAST_HOT_RELOAD, "tiktok_status": TIKTOK_BRIDGE.status}


@app.get("/api/music/status")
async def api_music_status():
    st = _tts.set_lofi_background()
    st["clients"] = len(TIKTOK_BRIDGE._sse_clients)
    return st


@app.post("/api/hot-reload")
async def api_trigger_hot_reload():
    res = _perform_hot_reload(force=True)
    return {"status": "RELOADED", "reloaded": res, "tiktok_status": TIKTOK_BRIDGE.status}


@app.get("/api/config")
async def api_get_config():
    """Return current AI core and voice settings."""
    return {
        "provider": RUNTIME_CONFIG["provider"],
        "model": RUNTIME_CONFIG["model"],
        "ollama_url": RUNTIME_CONFIG["ollama_url"],
        "ollama_model": RUNTIME_CONFIG["ollama_model"],
        "voice": RUNTIME_CONFIG["voice"],
        "user_title": RUNTIME_CONFIG["user_title"],
        "wake_word_enabled": RUNTIME_CONFIG["wake_word_enabled"],
        "has_api_key": bool(RUNTIME_CONFIG.get("api_key")),
        "has_elevenlabs_key": bool(RUNTIME_CONFIG.get("elevenlabs_api_key")),
        "elevenlabs_error": get_elevenlabs_last_error(),
        "available_voices": AVAILABLE_VOICES,
    }


@app.post("/api/config")
async def api_update_config(req: ConfigUpdateRequest):
    """Update AI Brain provider, API keys, voice selection, or user title."""
    for field, value in req.model_dump(exclude_none=True).items():
        if field in ("api_key", "elevenlabs_api_key") and value == "***KEEP***":
            continue
        RUNTIME_CONFIG[field] = value
    clear_tts_state()
    save_runtime_config()
    log_backend_event("INFO", "CONFIG_UPDATE", f"Provider set to {RUNTIME_CONFIG['provider']}, Voice={RUNTIME_CONFIG['voice']} (saved to disk)")
    return {"status": "UPDATED", "config": await api_get_config()}


class TikTokStartRequest(BaseModel):
    username: str
    stream_context: str = ""
    auto_reply: bool = True
    read_gifts: bool = True
    read_follows: bool = False
    euler_api_key: str = ""


class TikTokSettingsRequest(BaseModel):
    stream_context: Optional[str] = None
    auto_reply: Optional[bool] = None
    read_gifts: Optional[bool] = None


class TikTokSimulateRequest(BaseModel):
    viewer_name: str = "Kak Rina"
    comment: str = ""
    gift_name: str = ""
    gift_count: int = 1
    stream_context: Optional[str] = None


@app.get("/api/tiktok/status")
async def api_tiktok_status():
    return TIKTOK_BRIDGE.snapshot()


@app.post("/api/tiktok/start")
async def api_tiktok_start(req: TikTokStartRequest):
    try:
        return await TIKTOK_BRIDGE.start(
            username=req.username,
            stream_context=req.stream_context,
            auto_reply=req.auto_reply,
            read_gifts=req.read_gifts,
            read_follows=req.read_follows,
            euler_api_key=req.euler_api_key,
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/tiktok/stop")
async def api_tiktok_stop():
    return await TIKTOK_BRIDGE.stop()


@app.post("/api/tiktok/settings")
async def api_tiktok_settings(req: TikTokSettingsRequest):
    return TIKTOK_BRIDGE.update_settings(
        stream_context=req.stream_context,
        auto_reply=req.auto_reply,
        read_gifts=req.read_gifts,
    )


@app.post("/api/tiktok/simulate")
async def api_tiktok_simulate(req: TikTokSimulateRequest):
    return TIKTOK_BRIDGE.simulate(
        viewer_name=req.viewer_name,
        comment=req.comment,
        gift_name=req.gift_name,
        gift_count=req.gift_count,
        stream_context=req.stream_context,
    )


@app.get("/api/tiktok/events")
async def api_tiktok_events(request: Request):
    """Server-Sent Events stream delivering real-time TikTok Live comments, gifts, and N.O.R.A. Indonesian host replies."""
    q = TIKTOK_BRIDGE.subscribe()

    async def event_stream():
        idle_ticks = 0
        try:
            init_payload = json.dumps(TIKTOK_BRIDGE.snapshot())
            yield f"event: tiktok_status\ndata: {init_payload}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=1.5)
                    idle_ticks = 0
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                except asyncio.TimeoutError:
                    if await request.is_disconnected():
                        break
                    idle_ticks += 1
                    if idle_ticks >= 6:
                        idle_ticks = 0
                        yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            TIKTOK_BRIDGE.unsubscribe(q)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# Mount frontend static assets
if (FRONTEND_DIR / "css").exists():
    app.mount("/css", StaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
if (FRONTEND_DIR / "js").exists():
    app.mount("/js", StaticFiles(directory=str(FRONTEND_DIR / "js")), name="js")
if (FRONTEND_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR / "assets")), name="assets")


@app.get("/")
async def serve_hud():
    """Serve the main Sci-Fi HUD interface."""
    return FileResponse(str(FRONTEND_DIR / "index.html"))
