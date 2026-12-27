import asyncio
import json
import re
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

import httpx
from TikTokLive import TikTokLiveClient
from TikTokLive.client.errors import SignatureRateLimitError
from TikTokLive.client.web.web_settings import WebDefaults
from TikTokLive.events import (
    CommentEvent,
    ConnectEvent,
    DisconnectEvent,
    FollowEvent,
    GiftEvent,
    JoinEvent,
    LiveEndEvent,
    LivePauseEvent,
    LiveUnpauseEvent,
    RoomUserSeqEvent,
)

from . import jarvis_brain as _brain
from . import tts_engine as _tts
from .jarvis_brain import (
    RUNTIME_CONFIG,
    format_spoken_viewer_name,
    generate_tiktok_host_reply,
    log_backend_event,
    save_runtime_config,
)
from .tts_engine import DEFAULT_VOICE, normalize_tts_pronunciation, prewarm_tts

VIEWER_MEMORY_FILE = Path(__file__).resolve().parent / "tiktok_viewer_memory.json"
_MAX_VIEWER_PROFILES = 1000
_MAX_TURNS_PER_VIEWER = 40  # Keep deeper cross-live conversation history per viewer

_IDLE_CTA_SEC = 45.0      # <1 minute: invite viewers to chat & test Nora in comments
_IDLE_GIFT_SEC = 120.0    # 2 minutes: remind viewers about gifts for developing the AI
_IDLE_INTRO_SEC = 120.0   # 2 minutes: remind viewers Nora is a fully automated AI built from multiple programming languages
_IDLE_MIN_GAP_SEC = 16.0  # minimum spacing between consecutive idle announcements
_JOIN_GREET_COOLDOWN_SEC = 25.0  # greet re-entering viewers again after 25 seconds
_JOIN_MIN_GAP_SEC = 1.2   # greet new joiners within ~1s
_JOIN_STAY_CONFIRM_SEC = 0.0  # instant join greeting without artificial wait
_VIEWER_POLL_INTERVAL_SEC = 8.0  # fallback silent room viewer count sync interval

_IDLE_INTRO_SCRIPTS = [
    (
        "Halo teman-teman yang baru bergabung, aku Nora, host live berbasis kecerdasan buatan yang dibuat oleh kreator. "
        "Semua yang kalian lihat di siaran ini—mulai dari suara, gerakan, hingga balasan komentar—berjalan otomatis sepenuhnya tanpa bantuan manusia, dan dibangun dari beberapa bahasa pemrograman."
    ),
    (
        "Selamat datang ya di siaran N.O.R.A. Sebagai informasi, aku adalah host AI yang dirakit menggunakan beberapa bahasa pemrograman seperti Python, JavaScript, HTML, dan CSS, sehingga seluruh interaksiku di layar berjalan otomatis tanpa campur tangan manusia."
    ),
]

_IDLE_CTA_SCRIPTS = [
    (
        "Buat teman-teman yang baru mampir, yuk sapa aku di kolom komentar! Kamu bebas nanya apa saja, tukar pikiran, atau curhat ringan bareng aku."
    ),
    (
        "Kalau lagi ada hal yang pengen ditanyain atau diceritakan hari ini, tulis aja di komentar ya. Aku senang banget bisa dengerin dan jawab satu per satu."
    ),
]

_IDLE_GIFT_SCRIPTS = [
    (
        "Terima kasih banyak ya sudah betah menemani siaran ini. Kalau obrolan kita terasa menyenangkan, dukungan gift dari kalian sangat berarti buat pengembangan Nora."
    ),
    (
        "Makasih banyak atas perhatian dan waktunya ya, teman-teman. Dukungan gift dari kalian bikin aku makin semangat untuk terus berkembang dan menemani lebih baik lagi."
    ),
]


def _parse_tiktok_target(raw_input: str) -> Tuple[str, Optional[int]]:
    """Accept @username, username, full https://www.tiktok.com/@username/live URL, or numeric room_id."""
    raw = (raw_input or "").strip()
    if not raw:
        return ("", None)
    if raw.isdigit() and len(raw) >= 12:
        return (raw, int(raw))
    m_url = re.search(r"tiktok\.com/@([a-zA-Z0-9_.]{2,32})", raw, flags=re.IGNORECASE)
    if m_url:
        return (m_url.group(1).lower(), None)
    cleaned = raw.lstrip("@").split("?")[0].split("/")[0].strip().lower()
    return (cleaned, None)


def _split_tts_chunks(text: str, max_len: int = 150) -> List[str]:
    """Split multi-sentence replies cleanly so chunk 0 synthesizes ~<=1s while next chunks pre-fetch in background."""
    flat = " ".join((text or "").split()).strip()
    if not flat:
        return []
    if len(flat) <= max_len:
        return [flat]
    sents = re.split(r"(?<=[.!?])\s+", flat)
    chunks: List[str] = []
    cur = ""
    for s in sents:
        t = s.strip()
        if not t:
            continue
        if len((cur + " " + t).strip()) <= max_len:
            cur = (cur + " " + t).strip()
            continue
        if cur:
            chunks.append(cur)
            cur = ""
        while len(t) > max_len:
            cut = max(t.rfind(", ", 0, max_len), t.rfind("; ", 0, max_len), t.rfind(" — ", 0, max_len))
            if cut < 80:
                cut = t.rfind(" ", 0, max_len)
            if cut < 60:
                cut = max_len
            else:
                cut += 1
            chunks.append(t[:cut].strip())
            t = t[cut:].strip()
        cur = t
    if cur:
        chunks.append(cur)
    return chunks or [flat]


def _extract_user_info(user_obj: Any) -> Tuple[str, str]:
    if not user_obj:
        return ("Penonton", "penonton")
    nick = (
        getattr(user_obj, "nick_name", None)
        or getattr(user_obj, "nickname", None)
        or getattr(user_obj, "unique_id", None)
        or getattr(user_obj, "username", None)
        or "Penonton"
    )
    uid = (
        getattr(user_obj, "unique_id", None)
        or getattr(user_obj, "display_id", None)
        or getattr(user_obj, "username", None)
        or nick
    )
    return (str(nick).strip() or "Penonton", str(uid).strip() or "penonton")


async def _fetch_webcast_room_state(room_id: int) -> Dict[str, Any]:
    """Fetch public webcast room/info without consuming Euler sign quota."""
    if not room_id:
        return {}
    url = f"https://webcast.tiktok.com/webcast/room/info/?aid=1988&room_id={room_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=5.0) as hc:
            resp = await hc.get(url, headers=headers)
        if resp.status_code == 200 and resp.text:
            return (resp.json() or {}).get("data") or {}
    except Exception:
        pass
    return {}


def _is_noise_comment(text: str) -> bool:
    clean = re.sub(r"[\s\W_]+", "", (text or ""), flags=re.UNICODE)
    if len(clean) < 2:
        return True
    low = text.strip().lower()
    if low in {"up", "tes", "test", "cek", "absen", "wkwk", "wkwkwk", "haha", "ok", "oke"} and len(low) <= 4:
        return False  # Brief hellos/tes can still be answered if queue is quiet
    return False


class TikTokLiveBridge:
    """Manages real-time TikTok Live chat/gift ingestion and natural Indonesian AI host replies."""

    def __init__(self) -> None:
        self.client: Optional[TikTokLiveClient] = None
        self.client_task: Optional[asyncio.Task] = None
        self.worker_task: Optional[asyncio.Task] = None
        self.status: str = "offline"  # offline | connecting | waiting | live | error
        self.status_message: str = "Siap disambungkan ke TikTok Live (masukkan @username lalu klik CONNECT LIVE)"
        self.username: str = str(RUNTIME_CONFIG.get("tiktok_username") or "").strip().lstrip("@")
        self.room_id: Optional[int] = None
        self.stream_context: str = str(RUNTIME_CONFIG.get("tiktok_context") or "").strip()
        self.auto_reply: bool = bool(RUNTIME_CONFIG.get("tiktok_auto_reply", True))
        self.read_gifts: bool = bool(RUNTIME_CONFIG.get("tiktok_read_gifts", True))
        self.read_follows: bool = False
        self.stats: Dict[str, int] = {"comments": 0, "gifts": 0, "replies": 0}
        self.recent_events: Deque[Dict[str, Any]] = deque(maxlen=40)
        self.recent_host_turns: Deque[str] = deque(maxlen=6)
        self._dedup_cache: Dict[str, float] = {}
        self._gift_queue: Deque[Dict[str, Any]] = deque(maxlen=8)
        self._chat_queue: Deque[Dict[str, Any]] = deque(maxlen=8)
        self._join_queue: Deque[Dict[str, Any]] = deque(maxlen=4)
        self._greeted_joiners: Dict[str, float] = {}
        self._last_join_greet_at: float = 0.0
        self.viewer_count: int = 0
        self._viewer_count_known: bool = False
        self._viewer_count_at: float = 0.0
        self._last_viewer_poll_at: float = 0.0
        self._queue_wakeup: Optional[asyncio.Event] = None
        self._sse_clients: Set[asyncio.Queue] = set()
        self._stop_requested: bool = False
        now_m = time.monotonic()
        self._last_viewer_chat_at: float = now_m
        self._next_intro_at: float = now_m + 90.0
        self._next_cta_at: float = now_m + _IDLE_CTA_SEC
        self._next_gift_at: float = now_m + _IDLE_GIFT_SEC
        self._last_idle_spoken_at: float = 0.0
        self._idle_idx: Dict[str, int] = {"intro": 0, "cta": 0, "gift": 0}
        self.viewer_profiles: Dict[str, Dict[str, Any]] = self._load_viewer_memory()

    @staticmethod
    def _viewer_key(unique_id: str, nickname: str) -> str:
        uid = re.sub(r"[^a-z0-9_.]", "", (unique_id or "").strip().lstrip("@").lower())
        if uid and uid not in ("penonton", "viewer"):
            return f"uid:{uid}"
        nick = re.sub(r"[^a-z0-9]", "", (nickname or "").strip().lower())
        return f"nick:{nick or 'penonton'}"

    def _load_viewer_memory(self) -> Dict[str, Dict[str, Any]]:
        try:
            if VIEWER_MEMORY_FILE.exists():
                raw = json.loads(VIEWER_MEMORY_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
        except Exception:
            pass
        return {}

    def _save_viewer_memory(self) -> None:
        try:
            if len(self.viewer_profiles) > _MAX_VIEWER_PROFILES:
                ordered = sorted(
                    self.viewer_profiles.items(),
                    key=lambda kv: float((kv[1] or {}).get("last_seen") or 0),
                    reverse=True,
                )[:_MAX_VIEWER_PROFILES]
                self.viewer_profiles = dict(ordered)
            payload = json.dumps(self.viewer_profiles, indent=2, ensure_ascii=False)
            import threading
            threading.Thread(
                target=lambda: VIEWER_MEMORY_FILE.write_text(payload, encoding="utf-8"),
                daemon=True,
            ).start()
        except Exception:
            pass

    def _get_viewer_context(self, unique_id: str, nickname: str) -> Tuple[str, List[Dict[str, str]], int]:
        v_key = self._viewer_key(unique_id, nickname)
        prof = self.viewer_profiles.get(v_key) or {}
        turns = list(prof.get("turns") or [])
        count = int(prof.get("interaction_count") or 0)
        return (v_key, turns, count)

    def _record_viewer_turn(
        self,
        v_key: str,
        nickname: str,
        unique_id: str,
        viewer_msg: str,
        nora_reply: str,
    ) -> None:
        now_ts = time.time()
        prof = self.viewer_profiles.get(v_key) or {
            "spoken_name": format_spoken_viewer_name(nickname, unique_id),
            "unique_id": unique_id,
            "interaction_count": 0,
            "first_seen": now_ts,
            "last_seen": now_ts,
            "turns": [],
        }
        prof["spoken_name"] = format_spoken_viewer_name(nickname, unique_id)
        if unique_id:
            prof["unique_id"] = unique_id
        prof["interaction_count"] = int(prof.get("interaction_count") or 0) + 1
        prof["last_seen"] = now_ts
        turns = list(prof.get("turns") or [])
        turns.append({"role": "viewer", "text": viewer_msg[:300], "ts": now_ts})
        turns.append({"role": "nora", "text": nora_reply[:360], "ts": now_ts})
        prof["turns"] = turns[-_MAX_TURNS_PER_VIEWER:]
        self.viewer_profiles[v_key] = prof
        self._save_viewer_memory()

    def snapshot(self, include_events: bool = True) -> Dict[str, Any]:
        snap: Dict[str, Any] = {
            "status": self.status,
            "status_message": self.status_message,
            "username": self.username,
            "room_id": self.room_id,
            "stream_context": self.stream_context,
            "auto_reply": self.auto_reply,
            "read_gifts": self.read_gifts,
            "read_follows": self.read_follows,
            "stats": dict(self.stats),
            "viewer_count": int(getattr(self, "viewer_count", 0)),
            "queued": len(self._gift_queue) + len(self._chat_queue),
            "has_euler_key": bool((RUNTIME_CONFIG.get("euler_api_key") or "").strip()),
        }
        if include_events:
            snap["recent_events"] = list(self.recent_events)[-15:]
        return snap

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=60)
        was_empty = len(self._sse_clients) == 0
        self._sse_clients.add(q)
        self._ensure_worker()
        if was_empty and self.status != "live":
            self._reset_idle_timers(reset_gift=True)
        try:
            _tts.set_lofi_background(enabled=True)
        except Exception:
            pass
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._sse_clients.discard(q)
        if not self._sse_clients:
            try:
                _tts.set_lofi_background(enabled=False)
            except Exception:
                pass

    def _broadcast(self, event_name: str, payload: Dict[str, Any]) -> None:
        safe_payload = dict(payload)
        safe_payload.pop("recent_events", None)
        msg = {"event": event_name, "data": safe_payload, "ts": time.time()}
        if event_name != "tiktok_status":
            self.recent_events.append(msg)
        for q in list(self._sse_clients):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                pass

    def _ensure_worker(self) -> None:
        if self._queue_wakeup is None:
            self._queue_wakeup = asyncio.Event()
        if self.worker_task is None or self.worker_task.done():
            self.worker_task = asyncio.create_task(self._reply_worker())

    def _enqueue_event(self, ev: Dict[str, Any]) -> None:
        self._ensure_worker()
        if not self.auto_reply:
            return
        if ev["kind"] == "gift":
            self._gift_queue.append(ev)
        elif ev["kind"] == "join":
            if not hasattr(self, "_join_queue"):
                self._join_queue = deque(maxlen=4)
            self._join_queue.append(ev)
        else:
            # Drop stale comments if stream floods so Nora replies to fresh chat
            self._chat_queue.append(ev)
        if self._queue_wakeup:
            self._queue_wakeup.set()

    def _reset_idle_timers(self, now_m: Optional[float] = None, reset_gift: bool = False) -> None:
        t = now_m if now_m is not None else time.monotonic()
        self._last_viewer_chat_at = t
        self._next_cta_at = t + _IDLE_CTA_SEC
        if reset_gift:
            self._next_intro_at = t + 90.0
            self._next_gift_at = t + _IDLE_GIFT_SEC

    def note_local_activity(self) -> None:
        """Pause and reschedule 1m chat CTA cleanly when the user interacts locally via /api/chat."""
        self._reset_idle_timers(reset_gift=False)

    def _update_viewer_count(self, count: Optional[int], source: str = "ws") -> None:
        if count is None:
            return
        try:
            val = max(0, int(count))
        except Exception:
            return
        prev = int(getattr(self, "viewer_count", 0))
        was_known = bool(getattr(self, "_viewer_count_known", False))
        now_m = time.monotonic()
        self.viewer_count = val
        self._viewer_count_known = True
        self._viewer_count_at = now_m
        if not was_known or prev != val:
            log_backend_event("INFO", "TIKTOK_VIEWERS", f"Live viewers watching = {val} (via {source})")
            if prev == 0 and val >= 1:
                # When a viewer stays after an empty room, let CTA respond promptly without full wait
                self._next_cta_at = min(float(getattr(self, "_next_cta_at", now_m + _IDLE_CTA_SEC)), now_m + 18.0)
            self._broadcast("tiktok_status", self.snapshot(include_events=False))

    async def _refresh_live_viewer_count(self, force: bool = False) -> int:
        if self.status != "live" or not self.room_id:
            return int(getattr(self, "viewer_count", 0))
        now_m = time.monotonic()
        last_poll = float(getattr(self, "_last_viewer_poll_at", 0.0))
        last_ws = float(getattr(self, "_viewer_count_at", 0.0))
        if not force and (now_m - last_poll) < _VIEWER_POLL_INTERVAL_SEC:
            return int(getattr(self, "viewer_count", 0))
        if not force and bool(getattr(self, "_viewer_count_known", False)) and (now_m - last_ws) < _VIEWER_POLL_INTERVAL_SEC:
            return int(getattr(self, "viewer_count", 0))
        self._last_viewer_poll_at = now_m
        try:
            ri = await asyncio.wait_for(_fetch_webcast_room_state(int(self.room_id)), timeout=4.0)
            if isinstance(ri, dict) and "user_count" in ri:
                self._update_viewer_count(ri.get("user_count"), source="room_info")
        except Exception:
            pass
        return int(getattr(self, "viewer_count", 0))

    def _next_due_idle_announcement(self, now_m: float) -> Optional[Tuple[str, str]]:
        if not self.auto_reply:
            return None
        if self.status != "live":
            return None
        if int(getattr(self, "viewer_count", 0)) < 1:
            return None
        if self._gift_queue or self._chat_queue or getattr(self, "_join_queue", None):
            return None
        if (now_m - self._last_viewer_chat_at) < 10.0:
            return None
        last_activity = max(self._last_viewer_chat_at, self._last_idle_spoken_at or 0.0)
        force_max_silence = (now_m - last_activity) >= 48.0
        if not force_max_silence and self._last_idle_spoken_at and (now_m - self._last_idle_spoken_at) < _IDLE_MIN_GAP_SEC:
            return None

        try:
            intro_scripts, cta_scripts, gift_scripts = _brain.get_tiktok_idle_scripts()
        except Exception:
            intro_scripts, cta_scripts, gift_scripts = _IDLE_INTRO_SCRIPTS, _IDLE_CTA_SCRIPTS, _IDLE_GIFT_SCRIPTS

        if now_m >= self._next_gift_at:
            idx = self._idle_idx["gift"] % len(gift_scripts)
            self._idle_idx["gift"] += 1
            self._next_gift_at = now_m + _IDLE_GIFT_SEC
            self._last_idle_spoken_at = now_m
            return ("gift_reminder", gift_scripts[idx])
        if now_m >= self._next_intro_at:
            idx = self._idle_idx["intro"] % len(intro_scripts)
            self._idle_idx["intro"] += 1
            self._next_intro_at = now_m + _IDLE_INTRO_SEC
            self._last_idle_spoken_at = now_m
            return ("ai_intro", intro_scripts[idx])
        if now_m >= self._next_cta_at or force_max_silence:
            idx = self._idle_idx["cta"] % len(cta_scripts)
            self._idle_idx["cta"] += 1
            self._next_cta_at = now_m + _IDLE_CTA_SEC
            self._last_idle_spoken_at = now_m
            return ("chat_cta", cta_scripts[idx])
        return None

    async def _precache_first_chunk(self, reply_text: str) -> List[str]:
        spoken_clean = _tts.normalize_tts_pronunciation(reply_text)
        tts_chunks = _split_tts_chunks(spoken_clean)
        if tts_chunks:
            try:
                await asyncio.wait_for(
                    _tts.synthesize_speech(
                        tts_chunks[0],
                        _brain.RUNTIME_CONFIG.get("voice", _tts.DEFAULT_VOICE),
                        elevenlabs_api_key=_brain.RUNTIME_CONFIG.get("elevenlabs_api_key", ""),
                        gemini_api_key=_brain.RUNTIME_CONFIG.get("api_key", ""),
                    ),
                    timeout=6.0,
                )
            except Exception:
                pass
        return tts_chunks

    def _broadcast_spoken_host_message(
        self,
        *,
        ev_id: str,
        kind: str,
        viewer: str,
        handle: str,
        comment: str,
        reply_text: str,
        provider: str,
        gift_name: str = "",
        gift_count: int = 1,
        precomputed_chunks: Optional[List[str]] = None,
    ) -> None:
        spoken_clean = _tts.normalize_tts_pronunciation(reply_text)
        tts_chunks = precomputed_chunks if precomputed_chunks is not None else _split_tts_chunks(spoken_clean)
        if tts_chunks and precomputed_chunks is None:
            _tts.prewarm_tts(
                tts_chunks[0],
                _brain.RUNTIME_CONFIG.get("voice", _tts.DEFAULT_VOICE),
                elevenlabs_api_key=_brain.RUNTIME_CONFIG.get("elevenlabs_api_key", ""),
                gemini_api_key=_brain.RUNTIME_CONFIG.get("api_key", ""),
            )
        self._broadcast(
            "tiktok_reply",
            {
                "id": ev_id,
                "kind": kind,
                "viewer": viewer,
                "handle": handle,
                "comment": comment,
                "gift_name": gift_name,
                "gift_count": gift_count,
                "reply": spoken_clean,
                "provider": provider,
                "tts_chunks": tts_chunks,
                "stats": dict(self.stats),
            },
        )

    async def _reply_worker(self) -> None:
        while True:
            try:
                join_q = getattr(self, "_join_queue", None)
                if not self._gift_queue and not self._chat_queue:
                    if join_q and (time.monotonic() - float(getattr(self, "_last_join_greet_at", 0.0))) >= _JOIN_MIN_GAP_SEC:
                        j_item = join_q.popleft()
                        try:
                            j_text = _brain.generate_tiktok_join_greeting(j_item.get("unique_id", ""), j_item.get("nickname", ""))
                        except Exception:
                            j_uname = j_item.get("unique_id") or j_item.get("nickname") or "Teman"
                            j_text = f"Halo {j_uname}, terima kasih dan selamat bergabung di live ini ya."
                        self._last_join_greet_at = time.monotonic()
                        self._last_idle_spoken_at = self._last_join_greet_at
                        self._reset_idle_timers(now_m=self._last_join_greet_at, reset_gift=False)
                        _brain.log_backend_event("INFO", "TIKTOK_JOIN_GREET", f"@{j_item.get('unique_id') or j_item.get('nickname')}: {j_text[:90]}")
                        # Fire prewarm_tts + SSE simultaneously so browser plays immediately (~0.7s) without double wait
                        self._broadcast_spoken_host_message(
                            ev_id=j_item["id"],
                            kind="join",
                            viewer=j_item.get("unique_id") or j_item.get("nickname") or "Penonton",
                            handle=j_item.get("unique_id", ""),
                            comment="[baru bergabung]",
                            reply_text=j_text,
                            provider="NORA JOIN HOST",
                        )
                        await asyncio.sleep(0.15)
                        continue

                    if self.status == "live":
                        await self._refresh_live_viewer_count(force=not bool(getattr(self, "_viewer_count_known", False)))

                    idle_due = self._next_due_idle_announcement(time.monotonic())
                    if idle_due:
                        idle_kind, idle_text = idle_due
                        _brain.log_backend_event("INFO", "TIKTOK_IDLE_HOST", f"{idle_kind}: {idle_text[:90]}")
                        self._broadcast_spoken_host_message(
                            ev_id=uuid.uuid4().hex[:10],
                            kind="announcement",
                            viewer="N.O.R.A. AI HOST",
                            handle="nora_ai_host",
                            comment=f"[{idle_kind}]",
                            reply_text=idle_text,
                            provider="NORA AUTO HOST",
                        )
                        await asyncio.sleep(0.25)
                        continue
                    wait_to = 0.6 if join_q else 2.0
                    if self._queue_wakeup:
                        self._queue_wakeup.clear()
                        try:
                            await asyncio.wait_for(self._queue_wakeup.wait(), timeout=wait_to)
                        except asyncio.TimeoutError:
                            pass
                    else:
                        await asyncio.sleep(0.25)
                    continue

                item = self._gift_queue.popleft() if self._gift_queue else self._chat_queue.pop()
                # When bursting chat, clear older redundant chat backlog cleanly after grabbing freshest
                if item["kind"] == "comment" and len(self._chat_queue) > 3:
                    while len(self._chat_queue) > 2:
                        self._chat_queue.popleft()

                v_key, v_turns, v_count = self._get_viewer_context(item.get("unique_id", ""), item["nickname"])
                viewer_msg_raw = (
                    item.get("comment", "")
                    if item["kind"] == "comment"
                    else f"[mengirim gift {item.get('gift_count', 1)}x {item.get('gift_name', 'Gift')}]"
                    if item["kind"] == "gift"
                    else "[baru saja follow]"
                )
                prov, reply_text = await _brain.generate_tiktok_host_reply(
                    event_kind=item["kind"],
                    viewer_name=item["nickname"],
                    comment_text=item.get("comment", ""),
                    gift_name=item.get("gift_name", ""),
                    gift_count=item.get("gift_count", 1),
                    stream_context=self.stream_context,
                    recent_turns=list(self.recent_host_turns),
                    unique_id=item.get("unique_id", ""),
                    viewer_turns=v_turns,
                    viewer_interaction_count=v_count,
                )
                self.stats["replies"] += 1
                self._record_viewer_turn(v_key, item["nickname"], item.get("unique_id", ""), viewer_msg_raw, reply_text)
                try:
                    _brain.record_longterm_conversation(
                        source="tiktok",
                        speaker=item["nickname"],
                        user_msg=viewer_msg_raw,
                        nora_reply=reply_text,
                        route=prov,
                    )
                except Exception:
                    pass
                self.recent_host_turns.append(f"{item['nickname']}: {item.get('comment') or item.get('gift_name', '')} -> Nora: {reply_text[:160]}")
                self._reset_idle_timers(reset_gift=(item["kind"] == "gift"))

                self._broadcast_spoken_host_message(
                    ev_id=item["id"],
                    kind=item["kind"],
                    viewer=item["nickname"],
                    handle=item["unique_id"],
                    comment=item.get("comment", ""),
                    gift_name=item.get("gift_name", ""),
                    gift_count=item.get("gift_count", 1),
                    reply_text=reply_text,
                    provider=prov,
                )
                # Pace briefly so back-to-back comments start fast (~0.15s)
                await asyncio.sleep(0.15)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log_backend_event("WARN", "TIKTOK_WORKER", f"Reply worker error: {exc}")
                await asyncio.sleep(0.5)

    def _handle_join_data(self, nick: str, uid: str) -> None:
        if not self.auto_reply:
            return
        clean_uid = (uid or "").strip().lstrip("@")
        clean_nick = (nick or "").strip()
        if not clean_uid and not clean_nick:
            return
        if self.username and clean_uid.lower() == self.username.lower():
            return
        if not hasattr(self, "_greeted_joiners"):
            self._greeted_joiners = {}
        v_key = self._viewer_key(clean_uid, clean_nick)
        now_ts = time.time()
        if now_ts - float(self._greeted_joiners.get(v_key, 0.0)) < _JOIN_GREET_COOLDOWN_SEC:
            return
        self._greeted_joiners[v_key] = now_ts
        if len(self._greeted_joiners) > 400:
            cutoff = now_ts - _JOIN_GREET_COOLDOWN_SEC
            self._greeted_joiners = {k: v for k, v in self._greeted_joiners.items() if v > cutoff}
        ev = {
            "id": uuid.uuid4().hex[:10],
            "kind": "join",
            "nickname": clean_nick or clean_uid,
            "unique_id": clean_uid or clean_nick,
            "comment": "baru masuk live",
            "ts": time.monotonic(),
            "stats": dict(self.stats),
        }
        self._enqueue_event(ev)

    def _attach_live_join_listener(self, client_obj: Optional[TikTokLiveClient]) -> None:
        if client_obj is None:
            return
        if not getattr(client_obj, "_nora_join_attached", False):
            setattr(client_obj, "_nora_join_attached", True)

            async def _on_join(event: JoinEvent) -> None:
                nick, uid = _extract_user_info(getattr(event, "user", None))
                log_backend_event("INFO", "TIKTOK_JOIN", f"@{uid} ({nick}) joined live")
                self._handle_join_data(nick, uid)

            try:
                client_obj.add_listener(JoinEvent, _on_join)
            except Exception:
                try:
                    client_obj.on(JoinEvent, _on_join)
                except Exception:
                    pass

        if not getattr(client_obj, "_nora_viewers_attached", False):
            setattr(client_obj, "_nora_viewers_attached", True)

            async def _on_viewer_seq(event: RoomUserSeqEvent) -> None:
                total = getattr(event, "total", None)
                self._update_viewer_count(total, source="ws")

            try:
                client_obj.add_listener(RoomUserSeqEvent, _on_viewer_seq)
            except Exception:
                try:
                    client_obj.on(RoomUserSeqEvent, _on_viewer_seq)
                except Exception:
                    pass

    def _handle_comment_data(self, nick: str, uid: str, text: str) -> None:
        clean_t = (text or "").strip()
        if not clean_t or _is_noise_comment(clean_t):
            return
        now = time.time()
        dedup_k = f"{uid}:{clean_t.lower()}"
        if now - self._dedup_cache.get(dedup_k, 0) < 5.0:
            return
        self._dedup_cache[dedup_k] = now
        if len(self._dedup_cache) > 200:
            self._dedup_cache.clear()

        self.stats["comments"] += 1
        if int(getattr(self, "viewer_count", 0)) < 1:
            self._update_viewer_count(1, source="comment")
        self._reset_idle_timers(reset_gift=False)
        ev = {
            "id": uuid.uuid4().hex[:10],
            "kind": "comment",
            "nickname": nick,
            "unique_id": uid,
            "comment": clean_t,
            "stats": dict(self.stats),
        }
        self._broadcast("tiktok_comment", ev)
        self._enqueue_event(ev)

    def _handle_gift_data(self, nick: str, uid: str, gift_name: str, count: int) -> None:
        if not self.read_gifts:
            return
        self.stats["gifts"] += 1
        if int(getattr(self, "viewer_count", 0)) < 1:
            self._update_viewer_count(1, source="gift")
        self._reset_idle_timers(reset_gift=True)
        ev = {
            "id": uuid.uuid4().hex[:10],
            "kind": "gift",
            "nickname": nick,
            "unique_id": uid,
            "gift_name": gift_name or "Gift",
            "gift_count": max(1, int(count)),
            "comment": f"mengirim {max(1, int(count))}x {gift_name or 'Gift'}",
            "stats": dict(self.stats),
        }
        self._broadcast("tiktok_gift", ev)
        self._enqueue_event(ev)

    async def start(
        self,
        username: str,
        stream_context: str = "",
        auto_reply: bool = True,
        read_gifts: bool = True,
        read_follows: bool = False,
        euler_api_key: str = "",
    ) -> Dict[str, Any]:
        handle, explicit_room_id = _parse_tiktok_target(username)
        if not handle:
            raise ValueError("Username TikTok tidak boleh kosong.")

        if (euler_api_key or "").strip():
            RUNTIME_CONFIG["euler_api_key"] = euler_api_key.strip()

        await self.stop()
        self._stop_requested = False
        self.username = handle
        self.room_id = explicit_room_id
        self.stream_context = stream_context.strip()
        self.auto_reply = auto_reply
        self.read_gifts = read_gifts
        self.read_follows = read_follows
        RUNTIME_CONFIG["tiktok_username"] = handle
        RUNTIME_CONFIG["tiktok_context"] = self.stream_context
        RUNTIME_CONFIG["tiktok_auto_reply"] = auto_reply
        RUNTIME_CONFIG["tiktok_read_gifts"] = read_gifts
        try:
            save_runtime_config()
        except Exception:
            pass

        self.stats = {"comments": 0, "gifts": 0, "replies": 0}
        self.status = "connecting"
        self.status_message = f"Menyambungkan ke live @{handle}..."
        self._ensure_worker()
        self._broadcast("tiktok_status", self.snapshot())

        async def _safe_close_client(client_obj: Optional[TikTokLiveClient]) -> None:
            """Close TikTokLive WS + HTTP cleanly without calling buggy TikTokLiveClient.close() -> _clean_tasks()."""
            if client_obj is None:
                return
            try:
                ws_obj = getattr(client_obj, "_ws", None)
                if ws_obj is not None and getattr(ws_obj, "connected", False):
                    await asyncio.wait_for(ws_obj.disconnect(), timeout=1.5)
            except Exception:
                pass
            try:
                ev_task = getattr(client_obj, "_event_loop_task", None)
                if ev_task is not None and not ev_task.done():
                    ev_task.cancel()
                    try:
                        await asyncio.wait_for(ev_task, timeout=1.0)
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                web_obj = getattr(client_obj, "_web", None)
                if web_obj is not None:
                    await asyncio.wait_for(web_obj.close(), timeout=1.5)
            except Exception:
                pass

        async def _runner() -> None:
            retry_delay = 5.0
            # next_ok = earliest monotonic time we may call the Euler sign server again (honours Retry-After)
            sign_state: Dict[str, float] = {"next_ok": 0.0, "backoff": 20.0}
            ended_rooms: Set[int] = set()
            while not self._stop_requested:
                WebDefaults.tiktok_sign_api_key = (RUNTIME_CONFIG.get("euler_api_key") or "").strip() or None
                client = TikTokLiveClient(
                    unique_id=handle if explicit_room_id is None else f"room_{explicit_room_id}",
                )
                self.client = client
                self._attach_live_join_listener(client)
                conn_state: Dict[str, Any] = {"ended": False, "rid": explicit_room_id}

                @client.on(ConnectEvent)
                async def on_connect(event: ConnectEvent) -> None:
                    sign_state["backoff"] = 20.0
                    self.status = "live"
                    self._reset_idle_timers(reset_gift=True)
                    self.room_id = getattr(event, "room_id", None) or getattr(client, "room_id", None) or explicit_room_id
                    conn_state["rid"] = self.room_id
                    self.status_message = f"TERHUBUNG LIVE ke @{handle} (Room {self.room_id}) — Menunggu komentar penonton..."
                    log_backend_event("INFO", "TIKTOK_LIVE", f"Connected LIVE to @{handle} (room={self.room_id})")
                    self._broadcast("tiktok_status", self.snapshot())

                @client.on(LiveEndEvent)
                async def on_live_end(_event: LiveEndEvent) -> None:
                    conn_state["ended"] = True
                    rid_end = conn_state.get("rid") or self.room_id
                    if isinstance(rid_end, int) and rid_end > 0:
                        ended_rooms.add(rid_end)
                    if not self._stop_requested:
                        self.status = "waiting"
                        self.status_message = (
                            f"Siaran LIVE @{handle} telah berakhir. Menunggu siaran LIVE baru..."
                        )
                        log_backend_event("INFO", "TIKTOK_LIVE_END", f"Stream ended for @{handle} (room={rid_end})")
                        self._broadcast("tiktok_status", self.snapshot(include_events=False))

                @client.on(LivePauseEvent)
                async def on_live_pause(_event: LivePauseEvent) -> None:
                    log_backend_event("INFO", "TIKTOK_LIVE_PAUSE", f"Stream paused for @{handle}")

                @client.on(LiveUnpauseEvent)
                async def on_live_unpause(_event: LiveUnpauseEvent) -> None:
                    log_backend_event("INFO", "TIKTOK_LIVE_RESUME", f"Stream resumed for @{handle}")

                @client.on(DisconnectEvent)
                async def on_disconnect(_event: DisconnectEvent) -> None:
                    if not self._stop_requested and self.status == "live" and not conn_state["ended"]:
                        self.status = "waiting"
                        self.status_message = f"Koneksi @{handle} sempat terputus — menyambung ulang..."
                        log_backend_event("INFO", "TIKTOK_RECONNECT", self.status_message)
                        self._broadcast("tiktok_status", self.snapshot())

                @client.on(CommentEvent)
                async def on_comment(event: CommentEvent) -> None:
                    nick, uid = _extract_user_info(getattr(event, "user", None))
                    text = getattr(event, "content", None) or getattr(event, "comment", None) or ""
                    clean_c = str(text).strip()
                    if clean_c:
                        log_backend_event("INFO", "TIKTOK_COMMENT", f"@{uid}: {clean_c[:120]}")
                        self._handle_comment_data(nick, uid, clean_c)

                @client.on(GiftEvent)
                async def on_gift(event: GiftEvent) -> None:
                    if getattr(event, "streaking", False):
                        return
                    nick, uid = _extract_user_info(getattr(event, "user", None))
                    gift_obj = getattr(event, "gift", None)
                    g_name = getattr(gift_obj, "name", None) or getattr(gift_obj, "gift_name", None) or "Gift"
                    count = getattr(event, "repeat_count", None) or getattr(event, "combo_count", None) or 1
                    log_backend_event("INFO", "TIKTOK_GIFT", f"@{uid} sent {count}x {g_name}")
                    self._handle_gift_data(nick, uid, str(g_name), int(count))

                @client.on(FollowEvent)
                async def on_follow(event: FollowEvent) -> None:
                    if not self.read_follows:
                        return
                    nick, uid = _extract_user_info(getattr(event, "user", None))
                    ev = {
                        "id": uuid.uuid4().hex[:10],
                        "kind": "follow",
                        "nickname": nick,
                        "unique_id": uid,
                        "comment": "baru saja follow",
                        "stats": dict(self.stats),
                    }
                    self._broadcast("tiktok_follow", ev)
                    self._enqueue_event(ev)

                try:
                    resolved_rid = explicit_room_id
                    live_evidence = explicit_room_id is not None
                    room_already_ended = False
                    phase = "meta"
                    if resolved_rid is None:
                        # Metadata lookup is a plain TikTok API call (does NOT use the Euler sign quota).
                        room_data = await asyncio.wait_for(
                            client._web.fetch_room_id_from_api.fetch_user_room_data(web=client._web, unique_id=handle),
                            timeout=6.0,
                        )
                        u_info = (room_data.get("data") or {}).get("user") or {}
                        lr_info = (room_data.get("data") or {}).get("liveRoom") or {}
                        raw_rid = u_info.get("roomId") or lr_info.get("roomId")
                        if raw_rid and str(raw_rid).isdigit() and int(raw_rid) > 0:
                            resolved_rid = int(raw_rid)
                        u_status = int(u_info.get("status") or 0)
                        lr_status = int(lr_info.get("status") or 0)
                        # TikTok LIVE Studio retains stale roomId/pull_data/startTime even after Go LIVE ends.
                        # Check finish_time via webcast room/info before spending Euler sign quota on a status=4 room.
                        pull = ((lr_info.get("streamData") or {}).get("pull_data") or {}).get("stream_data")
                        started = int(lr_info.get("startTime") or 0)
                        fresh = bool(started) and (time.time() - started) < 20 * 3600
                        live_evidence = bool(resolved_rid) and (
                            u_status in (1, 2, 3) or lr_status in (1, 2, 3) or (bool(pull) and fresh)
                        )
                        if resolved_rid and (resolved_rid in ended_rooms or (live_evidence and u_status == 4 and lr_status == 4)):
                            ri = await _fetch_webcast_room_state(resolved_rid)
                            ri_finish = int(ri.get("finish_time") or 0)
                            ri_status = int(ri.get("status") or 0)
                            if ri_finish > 0:
                                ended_rooms.add(resolved_rid)
                                room_already_ended = True
                                live_evidence = False
                            elif resolved_rid in ended_rooms and u_status not in (1, 2, 3) and lr_status not in (1, 2, 3) and ri_status not in (1, 2, 3):
                                room_already_ended = True
                                live_evidence = False
                            elif ri_status in (1, 2, 3) and ri_finish == 0:
                                ended_rooms.discard(resolved_rid)
                                live_evidence = True

                    if not live_evidence:
                        self.status = "waiting"
                        self.status_message = (
                            f"Siaran LIVE @{handle} sebelumnya sudah berakhir — menunggu Go LIVE baru di TikTok LIVE Studio..."
                            if room_already_ended
                            else f"Menunggu @{handle} klik Go LIVE di TikTok LIVE Studio (cek otomatis tiap 6 detik)..."
                        )
                        retry_delay = 6.0
                        self._broadcast("tiktok_status", self.snapshot(include_events=False))
                    else:
                        conn_state["rid"] = resolved_rid
                        wait_left = sign_state["next_ok"] - time.monotonic()
                        if wait_left > 0:
                            mins = int(wait_left // 60) + 1
                            self.status = "waiting"
                            self.status_message = (
                                f"@{handle} sudah LIVE, tapi batas koneksi gratis server sign TikTok (Euler Stream) sedang penuh. "
                                f"N.O.R.A. otomatis menyambung lagi dalam sekitar {mins} menit. "
                                f"Isi Euler API Key di panel ini supaya tidak ada tunggu."
                            )
                            retry_delay = min(10.0, max(1.0, wait_left))
                            self._broadcast("tiktok_status", self.snapshot(include_events=False))
                        else:
                            phase = "sign"
                            self.status = "connecting"
                            self.status_message = f"Menyambung ke live @{handle} (Room {resolved_rid})..."
                            self._broadcast("tiktok_status", self.snapshot(include_events=False))
                            conn_started_at = time.monotonic()
                            task = await asyncio.wait_for(
                                client.start(fetch_live_check=False, room_id=resolved_rid),
                                timeout=12.0,
                            )
                            await task
                            if self._stop_requested:
                                break
                            elapsed = time.monotonic() - conn_started_at
                            if resolved_rid and (conn_state["ended"] or elapsed < 4.0):
                                ri = await _fetch_webcast_room_state(resolved_rid)
                                if conn_state["ended"] or int(ri.get("finish_time") or 0) > 0:
                                    ended_rooms.add(resolved_rid)
                                    self.status = "waiting"
                                    self.status_message = (
                                        f"Siaran LIVE @{handle} telah berakhir. Menunggu siaran LIVE baru..."
                                    )
                                    retry_delay = 6.0
                                    self._broadcast("tiktok_status", self.snapshot(include_events=False))
                                    await asyncio.sleep(retry_delay)
                                    continue
                            # Connection ended without LiveEndEvent: throttle reconnect so a flapping link cannot burn sign quota.
                            sign_state["next_ok"] = time.monotonic() + 15.0
                            self.status = "waiting"
                            self.status_message = f"Koneksi @{handle} berakhir. Mengecek ulang..."
                            retry_delay = 5.0
                            self._broadcast("tiktok_status", self.snapshot(include_events=False))
                except asyncio.CancelledError:
                    break
                except SignatureRateLimitError as exc:
                    resp_obj = getattr(exc, "response", None)
                    try:
                        retry_after = float((resp_obj.headers.get("retry-after") if resp_obj is not None else 0) or 0)
                    except Exception:
                        retry_after = 0.0
                    wait_s = max(retry_after, 60.0) + 5.0
                    sign_state["next_ok"] = time.monotonic() + wait_s
                    self.status = "waiting"
                    self.status_message = (
                        f"Batas koneksi gratis server sign TikTok (Euler Stream) tercapai. "
                        f"N.O.R.A. otomatis menyambung lagi dalam sekitar {int(wait_s // 60) + 1} menit. "
                        f"Isi Euler API Key di panel ini supaya tidak ada tunggu."
                    )
                    log_backend_event("WARN", "TIKTOK_RATE_LIMIT", f"Euler sign rate limit; next attempt in {int(wait_s)}s")
                    retry_delay = 5.0
                    self._broadcast("tiktok_status", self.snapshot(include_events=False))
                except Exception as exc:
                    err_name = type(exc).__name__
                    err_low = f"{err_name} {exc}".lower()
                    if "notfound" in err_low or "user not found" in err_low or "not capable of going live" in err_low:
                        msg = f"Menunggu @{handle} Go LIVE di TikTok (cek otomatis tiap 8 detik)..."
                        self.status = "waiting"
                        self.status_message = msg
                        retry_delay = 8.0
                        log_backend_event("INFO", "TIKTOK_WAIT_RETRY", msg)
                        self._broadcast("tiktok_status", self.snapshot(include_events=False))
                        await asyncio.sleep(retry_delay)
                        continue
                    if phase == "sign":
                        sign_state["backoff"] = min(sign_state["backoff"] * 2, 180.0)
                        sign_state["next_ok"] = time.monotonic() + sign_state["backoff"]
                        self.status_message = (
                            f"Gagal menyambung ke live @{handle} ({err_name}). "
                            f"Coba lagi otomatis dalam {int(sign_state['backoff'])} detik."
                        )
                    else:
                        self.status_message = f"Memeriksa status live @{handle} ({err_name}), mencoba lagi..."
                    self.status = "waiting"
                    retry_delay = 6.0
                    log_backend_event("INFO", "TIKTOK_WAIT_RETRY", self.status_message)
                    self._broadcast("tiktok_status", self.snapshot(include_events=False))
                finally:
                    self.client = None
                    await _safe_close_client(client)

                if self._stop_requested:
                    break
                await asyncio.sleep(retry_delay)

        self.client_task = asyncio.create_task(_runner())
        return self.snapshot()

    async def stop(self) -> Dict[str, Any]:
        self._stop_requested = True
        active_client = self.client
        self.client = None
        if self.client_task is not None and not self.client_task.done():
            self.client_task.cancel()
            try:
                await asyncio.wait_for(self.client_task, timeout=2.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        self.client_task = None
        if active_client is not None:
            try:
                if getattr(active_client, "_ws", None) is not None and getattr(active_client._ws, "connected", False):
                    await asyncio.wait_for(active_client._ws.disconnect(), timeout=1.5)
            except Exception:
                pass
            try:
                if getattr(active_client, "_web", None) is not None:
                    await asyncio.wait_for(active_client._web.close(), timeout=1.5)
            except Exception:
                pass
        self._gift_queue.clear()
        self._chat_queue.clear()
        self.status = "offline"
        self.room_id = None
        self.status_message = "Mode TikTok Live dimatikan."
        self._broadcast("tiktok_status", self.snapshot())
        return self.snapshot()

    def update_settings(self, stream_context: Optional[str] = None, auto_reply: Optional[bool] = None, read_gifts: Optional[bool] = None) -> Dict[str, Any]:
        if stream_context is not None:
            self.stream_context = stream_context.strip()
        if auto_reply is not None:
            self.auto_reply = auto_reply
        if read_gifts is not None:
            self.read_gifts = read_gifts
        self._broadcast("tiktok_status", self.snapshot())
        return self.snapshot()

    def simulate(
        self,
        viewer_name: str = "Kak Rina",
        comment: str = "",
        gift_name: str = "",
        gift_count: int = 1,
        stream_context: Optional[str] = None,
    ) -> Dict[str, Any]:
        if stream_context is not None:
            self.stream_context = stream_context.strip()
        uid = re.sub(r"[^a-z0-9_]", "", (viewer_name or "penonton").lower()) or "penonton"
        self._ensure_worker()
        if gift_name:
            self._handle_gift_data(viewer_name or "Penonton", uid, gift_name, gift_count)
        elif (comment or "").strip() == "__join_event__":
            self._handle_join_data(viewer_name or "Penonton", uid)
        else:
            msg = (comment or "").strip() or "Kak, suara AI-nya keren banget! Ini produk kopi Gayo harganya berapa?"
            self._handle_comment_data(viewer_name or "Penonton", uid, msg)
        return self.snapshot()


if "TIKTOK_BRIDGE" not in globals():
    TIKTOK_BRIDGE = TikTokLiveBridge()
