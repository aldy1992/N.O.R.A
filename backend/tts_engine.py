import asyncio
import base64
import hashlib
import os
import re
import socket
import time
from collections import OrderedDict
from pathlib import Path
from typing import Dict, Optional

import aiohttp
import edge_tts
import httpx

if "_TTS_CACHE" not in globals():
    _TTS_CACHE: "OrderedDict[str, bytes]" = OrderedDict()
if "_INFLIGHT_TTS" not in globals():
    _INFLIGHT_TTS: Dict[str, "asyncio.Task[Optional[bytes]]"] = {}
_MAX_CACHE_ITEMS = 120
_DISK_CACHE_DIR = Path(__file__).resolve().parent / ".tts_disk_cache"
_MAX_DISK_CACHE_FILES = 400
if "_ELEVEN_CLIENT" not in globals():
    _ELEVEN_CLIENT: Optional[httpx.AsyncClient] = None
if "_LAST_ELEVEN_ERROR" not in globals():
    _LAST_ELEVEN_ERROR: str = ""
if "_ELEVEN_BLOCKED_KEY" not in globals():
    _ELEVEN_BLOCKED_KEY: str = ""
if "_GEMINI_MODEL_COOLDOWNS" not in globals():
    _GEMINI_MODEL_COOLDOWNS: Dict[str, float] = {}
if "_EDGE_PACE_LOCK" not in globals():
    _EDGE_PACE_LOCK: Optional[asyncio.Lock] = None
if "_LAST_EDGE_START" not in globals():
    _LAST_EDGE_START: float = 0.0
_GEMINI_TTS_MODELS = (
    "gemini-3.1-flash-tts-preview",
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
    "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro-preview-tts",
)

DEFAULT_VOICE = "en-US-EmmaMultilingualNeural"
DEFAULT_EDGE_FALLBACK_VOICE = "en-US-EmmaMultilingualNeural"
ELEVENLABS_PUTRI_VOICE_ID = "I7sakys8pBZ1Z5f0UhT9"
ELEVENLABS_FREE_FEMALE_FALLBACK = "EXAVITQu4vr4xnSDxMaL"

_GEMINI_INTONATION_CUE = (
    "Speak in a warm, poised 30s Indonesian woman voice at a natural fluent conversational pace "
    "(smooth, confident, neither rushed nor slow), with heartfelt clarity and expressive gentle pitch curves:"
)

AVAILABLE_VOICES = [
    {"id": "en-US-EmmaMultilingualNeural", "label": "N.O.R.A. Natural Netral (Suara Manusia Hangat & Luwes · Permanen)"},
]


def clear_tts_state() -> None:
    """Clear cached ElevenLabs error/block markers, Gemini cooldowns, and audio cache when config/keys change."""
    global _LAST_ELEVEN_ERROR, _ELEVEN_BLOCKED_KEY
    _LAST_ELEVEN_ERROR = ""
    _ELEVEN_BLOCKED_KEY = ""
    _GEMINI_MODEL_COOLDOWNS.clear()
    _TTS_CACHE.clear()


def _is_valid_audio_bytes(data: bytes) -> bool:
    if not data or len(data) <= 512:
        return False
    h4 = data[:4]
    if h4 == b"RIFF" or h4[:3] == b"ID3" or h4[:2] in (b"\xff\xf3", b"\xff\xfb", b"\xff\xf2", b"\xff\xe3"):
        return True
    return False


def _read_disk_cache(cache_key: str) -> Optional[bytes]:
    try:
        fp = _DISK_CACHE_DIR / f"{cache_key}.bin"
        if fp.exists():
            data = fp.read_bytes()
            if _is_valid_audio_bytes(data):
                return data
            fp.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def _write_disk_cache(cache_key: str, data: bytes) -> None:
    if not data or len(data) <= 512:
        return
    try:
        _DISK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        fp = _DISK_CACHE_DIR / f"{cache_key}.bin"
        fp.write_bytes(data)
        files = sorted(_DISK_CACHE_DIR.glob("*.bin"), key=lambda p: p.stat().st_mtime)
        if len(files) > _MAX_DISK_CACHE_FILES:
            for old in files[: len(files) - _MAX_DISK_CACHE_FILES]:
                old.unlink(missing_ok=True)
    except Exception:
        pass


def get_elevenlabs_last_error() -> str:
    return _LAST_ELEVEN_ERROR


def normalize_tts_pronunciation(text: str) -> str:
    """Fix acronyms, titles, and TikTok username punctuation so TTS speaks them naturally (e.g. Mr.Bond -> Mister Bond)."""
    s = " ".join((text or "").split()).strip()
    if not s:
        return ""
    s = re.sub(r"\b(?:wkwk+|wk+|kwkw+)\b", "hahaha, haha", s, flags=re.IGNORECASE)
    s = re.sub(r"\bha(?:ha){2,}\b", lambda m: "Hahaha" if m.group(0)[0].isupper() else "hahaha", s, flags=re.IGNORECASE)
    s = re.sub(r"\bhe(?:he){2,}\b", lambda m: "Hehehe" if m.group(0)[0].isupper() else "hehehe", s, flags=re.IGNORECASE)
    s = re.sub(r"\bbtw\b", "omong-omong", s, flags=re.IGNORECASE)
    s = re.sub(r"\blol\b", "hahaha", s, flags=re.IGNORECASE)
    s = re.sub(r"\bMr\.?\s*(?=[A-Za-z])", "Mister ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bMrs\.?\s*(?=[A-Za-z])", "Misis ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bMs\.?\s*(?=[A-Za-z])", "Mis ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bDr\.?\s*(?=[A-Za-z])", "Dokter ", s, flags=re.IGNORECASE)
    s = re.sub(r"(?<=[A-Za-z])_(?=[A-Za-z0-9])", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _get_eleven_client() -> httpx.AsyncClient:
    global _ELEVEN_CLIENT
    if _ELEVEN_CLIENT is None or _ELEVEN_CLIENT.is_closed:
        _ELEVEN_CLIENT = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1),
            timeout=httpx.Timeout(12.0, connect=3.0),
        )
    return _ELEVEN_CLIENT


async def _generate_elevenlabs_audio(clean_text: str, voice_id: str, api_key: str, cache_key: str) -> Optional[bytes]:
    global _LAST_ELEVEN_ERROR, _ELEVEN_BLOCKED_KEY
    clean_key = (api_key or "").strip()
    if not clean_key:
        _LAST_ELEVEN_ERROR = "ElevenLabs API Key belum diisi."
        return None
    if _ELEVEN_BLOCKED_KEY == clean_key:
        return None
    headers = {
        "xi-api-key": clean_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    voice_candidates = [voice_id]
    if voice_id != ELEVENLABS_FREE_FEMALE_FALLBACK:
        voice_candidates.append(ELEVENLABS_FREE_FEMALE_FALLBACK)

    switched_to_free_voice = False
    for cand_vid in voice_candidates:
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{cand_vid}"
        for model_id in ("eleven_flash_v2_5", "eleven_multilingual_v2"):
            payload = {
                "text": clean_text,
                "model_id": model_id,
                "voice_settings": {
                    "stability": 0.50,
                    "similarity_boost": 0.80,
                    "style": 0.22,
                    "use_speaker_boost": True,
                },
            }
            try:
                resp = await _get_eleven_client().post(url, headers=headers, json=payload, timeout=5.0)
                if resp.status_code == 200 and resp.content:
                    _LAST_ELEVEN_ERROR = (
                        "Voice Library butuh paket berbayar; otomatis memakai suara ElevenLabs Sarah."
                        if switched_to_free_voice
                        else ""
                    )
                    _ELEVEN_BLOCKED_KEY = ""
                    audio_bytes = resp.content
                    _TTS_CACHE[cache_key] = audio_bytes
                    if len(_TTS_CACHE) > _MAX_CACHE_ITEMS:
                        _TTS_CACHE.popitem(last=False)
                    _write_disk_cache(cache_key, audio_bytes)
                    return audio_bytes
                err_body = resp.text[:320] if resp.text else ""
                if "quota_exceeded" in err_body or "exceeds your quota" in err_body:
                    m_rem = re.search(r"(\d+)\s+credits?\s+remaining", err_body, flags=re.IGNORECASE)
                    rem_txt = f" (tersisa {m_rem.group(1)} kredit)" if m_rem else ""
                    _LAST_ELEVEN_ERROR = (
                        f"Kredit ElevenLabs sudah habis{rem_txt}, jadi suara otomatis pindah ke cadangan Edge-TTS Gadis. "
                        "Ganti API Key ElevenLabs lain atau upgrade paket untuk kembali ke suara natural."
                    )
                    _ELEVEN_BLOCKED_KEY = clean_key
                    return None
                if resp.status_code == 402 or "paid_plan_required" in err_body or "library voices" in err_body:
                    switched_to_free_voice = True
                    _LAST_ELEVEN_ERROR = "Voice ini butuh paket berbayar ElevenLabs; beralih ke suara ElevenLabs Sarah."
                    break
                if "missing_permissions" in err_body or "text_to_speech" in err_body:
                    _LAST_ELEVEN_ERROR = "API Key ElevenLabs kurang izin text_to_speech. Aktifkan izin Text to Speech di elevenlabs.io."
                    _ELEVEN_BLOCKED_KEY = clean_key
                    return None
                _LAST_ELEVEN_ERROR = f"ElevenLabs HTTP {resp.status_code}"
                if resp.status_code in (401, 403):
                    _ELEVEN_BLOCKED_KEY = clean_key
                    return None
            except Exception as exc:
                _LAST_ELEVEN_ERROR = f"ElevenLabs error: {type(exc).__name__}"
    return None


def _make_cache_key(text: str, voice: str, rate: str, pitch: str) -> str:
    return hashlib.sha256(f"v5-emma-netral|{voice}|{rate}|{pitch}|{text.strip()}".encode("utf-8")).hexdigest()


def _voice_tuning(voice: str) -> tuple[str, str]:
    if voice == "en-US-EmmaMultilingualNeural":
        return ("+0%", "+0Hz")
    return ("+0%", "+0Hz")


def _ensure_wav_header(audio_bytes: bytes, mime_type: str = "") -> Optional[bytes]:
    """Ensure Gemini TTS audio bytes have a valid RIFF/WAVE header so browsers never fail into SAPI robot fallback."""
    if not audio_bytes or len(audio_bytes) <= 512:
        return None
    if audio_bytes[:4] == b"RIFF":
        return audio_bytes
    m_low = (mime_type or "").lower()
    if "pcm" in m_low or "l16" in m_low or audio_bytes[:2] not in (b"\xff\xf3", b"\xff\xfb", b"ID"):
        import struct
        m_rate = re.search(r"rate=(\d+)", m_low)
        sr = int(m_rate.group(1)) if m_rate else 24000
        pcm_data = audio_bytes if len(audio_bytes) % 2 == 0 else audio_bytes[:-1]
        data_sz = len(pcm_data)
        hdr = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF", 36 + data_sz, b"WAVE",
            b"fmt ", 16, 1, 1, sr, sr * 2, 2, 16,
            b"data", data_sz,
        )
        return hdr + pcm_data
    return audio_bytes


async def _generate_gemini_tts_audio(clean_text: str, voice_name: str, api_key: str, cache_key: str) -> Optional[bytes]:
    """Synthesize natural Indonesian speech via Gemini TTS cascade with reference-matched intonation cue."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None
    use_voice = (voice_name or "Kore").strip() or "Kore"
    directed_text = f"{_GEMINI_INTONATION_CUE}\n\n{clean_text}"
    payload = {
        "contents": [{"parts": [{"text": directed_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "languageCode": "id-ID",
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": use_voice}
                },
            },
        },
    }
    now_m = time.monotonic()
    for model_name in _GEMINI_TTS_MODELS:
        if now_m < _GEMINI_MODEL_COOLDOWNS.get(model_name, 0.0):
            continue
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={clean_key}"
        try:
            resp = await _get_eleven_client().post(url, json=payload, timeout=7.5)
            if resp.status_code == 400 and "languageCode" in str(resp.text):
                fallback_payload = {
                    "contents": [{"parts": [{"text": directed_text}]}],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": use_voice}}
                        },
                    },
                }
                resp = await _get_eleven_client().post(url, json=fallback_payload, timeout=7.5)
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                if cands:
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    for p in parts:
                        inline = p.get("inlineData") or {}
                        b64 = inline.get("data")
                        if b64:
                            raw_bytes = base64.b64decode(b64)
                            audio_bytes = _ensure_wav_header(raw_bytes, str(inline.get("mimeType") or ""))
                            if audio_bytes and len(audio_bytes) > 512:
                                _TTS_CACHE[cache_key] = audio_bytes
                                if len(_TTS_CACHE) > _MAX_CACHE_ITEMS:
                                    _TTS_CACHE.popitem(last=False)
                                _write_disk_cache(cache_key, audio_bytes)
                                return audio_bytes
                # Empty candidate (safety/finish filter) -> skip quickly to next model
                continue
            if resp.status_code == 429:
                txt_low = (resp.text or "")[:800].lower()
                m_rd = re.search(r'"retrydelay"\s*:\s*"(\d+)s"', txt_low)
                if m_rd:
                    cooldown_s = min(28800.0, max(25.0, float(m_rd.group(1))))
                elif "perday" in txt_low or "per day" in txt_low or "requests per day" in txt_low:
                    cooldown_s = 3600.0
                else:
                    cooldown_s = 25.0
                _GEMINI_MODEL_COOLDOWNS[model_name] = time.monotonic() + cooldown_s
                continue
            if resp.status_code in (401, 403):
                _GEMINI_MODEL_COOLDOWNS[model_name] = time.monotonic() + 300.0
                continue
        except Exception:
            continue
    return None


async def _generate_gtts_fallback(clean_text: str, voice: str, cache_key: str) -> Optional[bytes]:
    """Reliable full-sentence MP3 fallback if Edge-TTS WebSocket is temporarily unreachable."""
    import urllib.parse
    tl = "id" if (voice.startswith("id-") or voice.startswith("elevenlabs:") or voice.startswith("gemini:") or "Multilingual" in voice) else "en"
    flat = " ".join((clean_text or "").split()).strip()
    if not flat:
        return None
    segments = []
    cur = flat
    while len(cur) > 180:
        cut = max(cur.rfind(". ", 0, 180), cur.rfind("! ", 0, 180), cur.rfind("? ", 0, 180), cur.rfind(", ", 0, 180))
        if cut < 60:
            cut = cur.rfind(" ", 0, 180)
        if cut < 40:
            cut = 180
        else:
            cut += 1
        segments.append(cur[:cut].strip())
        cur = cur[cut:].strip()
    if cur:
        segments.append(cur)

    combined = bytearray()
    try:
        for seg in segments:
            url = f"https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl={tl}&q={urllib.parse.quote(seg)}"
            resp = await _get_eleven_client().get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=3.0)
            if resp.status_code == 200 and len(resp.content) > 256:
                combined.extend(resp.content)
        if len(combined) > 512:
            # Never poison in-memory/disk cache with robotic gTTS emergency fallback
            return bytes(combined)
    except Exception:
        pass
    return None


def _all_gemini_models_exhausted() -> bool:
    now_m = time.monotonic()
    return all(now_m < _GEMINI_MODEL_COOLDOWNS.get(m, 0.0) for m in _GEMINI_TTS_MODELS)


async def _generate_edge_audio(clean_text: str, voice: str, rate: str, pitch: str, cache_key: str) -> Optional[bytes]:
    """Run reliable IPv4-only Microsoft Neural Edge-TTS with burst pacing + multi-retry so it never drops into gTTS robot."""
    global _EDGE_PACE_LOCK, _LAST_EDGE_START
    if _EDGE_PACE_LOCK is None:
        _EDGE_PACE_LOCK = asyncio.Lock()

    async def _collect(seg_text: str, rec_timeout: int = 10) -> Optional[bytes]:
        global _LAST_EDGE_START
        # Pace outgoing Edge-TTS WebSocket handshakes (>=0.40s apart) to avoid Microsoft NoAudioReceived burst throttling
        async with _EDGE_PACE_LOCK:
            wait_gap = 0.15 - (time.monotonic() - _LAST_EDGE_START)
            if wait_gap > 0:
                await asyncio.sleep(wait_gap)
            _LAST_EDGE_START = time.monotonic()

        # Let aiohttp's built-in Happy Eyeballs pick the fastest healthy IPv6/IPv4 Microsoft Edge POP
        communicate = edge_tts.Communicate(
            text=seg_text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            connect_timeout=3,
            receive_timeout=rec_timeout,
        )
        audio_chunks = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_chunks.extend(chunk["data"])
        return bytes(audio_chunks) if audio_chunks else None

    async def _synth_seg(seg_text: str) -> Optional[bytes]:
        for idx_try, (attempt_timeout, wait_after) in enumerate(((7.0, 0.35), (7.0, 0.50), (7.0, 0.0))):
            try:
                seg_bytes = await asyncio.wait_for(_collect(seg_text, rec_timeout=7), timeout=attempt_timeout)
                if seg_bytes and len(seg_bytes) > 512:
                    return seg_bytes
            except Exception:
                pass
            if wait_after > 0:
                await asyncio.sleep(wait_after)
        return None

    flat = " ".join((clean_text or "").split()).strip()
    if len(flat) <= 180:
        edge_bytes = await _synth_seg(flat)
    else:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", flat) if s.strip()] or [flat]
        segs = []
        cur = ""
        for s in sents:
            if len((cur + " " + s).strip()) <= 175:
                cur = (cur + " " + s).strip()
            else:
                if cur:
                    segs.append(cur)
                    cur = ""
                rem = s
                while len(rem) > 175:
                    cut = max(rem.rfind(", ", 0, 175), rem.rfind(" ", 0, 175))
                    if cut < 60:
                        cut = 175
                    else:
                        cut += 1
                    segs.append(rem[:cut].strip())
                    rem = rem[cut:].strip()
                cur = rem
        if cur:
            segs.append(cur)
        combined = bytearray()
        all_ok = True
        for i_seg, seg in enumerate(segs):
            if i_seg > 0:
                await asyncio.sleep(0.15)
            part_b = await _synth_seg(seg)
            if not part_b:
                all_ok = False
                break
            combined.extend(part_b)
        edge_bytes = bytes(combined) if (all_ok and len(combined) > 512) else None

    if edge_bytes:
        _TTS_CACHE[cache_key] = edge_bytes
        if len(_TTS_CACHE) > _MAX_CACHE_ITEMS:
            _TTS_CACHE.popitem(last=False)
        _write_disk_cache(cache_key, edge_bytes)
        return edge_bytes

    # Never fall back to robotic gTTS; return None cleanly so callers retry neural synthesis
    return None


async def _synthesize_pipeline(
    clean_text: str,
    voice: str,
    rate: str,
    pitch: str,
    cache_key: str,
    eleven_key: str,
    gemini_key: str = "",
) -> Optional[bytes]:
    if voice.startswith("gemini:") and gemini_key and not _all_gemini_models_exhausted():
        g_voice = voice.split(":", 1)[1].strip() or "Kore"
        g_audio = await _generate_gemini_tts_audio(clean_text, g_voice, gemini_key, cache_key)
        if g_audio:
            return g_audio
    if voice.startswith("elevenlabs:") and eleven_key and _ELEVEN_BLOCKED_KEY != eleven_key:
        vid = voice.split(":", 1)[1].strip() or ELEVENLABS_PUTRI_VOICE_ID
        el_audio = await _generate_elevenlabs_audio(clean_text, vid, eleven_key, cache_key)
        if el_audio:
            return el_audio
    fallback_voice = DEFAULT_EDGE_FALLBACK_VOICE if (voice.startswith("elevenlabs:") or voice.startswith("gemini:")) else voice
    t_rate, t_pitch = _voice_tuning(fallback_voice)
    fb_key = _make_cache_key(clean_text, fallback_voice, rate or t_rate, pitch or t_pitch)
    if fb_key in _TTS_CACHE:
        _TTS_CACHE.move_to_end(fb_key)
        return _TTS_CACHE[fb_key]
    return await _generate_edge_audio(clean_text, fallback_voice, rate or t_rate, pitch or t_pitch, fb_key)


async def synthesize_speech(
    text: str,
    voice: str = DEFAULT_VOICE,
    rate: Optional[str] = None,
    pitch: Optional[str] = None,
    elevenlabs_api_key: str = "",
    gemini_api_key: str = "",
) -> Optional[bytes]:
    """Generate or await pre-warmed audio stream locked strictly to the single neutral natural human voice."""
    clean_text = normalize_tts_pronunciation(text)
    if not clean_text:
        return None
    # Force single neutral non-robot voice regardless of stale browser query param
    voice = DEFAULT_VOICE
    eleven_key = ""
    gemini_key = ""
    effective_voice = DEFAULT_VOICE
    t_rate, t_pitch = _voice_tuning(effective_voice)
    use_rate = rate or t_rate
    use_pitch = pitch or t_pitch

    cache_key = _make_cache_key(clean_text, effective_voice, use_rate, use_pitch)
    if cache_key in _TTS_CACHE:
        _TTS_CACHE.move_to_end(cache_key)
        return _TTS_CACHE[cache_key]
    disk_hit = _read_disk_cache(cache_key)
    if disk_hit:
        _TTS_CACHE[cache_key] = disk_hit
        return disk_hit

    if cache_key in _INFLIGHT_TTS:
        try:
            return await _INFLIGHT_TTS[cache_key]
        except Exception:
            pass

    task = asyncio.create_task(_synthesize_pipeline(clean_text, voice, rate or "", pitch or "", cache_key, eleven_key, gemini_key))
    _INFLIGHT_TTS[cache_key] = task
    try:
        return await task
    finally:
        _INFLIGHT_TTS.pop(cache_key, None)


def prewarm_tts(
    text: str,
    voice: str = DEFAULT_VOICE,
    elevenlabs_api_key: str = "",
    gemini_api_key: str = "",
) -> None:
    """Fire-and-forget pre-synthesis of the first audio chunk while /api/chat returns."""
    clean_text = normalize_tts_pronunciation(text)
    if not clean_text:
        return
    voice = DEFAULT_VOICE
    eleven_key = ""
    gemini_key = ""
    effective_voice = DEFAULT_VOICE
    rate, pitch = _voice_tuning(effective_voice)
    cache_key = _make_cache_key(clean_text, effective_voice, rate, pitch)
    if cache_key in _TTS_CACHE or cache_key in _INFLIGHT_TTS:
        return
    disk_hit = _read_disk_cache(cache_key)
    if disk_hit:
        _TTS_CACHE[cache_key] = disk_hit
        return
    try:
        loop = asyncio.get_running_loop()
        task = loop.create_task(_synthesize_pipeline(clean_text, voice, rate, pitch, cache_key, eleven_key, gemini_key))
        _INFLIGHT_TTS[cache_key] = task

        def _cleanup_prewarm(t: "asyncio.Task[Optional[bytes]]") -> None:
            _INFLIGHT_TTS.pop(cache_key, None)
            if not t.cancelled():
                try:
                    t.exception()
                except Exception:
                    pass

        task.add_done_callback(_cleanup_prewarm)
    except RuntimeError:
        pass


# =========================================================================
# 10-TRACK JAZZ QUARTET BACKGROUND PLAYLIST (HOT-RELOAD SAFE SYSTEM AUDIO)
# =========================================================================
if "_LOFI_STATE" not in globals():
    _LOFI_STATE: Dict[str, object] = {
        "stream": None,
        "ver": 0,
        "pos": 0,
        "track_idx": 0,
        "tracks": [],
        "enabled": False,
        "gain": 0.13,
    }
_LOFI_TARGET_VER = 3

_JAZZ_PLAYLIST_SPECS = [
    # 1. Midnight Cafe Bossa (Cm)
    {"name": "Midnight Cafe Bossa", "bpm": 78.0, "style": "bossa", "seed": 101, "chords": [
        ([130.81, 155.56, 196.00, 233.08, 293.66], 65.41, [392.00, 466.16, 523.25, 466.16]),
        ([174.61, 207.65, 261.63, 311.13, 392.00], 87.31, [466.16, 523.25, 415.30, 392.00]),
        ([146.83, 174.61, 207.65, 261.63], 73.42, [349.23, 392.00, 415.30, 349.23]),
        ([196.00, 233.08, 246.94, 311.13], 98.00, [392.00, 311.13, 293.66, 246.94]),
    ]},
    # 2. Velvet Lounge Swing (Fmaj)
    {"name": "Velvet Lounge Swing", "bpm": 92.0, "style": "swing", "seed": 202, "chords": [
        ([174.61, 220.00, 261.63, 329.63], 87.31, [329.63, 349.23, 440.00, 392.00]),
        ([146.83, 185.00, 220.00, 261.63], 73.42, [392.00, 369.99, 329.63, 293.66]),
        ([196.00, 233.08, 293.66, 349.23], 98.00, [349.23, 392.00, 440.00, 392.00]),
        ([130.81, 164.81, 196.00, 233.08, 293.66], 65.41, [329.63, 293.66, 261.63, 220.00]),
    ]},
    # 3. Moonlight Ballad (Ebmaj)
    {"name": "Moonlight Ballad", "bpm": 68.0, "style": "ballad", "seed": 303, "chords": [
        ([155.56, 196.00, 233.08, 293.66], 77.78, [392.00, 466.16, 440.00, 392.00]),
        ([130.81, 155.56, 196.00, 233.08, 293.66], 65.41, [349.23, 392.00, 311.13, 293.66]),
        ([174.61, 207.65, 261.63, 311.13], 87.31, [311.13, 349.23, 392.00, 349.23]),
        ([233.08, 293.66, 311.13, 415.30], 116.54, [392.00, 349.23, 311.13, 293.66]),
    ]},
]


def _render_jazz_track(spec: Dict[str, object], sr: int = 44100):
    """Render one smooth stereo jazz quartet track (Rhodes + walking upright bass + melody + ride/brushes)."""
    import numpy as np

    bpm = float(spec["bpm"])
    style = str(spec["style"])
    chords = list(spec["chords"]) * 2  # 8 bars per track (~20-28s)
    beats_per_bar = 3 if style == "waltz" else 4
    beat_s = 60.0 / bpm
    total_beats = len(chords) * beats_per_bar
    n_samples = int(round(total_beats * beat_s * sr))
    left = np.zeros(n_samples, dtype=np.float32)
    right = np.zeros(n_samples, dtype=np.float32)
    bar_len = int(round(beats_per_bar * beat_s * sr))

    for bar_idx, (notes, bass_f, melody_seq) in enumerate(chords):
        start = bar_idx * bar_len
        end = min(n_samples, start + bar_len)
        seg_n = end - start
        if seg_n <= 0:
            continue
        tb = np.arange(seg_n, dtype=np.float32) / float(sr)
        atk = np.minimum(1.0, tb / 0.04)
        rel = np.minimum(1.0, (seg_n - np.arange(seg_n, dtype=np.float32)) / (0.12 * sr))
        env = atk * rel * np.exp(-tb * 0.48)
        trem = 0.92 + 0.08 * np.sin(2.0 * np.pi * 3.4 * tb)

        chord_l = np.zeros(seg_n, dtype=np.float32)
        chord_r = np.zeros(seg_n, dtype=np.float32)
        for ni, freq in enumerate(notes):
            ph_l = 2.0 * np.pi * (freq + (0.24 if ni % 2 == 0 else -0.20)) * tb
            ph_r = 2.0 * np.pi * (freq - (0.24 if ni % 2 == 0 else -0.20)) * tb
            chord_l += 0.19 * np.sin(ph_l) + 0.04 * np.sin(2.0 * ph_l) + 0.015 * np.sin(3.0 * ph_l)
            chord_r += 0.19 * np.sin(ph_r) + 0.04 * np.sin(2.0 * ph_r) + 0.015 * np.sin(3.0 * ph_r)
        left[start:end] += chord_l * env * trem
        right[start:end] += chord_r * env * trem

        # Walking upright jazz bass on each beat in the bar
        walk_ratios = [1.0, 1.25, 1.5, 1.125][:beats_per_bar]
        for bi, rat in enumerate(walk_ratios):
            b_start = start + int(round(bi * beat_s * sr))
            b_end = min(end, b_start + int(round(beat_s * 0.92 * sr)))
            bn = b_end - b_start
            if bn <= 0:
                continue
            tb_w = np.arange(bn, dtype=np.float32) / float(sr)
            bf = bass_f * rat
            b_env = np.minimum(1.0, tb_w / 0.025) * np.exp(-tb_w * 2.4)
            b_wave = (0.24 * np.sin(2.0 * np.pi * bf * tb_w) + 0.07 * np.sin(4.0 * np.pi * bf * tb_w)) * b_env
            left[b_start:b_end] += b_wave
            right[b_start:b_end] += b_wave

        # Gentle Rhodes jazz melody motif on each beat
        for mi, m_freq in enumerate(melody_seq[:beats_per_bar]):
            offset_beat = mi + (0.58 if (style in ("swing", "bossa") and mi % 2 == 1) else 0.0)
            m_start = start + int(round(offset_beat * beat_s * sr))
            m_len = int(round(beat_s * 0.95 * sr))
            m_end = min(n_samples, m_start + m_len)
            mn = m_end - m_start
            if mn <= 0:
                continue
            tm = np.arange(mn, dtype=np.float32) / float(sr)
            m_env = np.minimum(1.0, tm / 0.018) * np.exp(-tm * 3.1)
            m_wave = (0.11 * np.sin(2.0 * np.pi * m_freq * tm) + 0.025 * np.sin(4.0 * np.pi * m_freq * tm)) * m_env
            left[m_start:m_end] += m_wave * 0.85
            right[m_start:m_end] += m_wave * 1.10

    # Jazz Ride cymbal + soft brushed snare + subtle acoustic kick
    rng = np.random.default_rng(int(spec["seed"]))
    ride_len = int(0.09 * sr)
    tr = np.arange(ride_len, dtype=np.float32) / float(sr)
    ride_noise = np.diff(rng.normal(0.0, 1.0, ride_len + 1).astype(np.float32))
    ride_tone = 0.012 * ride_noise + 0.010 * np.sin(2.0 * np.pi * 3150.0 * tr) * np.sin(2.0 * np.pi * 410.0 * tr)
    ride_wave = ride_tone * np.exp(-tr * 26.0)

    brush_len = int(0.10 * sr)
    tbr = np.arange(brush_len, dtype=np.float32) / float(sr)
    br_noise = rng.normal(0.0, 1.0, brush_len).astype(np.float32)
    br_warm = np.convolve(br_noise, np.ones(10, dtype=np.float32) / 10.0, mode="same")
    brush_wave = 0.065 * br_warm * np.exp(-tbr * 24.0)

    kick_len = int(0.14 * sr)
    tk = np.arange(kick_len, dtype=np.float32) / float(sr)
    kf = 48.0 + 42.0 * np.exp(-tk * 38.0)
    kick_wave = 0.16 * np.sin(2.0 * np.pi * np.cumsum(kf) / float(sr)) * np.exp(-tk * 18.0)

    for beat_i in range(total_beats):
        pos = int(round(beat_i * beat_s * sr))
        in_bar = beat_i % beats_per_bar
        # Soft feather kick on beat 1 (and syncopated beat 2.5 for bossa)
        if in_bar == 0 or (style == "bossa" and in_bar == 2):
            ek = min(n_samples, pos + kick_len)
            left[pos:ek] += kick_wave[: ek - pos]
            right[pos:ek] += kick_wave[: ek - pos]
        # Brushed snare on beats 2 & 4 (or beat 2 for waltz)
        if (style == "waltz" and in_bar in (1, 2)) or (style != "waltz" and in_bar in (1, 3)):
            eb = min(n_samples, pos + brush_len)
            left[pos:eb] += brush_wave[: eb - pos] * 0.90
            right[pos:eb] += brush_wave[: eb - pos] * 1.08
        # Classic jazz ride pattern: ding - ding-a - ding
        for sub_off, vel in ((0.0, 1.0), (0.66 if style == "swing" else 0.5, 0.65)):
            rp = int(round((beat_i + sub_off) * beat_s * sr))
            if rp < n_samples:
                er = min(n_samples, rp + ride_len)
                left[rp:er] += vel * 0.85 * ride_wave[: er - rp]
                right[rp:er] += vel * 1.10 * ride_wave[: er - rp]

    # Smooth fade-in and fade-out (0.35s) so switching between the 10 jazz tracks is velvety smooth
    fade_n = int(0.35 * sr)
    left[:fade_n] *= np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
    right[:fade_n] *= np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
    left[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
    right[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)

    stereo = np.column_stack((left, right)).astype(np.float32)
    peak = float(np.max(np.abs(stereo))) or 1.0
    if peak > 0.85:
        stereo *= 0.85 / peak
    return stereo


def ensure_lofi_background_playing() -> bool:
    """Start or hot-swap seamless 10-track Jazz Quartet playlist on Windows default speaker output."""
    import threading
    try:
        import sounddevice as sd

        cur_stream = _LOFI_STATE.get("stream")
        if (
            cur_stream is not None
            and _LOFI_STATE.get("ver") == _LOFI_TARGET_VER
            and getattr(cur_stream, "active", False)
        ):
            return True

        if cur_stream is not None:
            try:
                cur_stream.stop()
                cur_stream.close()
            except Exception:
                pass
            _LOFI_STATE["stream"] = None

        if not _LOFI_STATE.get("enabled", True):
            return False

        sr = 22050
        # Render lightweight Track 1 only; build 2 additional tracks gently without choking CPU/GIL
        tracks_list = [_render_jazz_track(_JAZZ_PLAYLIST_SPECS[0], sr=sr)]
        _LOFI_STATE["tracks"] = tracks_list
        _LOFI_STATE["track_idx"] = 0
        _LOFI_STATE["pos"] = 0

        def _build_remaining_tracks():
            for spec in _JAZZ_PLAYLIST_SPECS[1:]:
                if _LOFI_STATE.get("ver") != _LOFI_TARGET_VER:
                    return
                try:
                    tracks_list.append(_render_jazz_track(spec, sr=sr))
                except Exception:
                    pass

        threading.Thread(target=_build_remaining_tracks, daemon=True).start()

        def _audio_cb(outdata, frames, _time_info, _status):
            if not _LOFI_STATE.get("enabled", True) or not tracks_list:
                outdata.fill(0.0)
                return
            gain = float(_LOFI_STATE.get("gain", 0.13))
            t_idx = int(_LOFI_STATE.get("track_idx", 0)) % len(tracks_list)
            pos = int(_LOFI_STATE.get("pos", 0))
            written = 0
            while written < frames:
                buf = tracks_list[t_idx]
                total_n = len(buf)
                if pos >= total_n:
                    t_idx = (t_idx + 1) % len(tracks_list)
                    pos = 0
                    buf = tracks_list[t_idx]
                    total_n = len(buf)
                take = min(frames - written, total_n - pos)
                outdata[written : written + take] = buf[pos : pos + take] * gain
                written += take
                pos += take
                if pos >= total_n:
                    t_idx = (t_idx + 1) % len(tracks_list)
                    pos = 0
            _LOFI_STATE["track_idx"] = t_idx
            _LOFI_STATE["pos"] = pos

        stream = sd.OutputStream(
            samplerate=sr,
            channels=2,
            dtype="float32",
            blocksize=2048,
            callback=_audio_cb,
        )
        stream.start()
        _LOFI_STATE["stream"] = stream
        _LOFI_STATE["ver"] = _LOFI_TARGET_VER
        return True
    except Exception:
        return False


def stop_lofi_background() -> None:
    """Stop and close the background Jazz audio stream when no HUD browser client is open."""
    _LOFI_STATE["enabled"] = False
    cur_stream = _LOFI_STATE.get("stream")
    if cur_stream is not None:
        try:
            cur_stream.stop()
            cur_stream.close()
        except Exception:
            pass
        _LOFI_STATE["stream"] = None


def set_lofi_background(enabled: Optional[bool] = None, volume: Optional[float] = None) -> Dict[str, object]:
    """Toggle or adjust Jazz background playlist volume live without refreshing."""
    if enabled is not None:
        _LOFI_STATE["enabled"] = bool(enabled)
    if volume is not None:
        _LOFI_STATE["gain"] = max(0.0, min(0.45, float(volume)))
    if _LOFI_STATE.get("enabled"):
        ensure_lofi_background_playing()
    elif enabled is False:
        stop_lofi_background()
    tracks_loaded = len(_LOFI_STATE.get("tracks") or [])
    cur_i = int(_LOFI_STATE.get("track_idx", 0)) % max(1, tracks_loaded)
    return {
        "enabled": bool(_LOFI_STATE.get("enabled", False)),
        "volume": float(_LOFI_STATE.get("gain", 0.13)),
        "active": bool(getattr(_LOFI_STATE.get("stream"), "active", False)),
        "tracks_loaded": tracks_loaded,
        "current_track": _JAZZ_PLAYLIST_SPECS[cur_i]["name"],
    }


# Keep background Jazz silent at startup until a browser client opens N.O.R.A. at http://127.0.0.1:8080
if _LOFI_STATE.get("enabled"):
    ensure_lofi_background_playing()
else:
    stop_lofi_background()

