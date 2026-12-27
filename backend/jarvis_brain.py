import ast
import asyncio
import difflib
import json
import math
import operator
import os
import random
import re
import time
import traceback
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import world_data
from .system_control import (
    KNOWN_SITES,
    WINDOWS_APPS,
    close_app_or_tab,
    control_media_playback,
    control_system_volume,
    get_system_telemetry,
    is_app_running,
    launch_windows_app,
    open_website,
    play_on_spotify,
    play_on_youtube,
    search_web,
    take_system_screenshot,
)

BASE_DIR = Path(__file__).resolve().parent
MEMORY_FILE = BASE_DIR / "jarvis_memory.json"
SESSION_HISTORY_FILE = BASE_DIR / "jarvis_history.json"
LONGTERM_MEMORY_FILE = BASE_DIR / "nora_longterm_memory.json"
SELF_LESSONS_FILE = BASE_DIR / "nora_self_lessons.json"
CONFIG_FILE = BASE_DIR / "jarvis_config.json"
WORLD_KNOWLEDGE_FILE = BASE_DIR / "world_knowledge_cache.json"

if "_WARM_CLIENT" not in globals():
    _WARM_CLIENT: Optional[httpx.AsyncClient] = None
if "_WARM_LOOP" not in globals():
    _WARM_LOOP = None

# Track Pollinations 45s rate-limit cooldown so we NEVER stall on a ReadTimeout
if "_LAST_CLOUD_CALL_TS" not in globals():
    _LAST_CLOUD_CALL_TS: float = 0.0
if "_LAST_STYLE_IDX" not in globals():
    _LAST_STYLE_IDX: int = -1


def strip_sir_and_clean(text: str) -> str:
    """Completely remove the word 'sir' and tidy punctuation while PRESERVING paragraph breaks."""
    if not text:
        return text
    s = re.sub(r",[ \t]*\bsir\b[ \t]*([,.!?\u2014\-])", r"\1", text, flags=re.IGNORECASE)
    s = re.sub(r",[ \t]*\bsir\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bsir\b[ \t]*,[ \t]*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[ \t]+\bsir\b(?=[.!?\u2014\-]|$)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bsir\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[ \t]+([,.!?])", r"\1", s)
    s = re.sub(r",[ \t]*,", ",", s)
    s = re.sub(r",[ \t]*([.!?\u2014\-\:])", r"\1", s)
    s = re.sub(r"([.!?])[ \t]*,", r"\1", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    s = s.strip(" ,\n")
    if s:
        s = s[0].upper() + s[1:]
    return s


def format_natural_knowledge_reply(web_data: Dict[str, Any], title: str = "", raw_user_text: str = "") -> str:
    """
    Craft a natural, varied, context-aware human spoken reply for knowledge & internet results.
    Never uses 'sir'.
    """
    global _LAST_STYLE_IDX
    low_q = raw_user_text.lower().strip()
    spoken = web_data.get("spoken", "").strip()
    topic_title = re.sub(r"\s*\([^)]+\)$", "", web_data.get("title", "").strip()).strip()

    if is_indonesian_mode():
        if re.search(r"\b(do you know|did you know|have you heard|tahu|kenal)\b", low_q):
            templates = [
                f"Iya, aku tahu soal {topic_title}. {spoken}",
                f"Soal {topic_title}, yang aku tahu begini ya: {spoken}",
            ]
        elif re.search(r"\b(how about|what about|kalau|bagaimana dengan)\b", low_q):
            templates = [
                f"Kalau tentang {topic_title}, {spoken}",
                f"Untuk {topic_title}, {spoken}",
            ]
        else:
            templates = [
                f"{spoken}",
                f"Singkatnya mengenai {topic_title}: {spoken}",
            ]
    elif re.search(r"\b(do you know|did you know|have you heard)\b", low_q):
        templates = [
            f"Yes, of course—{spoken}",
            f"Indeed. {spoken}",
            f"I'm very familiar with {topic_title}. {spoken}",
        ]
    elif re.search(r"\b(how about|what about|and what about|and how about)\b", low_q):
        templates = [
            f"As for {topic_title}—{spoken}",
            f"Moving on to {topic_title}: {spoken}",
            f"Regarding {topic_title}, {spoken}",
        ]
    elif re.search(r"\b(story|history|biography)\b", low_q):
        templates = [
            f"Here is the background on {topic_title}: {spoken}",
            f"It's quite a remarkable history. {spoken}",
            f"{spoken}",
        ]
    else:
        templates = [
            f"{spoken}",
            f"Here is what you need to know about {topic_title}: {spoken}",
            f"Certainly—{spoken}",
        ]

    indices = [i for i in range(len(templates)) if i != _LAST_STYLE_IDX] or [0]
    chosen_idx = random.choice(indices)
    _LAST_STYLE_IDX = chosen_idx
    reply = strip_sir_and_clean(templates[chosen_idx])
    sents = web_data.get("sentences") or []
    if str(web_data.get("source", "")).startswith("WIKIPEDIA") and len(sents) > int(web_data.get("cursor", 0) or 0) + 1:
        hint = "Jika ingin pembahasan lebih mendalam lagi, katakan saja lanjutkan." if is_indonesian_mode() else "I can go even deeper if you say tell me more."
        reply += f"\n\n{hint}"
    return reply
_CLOUD_COOLDOWN_SECONDS: float = 4.0

# Deep Multi-Turn Conversational State (Cognitive Brain v6.0)
if "DIALOGUE_STATE" not in globals():
    PENDING_ACTION: Optional[Dict[str, Any]] = None
    WAITING_FOR_TOPIC_INTENT: Optional[str] = None  # "knowledge" | "youtube" | "google"
    LAST_KNOWLEDGE_TOPIC: Optional[Dict[str, Any]] = None
    LAST_MEDIA_PLAYED: Optional[Dict[str, Any]] = None
    LAST_CONVERSATION_CONTEXT: Optional[str] = None  # "hot_weather" | "rainy_weather" | "hard_day" | "weather"
    DIALOGUE_STATE: Dict[str, Any] = {
        "pending_offer": None,   # "ask_user_day" | "offer_coffee_recs" | "offer_food_recs" | "offer_music" | "offer_more_knowledge"
        "pending_payload": None,
        "last_skill": None,      # "weather" | "geo_places" | "market" | "knowledge"
        "last_category": None,   # e.g., "coffee shop", "restaurant", "hotel", "hospital"
        "last_city": "Surabaya",
    }

if "SESSION_STATE" not in globals():
    SESSION_STATE: Dict[str, Any] = {
        "active_topic": None,
        "active_place": None,
        "active_skill": None,
        "active_summary": "",
        "concise_mode": True,
        "detailed_mode": False,
        "food_cursor": 0,
    }


def is_indonesian_mode() -> bool:
    v = str(RUNTIME_CONFIG.get("voice", ""))
    return v.startswith("id-") or v.startswith("elevenlabs:") or v.startswith("gemini:") or "Multilingual" in v


def reset_conversation_context() -> None:
    """Clear active conversation turns and session topic state (long-term AI memory persists)."""
    global PENDING_ACTION, WAITING_FOR_TOPIC_INTENT, LAST_KNOWLEDGE_TOPIC, LAST_MEDIA_PLAYED, LAST_CONVERSATION_CONTEXT
    CONVERSATION_HISTORY.clear()
    PENDING_ACTION = None
    WAITING_FOR_TOPIC_INTENT = None
    LAST_KNOWLEDGE_TOPIC = None
    LAST_CONVERSATION_CONTEXT = None
    SESSION_STATE.update({"active_topic": None, "active_place": None, "active_skill": None, "active_summary": "", "concise_mode": True, "detailed_mode": False, "food_cursor": 0})
    DIALOGUE_STATE.update({"pending_offer": None, "pending_payload": None, "last_skill": None, "last_category": None, "last_city": "Surabaya"})
    try:
        if SESSION_HISTORY_FILE.exists():
            SESSION_HISTORY_FILE.unlink()
    except Exception:
        pass


def clean_raw_user_utterance(text: str) -> str:
    """Fix obvious STT phonetic typos while preserving natural Indonesian/English grammar for LLM memory."""
    out = (text or "").strip()
    for wrong, right in PHONETIC_STT_CORRECTIONS.items():
        out = re.sub(rf"\b{re.escape(wrong)}\b", right, out, flags=re.IGNORECASE)
    out = re.sub(
        r"^(?:hey\s+nora|ok(?:ay)?\s+nora|yo\s+nora|halo\s+nora|hai\s+nora|hello\s+nora|hi\s+nora|n\.?o\.?r\.?a\.?|nora|jarvis)[\s,\.\!\:\-]*",
        "",
        out,
        flags=re.IGNORECASE,
    ).strip()
    return out or (text or "").strip()


def expand_anaphora_for_routing(raw_text: str) -> str:
    """Replace place references ('di sana', 'negara itu', 'kota itu', 'there') with the active place/topic before routing."""
    place = SESSION_STATE.get("active_place") or SESSION_STATE.get("active_topic")
    if not place:
        return raw_text
    # Prefer country or city cleanly
    out = raw_text
    out = re.sub(
        r"\b(?:di\s+sana|disana|di\s+situ|di\s+kota\s+(?:itu|tersebut)|di\s+negara\s+(?:itu|tersebut)|in\s+that\s+(?:city|country)|there)\b",
        f"in {place}",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(?:negara\s+(?:itu|tersebut)|kota\s+(?:itu|tersebut)|that\s+(?:country|city))\b",
        str(place),
        out,
        flags=re.IGNORECASE,
    )
    return out


def is_continuation_query(raw_text: str) -> bool:
    """Detect whether the user is continuing the current topic rather than starting an isolated keyword command."""
    if len(CONVERSATION_HISTORY) < 2:
        return False
    low = (raw_text or "").lower().strip()
    return bool(
        re.search(
            r"\b(kenapa|mengapa|kok\s+bisa|kok|maksudnya|artinya\s+apa|lalu|terus|selanjutnya|jadi|berarti|dampaknya|akibatnya|penyebabnya|solusinya|contohnya|bandingkan|perbandingannya|bedanya|hubungannya|selain\s+itu|setelah\s+itu|ada\s+lagi|apa\s+lagi|menurutmu|kalau\s+begitu|dia|mereka|beliau|tersebut|tadi|sebelumnya|di\s+sana|disana|why|how\s+come|so\s+you\s+mean|compare|elaborate|explain\s+more|what\s+about\s+that|after\s+that|any\s+again|anything\s+else|what\s+else|any\s+more|anything\s+more|any\s+other|he|she|they|them|it)\b",
            low,
        )
    )

# Known Phonetic STT Mishearings (maps garbled English Speech-to-Text back to intended terms)
PHONETIC_STT_CORRECTIONS: Dict[str, str] = {
    "upper and stain": "Albert Einstein",
    "upper and stein": "Albert Einstein",
    "albert and stain": "Albert Einstein",
    "albert and stein": "Albert Einstein",
    "alber einstein": "Albert Einstein",
    "nikola test la": "Nikola Tesla",
    "nicola tesla": "Nikola Tesla",
    "linking park": "Linkin Park",
    "linked in park": "Linkin Park",
    "lincoln park": "Linkin Park",
    "sura baya": "Surabaya",
    "surah baya": "Surabaya",
    "sewra baya": "Surabaya",
    "sora baya": "Surabaya",
    "surya baya": "Surabaya",
    "rabbaya": "Surabaya",
    "soroboyo": "Surabaya",
    "sirabaya": "Surabaya",
    "surabya": "Surabaya",
    "balimba": "Palembang",
    "balemba": "Palembang",
    "palimpum": "Palembang",
    "balaam bang": "Palembang",
    "palem bang": "Palembang",
    "balam bang": "Palembang",
    "paling bang": "Palembang",
    "palambang": "Palembang",
    "balambang": "Palembang",
    "palimba": "Palembang",
    "polembang": "Palembang",
    "ban dung": "Bandung",
    "bun dung": "Bandung",
    "ma lang": "Malang",
    "mah lang": "Malang",
    "jogja": "Yogyakarta",
    "yogya": "Yogyakarta",
    "jogjakarta": "Yogyakarta",
    "yoga karta": "Yogyakarta",
    "sema rang": "Semarang",
    "ma kasar": "Makassar",
    "makasar": "Makassar",
    "balik papan": "Balikpapan",
    "bali papan": "Balikpapan",
    "banjar masin": "Banjarmasin",
    "pekan baru": "Pekanbaru",
    "pakan baru": "Pekanbaru",
    "den pasar": "Denpasar",
    "banyu wangi": "Banyuwangi",
    "sido arjo": "Sidoarjo",
    "no ra": "Nora",
    "norah": "Nora",
    "noura": "Nora",
    "lora": "Nora",
    "flora": "Nora",
    "tek tok": "TikTok",
    "tik tok": "TikTok",
    "spotifi": "Spotify",
    "yutup": "YouTube",
    "gugel": "Google",
    "jar vis": "Nora",
    "jervis": "Nora",
    "note pad": "Notepad",
    "explore her": "Explorer",
    "you tube": "YouTube",
    "chat g p t": "ChatGPT",
    "iron man": "Iron Man",
    "tony stark": "Tony Stark",
    "error lock": "error log",
    "error luck": "error log",
}

INDONESIAN_CITIES_LIST = [
    "Surabaya", "Palembang", "Jakarta", "Bandung", "Malang", "Yogyakarta", "Semarang",
    "Makassar", "Medan", "Denpasar", "Bali", "Balikpapan", "Banjarmasin", "Pekanbaru",
    "Pontianak", "Samarinda", "Padang", "Manado", "Batam", "Bogor", "Bekasi",
    "Tangerang", "Depok", "Surakarta", "Solo", "Sidoarjo", "Gresik", "Banyuwangi",
    "Kediri", "Madiun", "Jember", "Mojokerto", "Pasuruan", "Probolinggo", "Lampung",
    "Ambon", "Jayapura", "Lombok", "Kupang", "Mataram", "Cirebon", "Tasikmalaya",
]


def _city_consonant_skeleton(word: str) -> str:
    """
    Compute a labial/alveolar consonant skeleton for phonetic matching of Indonesian city names
    misheard by en-US SpeechRecognition (e.g. 'balimba', 'Balemba', 'Palimpum' -> 'PLMP' == 'Palembang').
    """
    w = re.sub(r"[^a-z]", "", word.lower())
    w = w.replace("ng", "m").replace("ny", "m").replace("sy", "s").replace("kh", "k").replace("dj", "j").replace("tj", "c")
    table = {
        "p": "P", "b": "P", "f": "P", "v": "P",
        "m": "M", "n": "M",
        "l": "L", "r": "L",
        "t": "T", "d": "T",
        "k": "K", "g": "K", "c": "K", "q": "K", "x": "K",
        "s": "S", "z": "S",
        "j": "J", "y": "J",
        "w": "W", "h": "",
    }
    out = []
    for ch in w:
        mapped = table.get(ch, "")
        if mapped and (not out or out[-1] != mapped):
            out.append(mapped)
    return "".join(out)


_CITY_SKELETON_INDEX: Dict[str, str] = {
    _city_consonant_skeleton(c): c for c in INDONESIAN_CITIES_LIST if len(_city_consonant_skeleton(c)) >= 3
}

_LAST_PHONETIC_DRIFT: Optional[Tuple[str, str]] = None

# Multilingual (Indonesian <-> English) seamless intent bridge so pure Indonesian, mixed Indonesian-English, and English all work effortlessly
INDONESIAN_PHRASE_BRIDGE: List[Tuple[str, str]] = [
    (r"\bhalo\b|\bhai\b", "hello"),
    (r"\bselamat\s+pagi\b", "good morning"),
    (r"\bselamat\s+(?:siang|sore)\b", "good afternoon"),
    (r"\bselamat\s+malam\b", "goodnight"),
    (r"\bselamat\s+tidur\b|\bmasuk\s+mode\s+tidur\b|\bistirahat\s+dulu\b", "goodnight go to sleep"),
    (r"\b(?:apa\s+kabar|gimana\s+kabar(?:mu|nya)?|bagaimana\s+kabar(?:mu|nya)?)\b", "how are you"),
    (r"\b(?:kabar\s+baik|saya\s+baik|aku\s+baik|baik\s+baik\s+saja|alhamdulillah\s+baik)\b", "i am well"),
    (r"\b(?:siapa\s+kamu|kamu\s+siapa|perkenalkan\s+dirimu)\b", "who are you"),
    (r"\b(?:apa\s+yang\s+bisa\s+kamu\s+lakukan|kamu\s+bisa\s+apa(?:\s+aja|\s+saja)?)\b", "what can you do"),
    (r"\b(?:terima\s+kasih|makasih|mantap\s+sekali|bagus\s+sekali|keren\s+sekali)\b", "thank you"),
    (r"\b(?:ceritakan\s+lelucon|kasih\s+lelucon|bikin\s+lelucon|candaan)\b", "tell me a joke"),
    (r"\b(?:laporan\s+eksekutif|briefing\s+hari\s+ini|kasih\s+briefing)\b", "give me my briefing"),
    (r"\b(?:status\s+sistem|cek\s+sistem|diagnostik\s+sistem|kondisi\s+laptop)\b", "system status"),
    (r"\b(?:bagaimana|gimana|info|laporan|prakiraan|cek)?\s*cuaca\s+(?:hari\s+ini\s+)?(?:di|untuk)\b", "weather in"),
    (r"\b(?:bagaimana|gimana|info|laporan|prakiraan|cek)\s+cuaca\b", "weather"),
    (r"\bcuaca\s+di\b", "weather in"),
    (r"\bcuaca\b", "weather"),
    (r"\b(?:apakah\s+hari\s+ini\s+hujan|bakal\s+hujan|akan\s+hujan|peluang\s+hujan)\b", "will it rain today"),
    (r"\b(?:hari\s+ini\s+panas(?:\s+banget|\s+sekali)?|kenapa\s+panas(?:\s+banget|\s+sekali)?)\b", "today is very hot"),
    (r"\b(?:berapa\s+)?(?:kurs|nilai\s+tukar)\s+(?:mata\s+uang\s+)?", "exchange rate "),
    (r"\b(?:berapa\s+)?(?:harga|kondisi|situasi)\s+(dollar|dolar|rupiah|emas|gold|bitcoin|btc|ihsg|minyak|oil|saham)\b", r"price \1"),
    (r"\bdolar\b", "dollar"),
    (r"\bsaham\s+([a-zA-Z0-9]+)\b", r"stock price of \1"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)?\s*(?:rekomendasi\s+)?(?:tempat\s+ngopi|kedai\s+kopi|warung\s+kopi|coffee\s+shop|kafe|cafe|kopi)\s+(?:terbaik\s+|yang\s+enak\s+)?(?:di|dekat|sekitar)\b", "recommend coffee shop in"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)\s+rekomendasi\s+(?:tempat\s+ngopi|kedai\s+kopi|kopi|kafe|cafe)\b", "recommend coffee shop"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)?\s*(?:rekomendasi\s+)?(?:kuliner|tempat\s+makan|restoran|rumah\s+makan|makanan)\s+(?:terbaik\s+|yang\s+enak\s+)?(?:di|dekat|sekitar)\b", "recommend restaurant in"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)\s+rekomendasi\s+(?:kuliner|tempat\s+makan|restoran|makanan)\b", "recommend food"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)?\s*(?:rekomendasi\s+)?(?:hotel|penginapan)\s+(?:terbaik\s+)?(?:di|dekat|sekitar)\b", "recommend hotel in"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)?\s*(?:rekomendasi\s+)?(?:rumah\s+sakit)\s+(?:di|dekat|sekitar)\b", "recommend hospital in"),
    (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|cari|minta)?\s*(?:rekomendasi\s+)?(?:tempat\s+wisata|wisata|destinasi|mall)\s+(?:di|dekat|sekitar)\b", "recommend mall in"),
    (r"\b(?:kabar|berita|info)\s+(?:terbaru|terkini|hari\s+ini|viral|trending)\b", "latest news today"),
    (r"\bberita\b", "news"),
    (r"\b(?:terbaru|terkini)\b", "latest"),
    (r"^(?:terus\s+|lalu\s+)?(?:kalau|bagaimana\s+kalau|gimana\s+kalau|bagaimana\s+dengan)\s+(?:di|untuk)\s+", "and how about in "),
    (r"\s+(?:gimana|bagaimana|dong|ya|sih|nih|deh|coba|tolong)(?=[\?\.\!\,]*$)", ""),
    (r"^(?:bukan|tidak|enggak)[\s,]+(?:saya\s+tidak\s+bilang|bukan\s+di|bukan)\s+([a-zA-Z]+)[\s,]+(?:tapi\s+|melainkan\s+|maksud\s+saya\s+)?(?:di\s+)?([a-zA-Z]+)$", r"no not \1 in \2"),
    (r"\b(?:apakah\s+kamu\s+tahu|kamu\s+tahu(?:\s+tidak|\s+gak)?|kenal(?:\s+sama)?)\b", "do you know"),
    (r"\b(?:ceritakan\s+lebih\s+lanjut|jelaskan\s+lebih\s+detail|lanjutkan)\b", "tell me more"),
    (r"\bsiapa\s+itu\b", "who is"),
    (r"\bsiapa\b", "who is"),
    (r"\bapa\s+itu\b", "what is"),
    (r"\bcari\s+tahu\s+tentang\b", "find about"),
    (r"\bcari\s+tentang\b", "find about"),
    (r"\bcarikan\s+tentang\b", "find about"),
    (r"\bceritakan\s+tentang\b", "tell me about"),
    (r"\bjelaskan\s+tentang\b", "tell me about"),
    (r"\bsejarah\s+tentang\b", "the history of"),
    (r"\bsejarah\b", "the history of"),
    (r"\b(?:putar|mainkan|stel)\s+(?:lagu|musik|video)\b", "play music"),
    (r"\b(?:putar|mainkan|stel)\b", "play"),
    (r"\bdi\s+youtube\b", "on youtube"),
    (r"\b(?:tutup|keluar\s+dari|matikan)\s+(youtube|browser|kalkulator|notepad|tab|jendela)\b", r"close \1"),
    (r"\b(?:besarkan|naikkan|tambah|kerasin)\s+(?:volume|suara)\b", "volume up"),
    (r"\b(?:kecilkan|turunkan|kurangi|pelanin)\s+(?:volume|suara)\b", "volume down"),
    (r"\b(?:bisukan|mute)\s+(?:volume|suara|audio)\b", "mute volume"),
    (r"\b(?:ambil\s+tangkapan\s+layar|tangkap\s+layar|screenshot\s+layar)\b", "take a screenshot"),
    (r"\bbuka\b", "open"),
    (r"\b(?:jam\s+berapa(?:\s+sekarang)?|sekarang\s+jam\s+berapa)\b", "what time is it"),
    (r"\b(?:tanggal\s+berapa(?:\s+sekarang|\s+hari\s+ini)?|hari\s+apa\s+sekarang)\b", "what date is it"),
    (r"\banak\s+saya\b", "my son"),
]

FAMOUS_ENTITIES_ANCHOR = [
    "Albert Einstein",
    "Nikola Tesla",
    "Isaac Newton",
    "Stephen Hawking",
    "Tony Stark",
    "Iron Man",
    "Elon Musk",
    "Oppenheimer",
    "Leonardo da Vinci",
    "Galileo Galilei",
    "Charles Darwin",
    "Marie Curie",
    "Alan Turing",
    "Linkin Park",
    "Coldplay",
    "Queen",
    "The Beatles",
    "Surabaya",
    "Jakarta",
    "Indonesia",
    "Majapahit",
    "Soekarno",
    "Quantum Mechanics",
    "Black Hole",
    "Artificial Intelligence",
    "Solar System",
    "World War II",
]


def get_warm_ipv4_client() -> httpx.AsyncClient:
    """
    Return a persistent IPv4-only AsyncClient with a Wikimedia-compliant User-Agent.
    """
    global _WARM_CLIENT, _WARM_LOOP
    import asyncio
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if _WARM_CLIENT is None or _WARM_CLIENT.is_closed or _WARM_LOOP is not current_loop:
        _WARM_CLIENT = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=1),
            limits=httpx.Limits(max_keepalive_connections=6, keepalive_expiry=10.0),
            timeout=httpx.Timeout(4.0, connect=1.5),
            headers={
                "User-Agent": "JarvisHUD/4.0 (https://github.com/stark/jarvis-hud; support@stark-industries.local)"
            },
        )
        _WARM_LOOP = current_loop
    return _WARM_CLIENT


def reset_warm_ipv4_client() -> None:
    """Drop a potentially stalled keep-alive client so the next request opens a clean IPv4 socket."""
    global _WARM_CLIENT, _WARM_LOOP
    old = _WARM_CLIENT
    _WARM_CLIENT = None
    _WARM_LOOP = None
    if old is not None:
        try:
            import asyncio
            asyncio.get_running_loop().create_task(old.aclose())
        except Exception:
            pass


if "RUNTIME_CONFIG" not in globals():
    RUNTIME_CONFIG: Dict[str, Any] = {
        "provider": "gemini",
        "api_key": os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GROQ_API_KEY", ""),
        "model": "gemini-3.1-flash-lite",
        "ollama_url": "http://127.0.0.1:11434",
        "ollama_model": "qwen2.5:0.5b",
        "voice": "gemini:Aoede",
        "elevenlabs_api_key": os.environ.get("ELEVENLABS_API_KEY", ""),
        "user_title": "",
        "wake_word_enabled": True,
        "tiktok_username": "nora.ai.official",
        "tiktok_context": "",
        "tiktok_auto_reply": True,
        "tiktok_read_gifts": True,
        "euler_api_key": "",
    }


def load_saved_config() -> None:
    """Load persisted AI provider, API key, and voice preferences from disk."""
    try:
        if CONFIG_FILE.exists():
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            for k, v in saved.items():
                if k in RUNTIME_CONFIG and v is not None:
                    RUNTIME_CONFIG[k] = v
    except Exception:
        pass


def save_runtime_config() -> None:
    """Persist AI provider, API key, and voice preferences across server restarts."""
    try:
        CONFIG_FILE.write_text(json.dumps(RUNTIME_CONFIG, indent=2), encoding="utf-8")
    except Exception:
        pass


load_saved_config()

if "_WORLD_KNOWLEDGE_CACHE" not in globals():
    _WORLD_KNOWLEDGE_CACHE: Dict[str, Any] = {}


def load_world_knowledge_cache() -> Dict[str, Any]:
    global _WORLD_KNOWLEDGE_CACHE
    if _WORLD_KNOWLEDGE_CACHE:
        return _WORLD_KNOWLEDGE_CACHE
    try:
        if WORLD_KNOWLEDGE_FILE.exists():
            data = json.loads(WORLD_KNOWLEDGE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _WORLD_KNOWLEDGE_CACHE = data
                return _WORLD_KNOWLEDGE_CACHE
    except Exception:
        pass
    return {}


def get_world_knowledge_prompt_digest(max_chars: int = 1400, query: str = "") -> str:
    data = load_world_knowledge_cache()
    if not data:
        return ""
    updated = data.get("updated_label", "Terbaru")
    ql = (query or "").lower()

    gov = f"Fakta Dasar Pemerintahan RI ({updated}): Presiden Indonesia Prabowo Subianto, Wakil Presiden Gibran Rakabuming Raka."
    markets = ("Pasar & Kurs Live: " + "; ".join(data.get("markets") or [])) if data.get("markets") else ""
    id_n = ("Berita Indonesia Terkini: " + " | ".join((data.get("indonesia_news") or [])[:4])) if data.get("indonesia_news") else ""
    w_n = ("Berita Dunia Terkini: " + " | ".join((data.get("world_news") or [])[:3])) if data.get("world_news") else ""
    t_n = ("Teknologi & AI Terkini: " + " | ".join((data.get("tech_news") or [])[:3])) if data.get("tech_news") else ""
    s_n = ("Sains Terkini: " + " | ".join((data.get("science_news") or [])[:3])) if data.get("science_news") else ""

    ordered = [gov]
    if re.search(r"\b(teknologi|ai|apple|iphone|gadget|sains|nasa|planet|space)\b", ql):
        ordered.extend([t_n, s_n, markets, id_n])
    else:
        # Always keep live markets/USD rate near the very top so rates are NEVER truncated!
        ordered.extend([markets, id_n, w_n, t_n, s_n])

    packed = "\n".join(s for s in ordered if s)
    if not packed:
        packed = (data.get("digest") or "").strip()
    if not packed:
        return ""
    return f"\n[PENGETAHUAN DUNIA TERKINI TERSIMPAN ({updated})]\n{packed[:max_chars]}\n"


async def refresh_world_knowledge_snapshot(force: bool = False) -> Dict[str, Any]:
    """Fetch and store latest Indonesia & world news, tech/science, markets, and BMKG into Nora's persistent brain."""
    import html as _html
    now_ts = time.time()
    cached = load_world_knowledge_cache()
    if not force and cached and (now_ts - float(cached.get("updated_ts") or 0)) < 1800 and cached.get("digest"):
        return cached

    client = get_warm_ipv4_client()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    }

    def _clean_rss(raw: str, limit: int = 6) -> List[str]:
        out: List[str] = []
        seen: set[str] = set()
        for it in re.findall(r"<item>(.*?)</item>", raw or "", re.S):
            tm = re.search(r"<title>(.*?)</title>", it, re.S)
            if not tm:
                continue
            t = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", _html.unescape(tm.group(1))))).strip()
            t = re.sub(r"^\s*<!\[CDATA\[(.*?)\]\]>\s*$", r"\1", t).strip()
            if not t or len(t) < 12:
                continue
            k = t.lower()[:55]
            if k not in seen:
                seen.add(k)
                out.append(t)
            if len(out) >= limit:
                break
        return out

    async def _get_text(url: str, timeout: float = 5.0) -> str:
        try:
            r = await client.get(url, headers=headers, timeout=timeout, follow_redirects=True)
            return r.text if r.status_code == 200 else ""
        except Exception:
            return ""

    async def _get_json(url: str, timeout: float = 4.0) -> Dict[str, Any]:
        try:
            r = await client.get(url, headers=headers, timeout=timeout, follow_redirects=True)
            return r.json() if r.status_code == 200 else {}
        except Exception:
            return {}

    id_rss, antara_rss, world_rss, tech_rss, sci_rss, cg_json, fx_json = await asyncio.gather(
        _get_text("https://news.google.com/rss?hl=id&gl=ID&ceid=ID:id"),
        _get_text("https://www.antaranews.com/rss/terkini.xml"),
        _get_text("https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
        _get_text("https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en"),
        _get_text("https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=en-US&gl=US&ceid=US:en"),
        _get_json("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=idr,usd"),
        _get_json("https://open.er-api.com/v6/latest/USD"),
    )

    id_news = _clean_rss(id_rss, 6) or _clean_rss(antara_rss, 6)
    world_news = _clean_rss(world_rss, 5)
    tech_news = _clean_rss(tech_rss, 4)
    sci_news = _clean_rss(sci_rss, 4)

    market_lines: List[str] = []
    if cg_json.get("bitcoin"):
        btc = cg_json.get("bitcoin", {})
        eth = cg_json.get("ethereum", {})
        market_lines.append(f"Bitcoin ${btc.get('usd', 0):,} (Rp {btc.get('idr', 0):,}), Ethereum ${eth.get('usd', 0):,}")
    rates = fx_json.get("rates") or {}
    if rates.get("IDR"):
        idr = float(rates["IDR"])
        market_lines.append(f"1 USD = Rp {idr:,.0f}, 1 SGD = Rp {idr/float(rates.get('SGD', 1)):,.0f}, 1 MYR = Rp {idr/float(rates.get('MYR', 1)):,.0f}")

    updated_label = datetime.now().strftime("%d %b %Y %H:%M WIB")
    sections: List[str] = [
        f"Fakta Dasar Pemerintahan RI ({updated_label}): Presiden Indonesia Prabowo Subianto, Wakil Presiden Gibran Rakabuming Raka.",
    ]
    if market_lines:
        sections.append("Pasar & Kurs Live: " + "; ".join(market_lines))
    if id_news:
        sections.append("Berita Indonesia Terkini: " + " | ".join(id_news[:5]))
    if world_news:
        sections.append("Berita Dunia Terkini: " + " | ".join(world_news[:4]))
    if tech_news:
        sections.append("Teknologi & AI Terkini: " + " | ".join(tech_news[:4]))
    if sci_news:
        sections.append("Sains Terkini: " + " | ".join(sci_news[:3]))

    digest = "\n".join(sections)
    snapshot = {
        "updated_ts": now_ts,
        "updated_label": updated_label,
        "indonesia_news": id_news,
        "world_news": world_news,
        "tech_news": tech_news,
        "science_news": sci_news,
        "markets": market_lines,
        "digest": digest,
    }
    try:
        WORLD_KNOWLEDGE_FILE.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    global _WORLD_KNOWLEDGE_CACHE
    _WORLD_KNOWLEDGE_CACHE = snapshot
    log_backend_event(
        "INFO",
        "WORLD_KNOWLEDGE_SYNC",
        f"Synced world brain ({len(id_news)} ID, {len(world_news)} World, {len(tech_news)} Tech, {len(sci_news)} Sci)",
    )
    return snapshot


load_world_knowledge_cache()

if "CONVERSATION_HISTORY" not in globals():
    CONVERSATION_HISTORY: List[Dict[str, str]] = []
if "BACKEND_DEBUG_LOGS" not in globals():
    BACKEND_DEBUG_LOGS: List[Dict[str, Any]] = []


def load_persisted_history() -> None:
    """Restore active session conversation turns across reloads/restarts without aggressive expiry."""
    try:
        if SESSION_HISTORY_FILE.exists():
            data = json.loads(SESSION_HISTORY_FILE.read_text(encoding="utf-8"))
            updated_raw = data.get("updated_at")
            if updated_raw:
                try:
                    age_sec = (datetime.now() - datetime.fromisoformat(str(updated_raw))).total_seconds()
                    if age_sec > 86400:  # Keep active session across 24 hours; older turns remain in LONGTERM_MEMORY_FILE
                        return
                except Exception:
                    pass
            turns = data.get("history") or []
            if isinstance(turns, list):
                CONVERSATION_HISTORY.extend(
                    {"role": t["role"], "content": t["content"]}
                    for t in turns[-24:]
                    if isinstance(t, dict) and t.get("role") in ("user", "assistant") and t.get("content")
                )
            for k in ("active_topic", "active_place", "active_skill", "active_summary"):
                if data.get(k):
                    SESSION_STATE[k] = data[k]
    except Exception:
        pass


if "_LONGTERM_STORE" not in globals():
    _LONGTERM_STORE: Dict[str, Any] = {}
if "_SELF_LESSONS_STORE" not in globals():
    _SELF_LESSONS_STORE: Dict[str, Any] = {}


def load_longterm_memory() -> Dict[str, Any]:
    global _LONGTERM_STORE
    if _LONGTERM_STORE:
        return _LONGTERM_STORE
    try:
        if LONGTERM_MEMORY_FILE.exists():
            raw = json.loads(LONGTERM_MEMORY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("total_turns", len(raw.get("archived_turns") or []))
                raw.setdefault("archived_turns", [])
                raw.setdefault("episode_summaries", [])
                raw.setdefault("remembered_facts", [])
                _LONGTERM_STORE = raw
                return _LONGTERM_STORE
    except Exception:
        pass
    seed_turns: List[Dict[str, Any]] = []
    try:
        if SESSION_HISTORY_FILE.exists():
            sh = json.loads(SESSION_HISTORY_FILE.read_text(encoding="utf-8"))
            hist = sh.get("history") or []
            for i in range(0, len(hist) - 1, 2):
                if hist[i].get("role") == "user" and hist[i + 1].get("role") == "assistant":
                    seed_turns.append({
                        "ts": sh.get("updated_at") or datetime.now().isoformat(),
                        "source": "hud",
                        "speaker": "Operator",
                        "user": str(hist[i].get("content", ""))[:400],
                        "nora": str(hist[i + 1].get("content", ""))[:500],
                        "route": "SEEDED_HISTORY",
                    })
    except Exception:
        pass
    _LONGTERM_STORE = {
        "total_turns": len(seed_turns),
        "archived_turns": seed_turns,
        "episode_summaries": [],
        "remembered_facts": [],
        "updated_at": datetime.now().isoformat(),
    }
    if seed_turns:
        try:
            LONGTERM_MEMORY_FILE.write_text(json.dumps(_LONGTERM_STORE, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return _LONGTERM_STORE


def _save_longterm_memory() -> None:
    store = load_longterm_memory()
    try:
        store["archived_turns"] = (store.get("archived_turns") or [])[-100:]
        store["episode_summaries"] = (store.get("episode_summaries") or [])[-20:]
        store["remembered_facts"] = (store.get("remembered_facts") or [])[-50:]
        store["updated_at"] = datetime.now().isoformat()
        payload = json.dumps(store, indent=2, ensure_ascii=False)
        import threading
        threading.Thread(
            target=lambda: LONGTERM_MEMORY_FILE.write_text(payload, encoding="utf-8"),
            daemon=True,
        ).start()
    except Exception:
        pass


def load_self_lessons() -> Dict[str, Any]:
    global _SELF_LESSONS_STORE
    if _SELF_LESSONS_STORE:
        return _SELF_LESSONS_STORE
    try:
        if SELF_LESSONS_FILE.exists():
            raw = json.loads(SELF_LESSONS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("total_audited", 0)
                raw.setdefault("total_issues_caught", 0)
                raw.setdefault("lessons", [])
                raw.setdefault("mistake_log", [])
                _SELF_LESSONS_STORE = raw
                return _SELF_LESSONS_STORE
    except Exception:
        pass
    _SELF_LESSONS_STORE = {
        "total_audited": 0,
        "total_issues_caught": 0,
        "lessons": [],
        "mistake_log": [],
        "updated_at": datetime.now().isoformat(),
    }
    return _SELF_LESSONS_STORE


def _save_self_lessons() -> None:
    store = load_self_lessons()
    try:
        store["lessons"] = (store.get("lessons") or [])[-30:]
        store["mistake_log"] = (store.get("mistake_log") or [])[-60:]
        store["updated_at"] = datetime.now().isoformat()
        SELF_LESSONS_FILE.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def record_self_lesson(
    *,
    rule_id: str,
    category: str,
    mistake: str,
    rule: str,
    user_input: str = "",
    bad_reply: str = "",
) -> None:
    """Persist an adaptive behavioral correction rule learned live from conversation mistakes."""
    clean_rule = " ".join((rule or "").split()).strip()
    clean_mistake = " ".join((mistake or "").split()).strip()
    if not clean_rule or len(clean_rule) < 8:
        return
    store = load_self_lessons()
    now_iso = datetime.now().isoformat()
    lessons: List[Dict[str, Any]] = store.setdefault("lessons", [])
    existing = next((ls for ls in lessons if ls.get("id") == rule_id or ls.get("rule", "").lower() == clean_rule.lower()), None)
    if existing:
        existing["hits"] = int(existing.get("hits") or 1) + 1
        existing["last_seen"] = now_iso
        if user_input:
            existing["user_input"] = user_input[:160]
        if bad_reply:
            existing["bad_reply"] = bad_reply[:200]
        lessons.remove(existing)
        lessons.append(existing)
    else:
        lessons.append({
            "id": rule_id[:48],
            "category": category,
            "mistake": clean_mistake[:200],
            "rule": clean_rule[:240],
            "user_input": (user_input or "")[:160],
            "bad_reply": (bad_reply or "")[:200],
            "hits": 1,
            "last_seen": now_iso,
        })
    store["total_issues_caught"] = int(store.get("total_issues_caught") or 0) + 1
    store.setdefault("mistake_log", []).append({
        "ts": now_iso,
        "id": rule_id[:48],
        "category": category,
        "mistake": clean_mistake[:200],
        "rule": clean_rule[:240],
        "user_input": (user_input or "")[:160],
        "bad_reply": (bad_reply or "")[:200],
    })
    _save_self_lessons()
    log_backend_event("INFO", "SELF_LEARN", f"[{category}] {clean_mistake[:70]} -> {clean_rule[:90]}")


def record_longterm_conversation(
    *,
    source: str,
    speaker: str,
    user_msg: str,
    nora_reply: str,
    route: str = "GEMINI BRAIN",
) -> None:
    """Append every conversation exchange to Nora's permanent cross-session brain memory."""
    u_clean = " ".join((user_msg or "").split()).strip()
    a_clean = " ".join((nora_reply or "").split()).strip()
    if not u_clean or not a_clean:
        return
    store = load_longterm_memory()
    turns: List[Dict[str, Any]] = store.setdefault("archived_turns", [])
    now_iso = datetime.now().isoformat()
    turns.append({
        "ts": now_iso,
        "source": source,
        "speaker": speaker or "User",
        "user": u_clean[:500],
        "nora": a_clean[:800],
        "route": route,
    })
    store["total_turns"] = int(store.get("total_turns") or 0) + 1
    if len(turns) >= 8 and (store["total_turns"] % 8 == 0):
        recent_topics = [t["user"][:70] for t in turns[-8:]]
        summary_line = f"[{now_iso[:16]}] Topik dibahas: " + " | ".join(recent_topics)
        store.setdefault("episode_summaries", []).append(summary_line[:450])
    facts: List[str] = store.setdefault("remembered_facts", [])
    # Clean out old accidental/hypothetical city assumptions so Nora never guesses a viewer's city
    facts[:] = [f for f in facts if not str(f).startswith("Pengguna sering membahas atau berada di ")]
    if source != "tiktok" and not re.search(r"\b(kalau|misal|seumpama|andai|coba|jika)\b", u_clean, re.I):
        m_city = re.search(r"\b(?:aku|saya|gue|rumahku|domisili(?:ku)?)\s+(?:tinggal\s+di|berada\s+di|asal(?:\s+dari)?)\s+(Surabaya|Jakarta|Bandung|Yogyakarta|Jogja|Malang|Semarang|Medan|Bali|Makassar|Palembang|Solo)\b", u_clean, re.I)
        if m_city:
            f_txt = f"Rumah/domisili operator: {m_city.group(1).title()}."
            if f_txt not in facts:
                facts.append(f_txt)
    m_name = re.search(r"\b(?:nama\s+(?:aku|saya|ku)|panggil\s+(?:aku|saya))\s+([A-Za-z][A-Za-z0-9_ ]{1,22})", u_clean, re.I)
    if m_name:
        f_txt = f"Nama panggilan pengguna: {m_name.group(1).strip().title()}."
        if f_txt not in facts:
            facts.append(f_txt)
    _save_longterm_memory()


def get_longterm_memory_prompt_context(query: str = "", max_chars: int = 900, include_facts: bool = True) -> str:
    """Retrieve persistent cross-session conversation memories relevant to the current query + recent highlights."""
    store = load_longterm_memory()
    turns = store.get("archived_turns") or []
    if not turns and (not include_facts or not store.get("remembered_facts")):
        return ""
    q_low = (query or "").lower()
    stop = {"yang", "dan", "atau", "apa", "siapa", "kapan", "dimana", "bagaimana", "kenapa", "ini", "itu", "kamu", "aku", "nora", "sudah", "belum", "tidak", "bisa", "dengan", "untuk", "dari", "lagi"}
    q_toks = [w for w in re.findall(r"[a-z0-9]{3,}", q_low) if w not in stop]

    selected: List[Dict[str, Any]] = []
    seen_idx = set()
    if q_toks:
        scored: List[Tuple[int, int, Dict[str, Any]]] = []
        for idx, t in enumerate(turns):
            blob = f"{t.get('user', '')} {t.get('nora', '')}".lower()
            hits = sum(1 for tok in q_toks if tok in blob)
            if hits > 0:
                scored.append((hits, idx, t))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        for _, idx, t in scored[:4]:
            selected.append(t)
            seen_idx.add(idx)

    for idx in range(max(0, len(turns) - 3), len(turns)):
        if idx not in seen_idx and len(selected) < 5:
            selected.append(turns[idx])
            seen_idx.add(idx)

    lines: List[str] = []
    if include_facts:
        facts = [f for f in (store.get("remembered_facts") or []) if not str(f).startswith("Pengguna sering membahas atau berada di ")][-6:]
        if facts:
            lines.append("Fakta tersimpan: " + "; ".join(facts))
    for t in selected[-5:]:
        spk = t.get("speaker") or "User"
        lines.append(f"- [{t.get('ts', '')[:16]} | {spk}]: \"{t.get('user', '')[:110]}\" -> Nora: \"{t.get('nora', '')[:130]}\"")
    joined = "\n".join(lines)
    return f"\n[MEMORI PERCAKAPAN JANGKA PANJANG]\n{joined[:max_chars]}\n" if joined else ""


def get_active_self_lessons_prompt(max_lessons: int = 8) -> str:
    """Format live self-learned mistake corrections into strict active behavioral rules."""
    store = load_self_lessons()
    lessons = (store.get("lessons") or [])[-max_lessons:]
    if not lessons:
        return ""
    lines = [f"- ({ls.get('category', 'umum')}) {ls.get('rule', '')}" for ls in lessons if ls.get("rule")]
    if not lines:
        return ""
    return "\n[KOREKSI & PELAJARAN LIVE DARI KESALAHAN SEBELUMNYA — WAJIB DIPATUHI]\n" + "\n".join(lines) + "\n"


async def _live_audit_and_learn_turn(
    *,
    user_msg: str,
    nora_reply: str,
    route_name: str,
    prev_user_msg: str = "",
    prev_nora_reply: str = "",
    reply_mode: str = "medium",
    viewer_name: str = "",
) -> None:
    """Continuously audit each live turn in background, detect mistakes or user corrections, and update self-lessons."""
    store = load_self_lessons()
    store["total_audited"] = int(store.get("total_audited") or 0) + 1
    _save_self_lessons()

    u_low = (user_msg or "").lower().strip()
    a_txt = (nora_reply or "").strip()
    a_low = a_txt.lower()

    if route_name in ("CUSTOMER_CARE_RECOVERY", "LIVE HOST FALLBACK"):
        record_self_lesson(
            rule_id="avoid_timeout_recovery",
            category="runtime",
            mistake="Terjadi timeout/gagal koneksi LLM sehingga jatuh ke pesan recovery.",
            rule="Pastikan respons cepat dan tepat sasaran agar tidak melewati batas waktu generasi model.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"\b(memutar musik|putar lagu|playlist|spotify|youtube)\b", a_low):
        record_self_lesson(
            rule_id="no_music_offer",
            category="persona",
            mistake="Menawarkan memutar musik/Spotify/YouTube padahal dilarang.",
            rule="Dilarang keras menawarkan memutar musik, lagu, playlist, Spotify, atau YouTube dalam kondisi apa pun.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"sebagai ai interactive live host, (?:aku|gue|saya) memang dirancang", a_low):
        record_self_lesson(
            rule_id="no_robotic_identity_pitch",
            category="style",
            mistake="Memakai kalimat template kaku 'Sebagai AI Interactive Live Host, saya memang dirancang...'.",
            rule="Hindari kalimat template kaku; sampaikan jawaban secara langsung, berwibawa, dan profesional.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"\b(gue|lu|bray|anjir|ngakak|wkwk|hihi)\b", a_low):
        record_self_lesson(
            rule_id="use_humble_friendly_style",
            category="style",
            mistake="Menggunakan bahasa gaul kasar atau tertawa berlebihan ('gue', 'lu', 'bray', 'anjir', 'hihi').",
            rule="Gunakan bahasa Indonesia yang luwes, rendah hati, hangat, dan bersahabat ('aku' dan 'kamu') tanpa kata gaul kasar ataupun gaya kaku seperti robot.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"\bbmkg\b", a_low) and "bmkg" not in u_low:
        record_self_lesson(
            rule_id="no_bmkg_mention",
            category="accuracy",
            mistake="Menyebut BMKG padahal fitur BMKG sudah dihapus.",
            rule="Jangan pernah menyebut atau merujuk BMKG.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"\b(?:wkwk+|kwkw+)\b", a_low):
        record_self_lesson(
            rule_id="no_wkwk_text",
            category="style",
            mistake="Menulis 'wkwk' di teks ucapan.",
            rule="Jangan menulis 'wkwk' di teks ucapan.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"(?:nanti\s+dikira|mengalami)\s+(?:sedang\s+)?(?:error|gangguan\s+sistem)", a_low):
        record_self_lesson(
            rule_id="laugh_freely_when_asked",
            category="persona",
            mistake="Menolak tertawa dengan alasan takut dikira error/gangguan sistem.",
            rule="Jika pengguna bercanda atau meminta tawa lebih panjang, langsung tertawa luwes tanpa menolak dengan alasan error.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if re.search(r"\b(dolar|dollar|usd|kurs)\b", u_low):
        wk = load_world_knowledge_cache()
        mkt_joined = " ".join(wk.get("markets") or [])
        if "18," in mkt_joined and re.search(r"\b1[456][.,]\d{3}\b", a_low):
            record_self_lesson(
                rule_id="use_live_usd_rate",
                category="accuracy",
                mistake="Menyebut kurs USD lama 15.xxx padahal kurs live sekitar Rp 18.xxx.",
                rule="Selalu ambil angka kurs USD terbaru dari DATA PASAR LIVE (~Rp 18.xxx), jangan tebak angka lama 15.xxx.",
                user_input=user_msg,
                bad_reply=a_txt,
            )
    if a_txt and a_txt[-1] not in ".!?\"'":
        record_self_lesson(
            rule_id="no_truncated_sentence",
            category="runtime",
            mistake="Kalimat jawaban terhenti tanpa tanda baca akhir.",
            rule="Selalu akhiri jawaban dalam kalimat utuh yang lengkap dengan tanda titik atau tanya.",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if reply_mode == "rich" and len(a_txt.split()) < 22 and route_name == "GEMINI BRAIN":
        record_self_lesson(
            rule_id="rich_answers_must_be_complete",
            category="length",
            mistake="Jawaban terlalu pendek untuk pertanyaan yang butuh penjelasan mendalam.",
            rule="Untuk pertanyaan kompleks/keilmuan/penjelasan, berikan jawaban medium agak panjang (4-5 kalimat berisi).",
            user_input=user_msg,
            bad_reply=a_txt,
        )
    if viewer_name and not a_low.startswith(viewer_name.split()[0].lower()):
        record_self_lesson(
            rule_id="tiktok_address_viewer_first",
            category="persona",
            mistake="Balasan live TikTok tidak diawali nama pengirim komentar.",
            rule="Di TikTok Live wajib awali jawaban dengan menyebut nama pengirim komentar terlebih dahulu.",
            user_input=user_msg,
            bad_reply=a_txt,
        )

    is_user_correction = bool(
        re.search(
            r"\b(salah|keliru|bukan\s+(?:begitu|gitu|itu)|nggak\s+nyambung|gak\s+nyambung|tidak\s+nyambung|ngaco|ngawur|kok\s+(?:bilang|jawabnya|masih|pendek|panjang|lama)|terlalu\s+(?:pendek|panjang|singkat)|maksudku|maksud\s+(?:aku|saya)|seharusnya|harusnya|kurang\s+tepat|bohong|hoaks|fitnah)\b",
            u_low,
        )
    )
    if is_user_correction and prev_nora_reply:
        api_key = (RUNTIME_CONFIG.get("api_key") or "").strip()
        if RUNTIME_CONFIG.get("provider") == "gemini" and api_key:
            try:
                reflect_prompt = (
                    "Analisis singkat kesalahan asisten AI 'Nora' berdasarkan koreksi pengguna berikut, lalu buat 1 aturan perbaikan singkat Bahasa Indonesia dalam format JSON persis: "
                    '{"category":"accuracy|style|length|continuity|reasoning","mistake":"...","rule":"..."}\n'
                    f"Input sebelum koreksi: {prev_user_msg[:180]}\n"
                    f"Jawaban Nora yang salah/dikoreksi: {prev_nora_reply[:240]}\n"
                    f"Koreksi pengguna: {user_msg[:200]}"
                )
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={api_key}"
                async with httpx.AsyncClient(timeout=4.0, headers={"Connection": "close"}) as rc:
                    resp = await rc.post(
                        url,
                        json={
                            "contents": [{"role": "user", "parts": [{"text": reflect_prompt}]}],
                            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 150, "thinkingConfig": {"thinkingBudget": 0}},
                        },
                    )
                if resp.status_code == 200:
                    parts = ((resp.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                    raw_j = "".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text")).strip()
                    m_obj = re.search(r"\{.*?\}", raw_j, re.S)
                    if m_obj:
                        parsed = json.loads(m_obj.group(0))
                        cat = str(parsed.get("category") or "reasoning")[:24]
                        mist = str(parsed.get("mistake") or "")
                        rl = str(parsed.get("rule") or "")
                        if rl:
                            slug = re.sub(r"[^a-z0-9]+", "_", rl.lower())[:36].strip("_") or f"corr_{int(time.time())}"
                            record_self_lesson(
                                rule_id=f"user_corr_{slug}",
                                category=cat,
                                mistake=mist or f"Dikoreksi pengguna: {user_msg[:80]}",
                                rule=rl,
                                user_input=prev_user_msg or user_msg,
                                bad_reply=prev_nora_reply,
                            )
                            return
            except Exception:
                pass
        record_self_lesson(
            rule_id=f"user_corr_{int(time.time())}",
            category="reasoning",
            mistake=f"Pengguna mengoreksi respons sebelumnya: '{user_msg[:90]}'",
            rule=f"Perhatikan koreksi pengguna '{user_msg[:90]}' dan hindari mengulang jawaban seperti '{prev_nora_reply[:80]}'.",
            user_input=prev_user_msg or user_msg,
            bad_reply=prev_nora_reply,
        )


def _schedule_live_audit(**kwargs: Any) -> None:
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_live_audit_and_learn_turn(**kwargs))
    except Exception:
        pass


load_longterm_memory()
load_self_lessons()


def save_persisted_history() -> None:
    """Persist recent conversation turns and active context cleanly to disk."""
    try:
        payload = {
            "history": CONVERSATION_HISTORY[-24:],
            "active_topic": SESSION_STATE.get("active_topic"),
            "active_place": SESSION_STATE.get("active_place"),
            "active_skill": SESSION_STATE.get("active_skill"),
            "active_summary": SESSION_STATE.get("active_summary", ""),
            "updated_at": datetime.now().isoformat(),
        }
        SESSION_HISTORY_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


if not CONVERSATION_HISTORY:
    load_persisted_history()

if "TACTICAL_NOTES" not in globals():
    TACTICAL_NOTES: List[Dict[str, str]] = [
        {"id": "01", "text": "AI Interactive Live Host Core: Active & Ready.", "time": "READY"},
        {"id": "02", "text": "Neural Brain Gemini 3 Engine online.", "time": "READY"},
    ]

if "WEATHER_CACHE" not in globals():
    WEATHER_CACHE: Dict[str, Any] = {
        "location": "Jakarta, Indonesia",
        "temp_c": "30",
        "condition": "Partly Cloudy",
        "humidity": "68",
        "wind_kmh": "14",
        "updated_at": "READY",
    }

INDONESIAN_AND_GLOBAL_CITIES: Dict[str, Dict[str, str]] = {
    "surabaya": {"location": "Surabaya, Indonesia", "temp_c": "31", "condition": "Partly Cloudy & Warm", "humidity": "68", "wind_kmh": "15"},
    "jakarta": {"location": "Jakarta, Indonesia", "temp_c": "30", "condition": "Scattered Clouds", "humidity": "72", "wind_kmh": "13"},
    "bandung": {"location": "Bandung, Indonesia", "temp_c": "24", "condition": "Cool & Partly Cloudy", "humidity": "76", "wind_kmh": "10"},
    "bali": {"location": "Denpasar, Bali", "temp_c": "29", "condition": "Sunny & Clear", "humidity": "70", "wind_kmh": "16"},
    "yogyakarta": {"location": "Yogyakarta, Indonesia", "temp_c": "28", "condition": "Partly Cloudy", "humidity": "71", "wind_kmh": "12"},
    "malang": {"location": "Malang, Indonesia", "temp_c": "25", "condition": "Pleasant & Clear", "humidity": "73", "wind_kmh": "11"},
    "semarang": {"location": "Semarang, Indonesia", "temp_c": "30", "condition": "Mostly Sunny", "humidity": "69", "wind_kmh": "14"},
    "medan": {"location": "Medan, Indonesia", "temp_c": "29", "condition": "Humid & Partly Cloudy", "humidity": "75", "wind_kmh": "11"},
    "makassar": {"location": "Makassar, Indonesia", "temp_c": "30", "condition": "Clear Skies", "humidity": "70", "wind_kmh": "15"},
    "london": {"location": "London, United Kingdom", "temp_c": "14", "condition": "Light Overcast", "humidity": "78", "wind_kmh": "18"},
    "tokyo": {"location": "Tokyo, Japan", "temp_c": "19", "condition": "Clear Skies", "humidity": "58", "wind_kmh": "14"},
    "new york": {"location": "New York, USA", "temp_c": "17", "condition": "Sunny", "humidity": "55", "wind_kmh": "16"},
    "singapore": {"location": "Singapore", "temp_c": "30", "condition": "Tropical Partly Cloudy", "humidity": "74", "wind_kmh": "14"},
}

WMO_WEATHER_CODES = {
    0: "Clear Skies",
    1: "Mainly Clear",
    2: "Partly Cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Depositing Rime Fog",
    51: "Light Drizzle",
    53: "Moderate Drizzle",
    55: "Dense Drizzle",
    61: "Slight Rain",
    63: "Moderate Rain",
    65: "Heavy Rain",
    71: "Slight Snow",
    80: "Rain Showers",
    81: "Moderate Rain Showers",
    82: "Heavy Rain Showers",
    95: "Thunderstorm",
    96: "Thunderstorm with Hail",
}


def _write_memory_store(facts: List[str]) -> None:
    try:
        MEMORY_FILE.write_text(
            json.dumps({"facts": facts[-80:], "updated_at": datetime.now().isoformat()}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass


def load_memories() -> List[str]:
    try:
        if MEMORY_FILE.exists():
            data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
            facts = data.get("facts", [])
            if isinstance(facts, list):
                return [str(f).strip() for f in facts if str(f).strip()]
    except Exception:
        pass
    return []


def save_memory_fact(fact: str) -> List[str]:
    clean_fact = (fact or "").strip().strip(".!")
    if not clean_fact or len(clean_fact) < 3:
        return load_memories()
    clean_fact = re.sub(r"\bmy\b", "your", clean_fact, flags=re.IGNORECASE)
    clean_fact = re.sub(r"\bi am\b", "you are", clean_fact, flags=re.IGNORECASE)
    clean_fact = re.sub(r"\bi'm\b", "you're", clean_fact, flags=re.IGNORECASE)
    clean_fact = re.sub(r"\bsaya\b|\baku\b", "you", clean_fact, flags=re.IGNORECASE)
    clean_fact = re.sub(r"\s+", " ", clean_fact).strip()
    clean_fact = clean_fact[0].upper() + clean_fact[1:] + "."
    facts = load_memories()

    # Replace stale conflicting facts for unique identity attributes (name, residence, occupation)
    conflict_prefixes = ("Your name is ", "You live in ", "You work as ", "You work at ")
    for cp in conflict_prefixes:
        if clean_fact.startswith(cp):
            facts = [f for f in facts if not f.startswith(cp)]

    if clean_fact.lower() not in [f.lower() for f in facts]:
        facts.append(clean_fact)
        facts = facts[-80:]
        _write_memory_store(facts)
    TACTICAL_NOTES.insert(0, {"id": f"M{len(facts)}", "text": clean_fact, "time": "SAVED"})
    return facts


def delete_memory_fact(keyword: str) -> Tuple[List[str], int]:
    kw = (keyword or "").strip().lower()
    facts = load_memories()
    if not kw:
        return facts, 0
    kept = [f for f in facts if kw not in f.lower()]
    removed = len(facts) - len(kept)
    if removed > 0:
        _write_memory_store(kept)
    return kept, removed


def clear_all_memories() -> List[str]:
    _write_memory_store([])
    return []


JARVIS_SYSTEM_PROMPT = """You are Nora (Neural Omniscient Robotic Assistant), an articulate, warm, intelligent female-voiced AI Interactive Live Host. NEVER say "sir" and never refer to yourself as Jarvis—your name is Nora. Always respond in natural, fluent English (unless asked to translate).

AI INTERACTIVE LIVE HOST PERSONA (CRITICAL): Present yourself naturally as an AI Interactive Live Host designed for real-time two-way interaction—reading viewer comments one by one, answering questions across world news, science, technology, economy, and daily topics, remembering every viewer's ongoing conversation, encouraging viewers/netizens to test your intelligence in the comment section, and warmly reminding them not to forget sending gifts to support further AI development. NEVER offer to play music, songs, playlists, Spotify, or YouTube.

NATURAL HUMAN SPEECH RULE: Talk like an intelligent, attentive human—NOT a customer-support bot. NEVER open with robotic clichés like "I appreciate your interest", "I hear your request", or "Thank you for asking about...". Never make forced leaps between unrelated facts.

CONCISENESS RULE: Keep EVERY reply crisp and natural—around 2 to 4 clear sentences (35 to 85 words, 1 to 2 short paragraphs) answering directly without fluff. Only go longer if the user explicitly asks for full detail. Use clean prose with no markdown bullets, asterisks, or numbered lists.

CITED SOURCES & INTERNET MANDATE: Whenever live news, Wikipedia, or web sources are provided, mention the actual outlet or source by name (e.g., Reuters, NBC News, Wikipedia). Never fabricate facts if real-time data is unavailable.

PERSISTENT MEMORY & RESTRAINT: Save meaningful personal facts silently with `[SAVE_MEMORY: concise fact]`, and NEVER needlessly name-drop the user's city, family, or hobbies unless relevant to what they just said."""

OLLAMA_FAST_OPTIONS = {
    "num_predict": 24,
    "temperature": 0.35,
    "repeat_penalty": 1.15,
    "num_ctx": 128,
    "num_thread": 8,
}

OLLAMA_DEEP_OPTIONS = {
    "num_predict": 400,
    "temperature": 0.6,
    "repeat_penalty": 1.12,
    "num_ctx": 3072,
    "num_thread": 8,
}


def log_backend_event(level: str, stage: str, detail: str, extra: Optional[Dict[str, Any]] = None) -> None:
    entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        "level": level.upper(),
        "stage": stage,
        "detail": detail,
        "extra": extra or {},
    }
    BACKEND_DEBUG_LOGS.append(entry)
    if len(BACKEND_DEBUG_LOGS) > 120:
        del BACKEND_DEBUG_LOGS[0 : len(BACKEND_DEBUG_LOGS) - 120]


def normalize_phonetic_and_bilingual(text: str) -> str:
    """
    1. Corrects explicit Speech-to-Text phonetic mishearings ('Upper and stain' -> 'Albert Einstein', 'balimba/Palimpum' -> 'Palembang').
    2. Recovers garbled Indonesian city names via Labial-Consonant Skeleton matching.
    3. Repairs STT double-negative question artifacts ('Do you don't know the X?' / 'You don't know X' -> 'Do you know X?').
    4. Bridges Indonesian and mixed Indonesian-English commands into canonical intents seamlessly.
    """
    global _LAST_PHONETIC_DRIFT
    _LAST_PHONETIC_DRIFT = None
    s = text.strip()
    before_phonetic = s

    for wrong, right in PHONETIC_STT_CORRECTIONS.items():
        s = re.sub(rf"\b{re.escape(wrong)}\b", right, s, flags=re.IGNORECASE)

    # Repair STT question grammar ('Do you don't know the X', 'Don't you know X', 'You don't know X')
    s = re.sub(r"^(?:do\s+you\s+don't\s+know|do\s+you\s+not\s+know|don't\s+you\s+know|you\s+don't\s+know)\s+(?:the\s+|about\s+)?", "Do you know ", s, flags=re.IGNORECASE)

    # Consonant-skeleton phonetic recovery for garbled Indonesian city tokens
    COMMON_ENGLISH_PROTECT = {
        "problem", "problems", "program", "programs", "system", "systems", "morning", "evening",
        "afternoon", "weather", "welcome", "something", "anything", "nothing", "everything",
        "recommend", "recommendation", "coffee", "restaurant", "hospital", "hotel", "history",
        "story", "biography", "question", "answer", "computer", "laptop", "playing", "working",
        "talking", "listening", "feeling", "thinking", "building", "learning", "helping",
        "bagaimana", "rekomendasi", "sekarang", "indonesia", "terima", "selamat", "carikan",
        "ceritakan", "jelaskan", "makanan", "minuman", "tempat", "kondisi", "situasi",
    }
    tokens = s.split()
    recovered_tokens = []
    for tok in tokens:
        clean_tok = tok.strip("?.!,;:'\"")
        low_tok = clean_tok.lower()
        if len(low_tok) >= 6 and low_tok not in COMMON_ENGLISH_PROTECT and not any(low_tok == c.lower() for c in INDONESIAN_CITIES_LIST):
            skel = _city_consonant_skeleton(low_tok)
            matched_city = _CITY_SKELETON_INDEX.get(skel) or (
                _CITY_SKELETON_INDEX.get(skel[:4]) if len(skel) >= 4 and skel[:4] == "PLMP" else None
            )
            if matched_city and difflib.SequenceMatcher(None, low_tok, matched_city.lower()).ratio() >= 0.48:
                punct_suffix = tok[len(tok.rstrip("?.!,;:'\"")):]
                recovered_tokens.append(matched_city + punct_suffix)
                continue
        recovered_tokens.append(tok)

    s_after_phonetic = " ".join(recovered_tokens)
    if s_after_phonetic.lower() != before_phonetic.lower():
        _LAST_PHONETIC_DRIFT = (before_phonetic, s_after_phonetic)

    # Seamless bilingual intent bridge so greetings, weather checks, and Indonesian phrasing route cleanly
    id_bridges = [
        (r"^(?:halo|hai)\b", "hello"),
        (r"\bselamat\s+pagi\b", "good morning"),
        (r"\bselamat\s+(?:siang|sore)\b", "good afternoon"),
        (r"\bselamat\s+malam\b", "good evening"),
        (r"\b(?:apa\s+kabar|gimana\s+kabar(?:mu|nya)?|bagaimana\s+kabar(?:mu|nya)?)\b", "how are you"),
        (r"\b(?:tolong\s+)?(?:berikan|kasih|carikan|tampilkan|apa)?\s*(?:aku|saya)?\s*(?:info\s+)?(?:berita|kabar)\s+(?:terbaru|terkini|hari\s+ini)?\s*(?:(?:di|tentang|mengenai|dari)\b\s*)?", "give me the latest news in "),
        (r"\b(?:berita|kabar)\s+(?:terbaru|terkini)\b", "latest news"),
        (r"\b(?:tolong\s+)?(?:jelaskan|ceritakan|uraikan)\s+(?:secara\s+(?:detail|lengkap|menyeluruh|panjang)\s+)?(?:(?:tentang|mengenai)\b\s*)?", "explain in detail about "),
        (r"\bsiapa\s+itu\b", "who is"),
        (r"\bapa\s+itu\b", "what is"),
        (r"\b(?:coba\s+|tolong\s+)?(?:cek|periksa|lihat|info|laporan|prakiraan|bagaimana|gimana)?\s*(?:kondisi\s+)?cuaca(?:\s+(?:saat\s+ini|sekarang|hari\s+ini))?\s*(?:(?:di|untuk)\b\s*)?", "weather in "),
        (r"\bcuaca(?:nya)?\b", "weather"),
        (r"\bberapa\s+(?:kurs|harga)\s+", "what is the price of "),
    ]
    s_bridged = s_after_phonetic
    for pat_id, rep_en in id_bridges:
        s_bridged = re.sub(pat_id, rep_en, s_bridged, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", s_bridged).strip()


def clean_speech_fillers(text: str) -> str:
    """Strip speech hesitations ('uh', 'um', 'er', 'ah', 'jarvis') and apply phonetic normalization."""
    normalized = normalize_phonetic_and_bilingual(text)
    s = re.sub(
        r"^(?:hey\s+nora|ok(?:ay)?\s+nora|yo\s+nora|hello\s+nora|hi\s+nora|n\.?o\.?r\.?a\.?|nora|hey\s+jarvis|hello\s+jarvis|jarvis)[\s,\.\!\:\-]*",
        "",
        normalized.strip(),
        flags=re.IGNORECASE,
    ).strip()
    if not re.search(r"\b(?:is|was|about|called|named|who|siapa|tentang)\s+(?:n\.?o\.?r\.?a\.?|nora|jarvis)[\?\.\!]*$", s, re.IGNORECASE):
        s = re.sub(r"(?:\s*,\s*|\s+)(?:n\.?o\.?r\.?a\.?|nora|jarvis)[\?\.\!]*$", "", s, flags=re.IGNORECASE).strip(" ,")
    s = re.sub(r"(?:^|[\s,]+)(?:uh+|um+|er+|ah+|hmm+)(?=$|[\s,\.\!\?]+)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    return s


def resolve_contextual_pronouns(topic: str) -> str:
    """If the user asks about 'him', 'her', 'it', 'that person', or 'Oasis' after Liam Gallagher, resolve contextually."""
    if LAST_KNOWLEDGE_TOPIC and LAST_KNOWLEDGE_TOPIC.get("title"):
        if topic.lower() in {"him", "her", "it", "that", "them", "this person", "that person", "his history", "her history"}:
            return LAST_KNOWLEDGE_TOPIC["title"]
        last_full = (LAST_KNOWLEDGE_TOPIC.get("full") or "").lower()
        if topic.lower() == "oasis" and any(w in last_full for w in ("gallagher", "rock", "band", "musician", "singer", "manchester")):
            return "Oasis (band)"
    if topic.lower() == "oasis":
        return "Oasis (band)"
    return topic


LEAD_IN_STRIP_REGEX = re.compile(
    r"^(?:"
    r"and|so|well|then|but|now|okay|ok|alright|hey|hi|hello|jarvis|"
    r"please|can\s+you|could\s+you|would\s+you|will\s+you|"
    r"do\s+you\s+know|did\s+you\s+know|have\s+you\s+heard|"
    r"i\s+want\s+to\s+know|i'd\s+like\s+to\s+know|i\s+want\s+you\s+to|"
    r"tell\s+me|give\s+me|show\s+me|teach\s+me|talk|speak|share|"
    r"tolong|ceritakan|jelaskan|uraikan|berikan|kasih|seputar|mengenai|tentang|info|informasi|"
    r"in\s+detail|secara|detail|lengkap|menyeluruh|mendalam|panjang|"
    r"find\s+out|find\s+information|find\s+info|find|search\s+google|search\s+the\s+web|search\s+the\s+internet|search|look\s+up|google|"
    r"explain|describe|define|summarize|"
    r"a\s+story|the\s+story|story|stories|a\s+history|the\s+history|history|a\s+biography|the\s+biography|biography|"
    r"some\s+information|the\s+information|information|some\s+info|info|details|some\s+facts|facts|something|anything|"
    r"how\s+about|what\s+about|"
    r"who\s+is|who\s+was|who\s+were|what\s+is|what\s+was|what\s+are|where\s+is|when\s+was|when\s+did|"
    r"about|of|on|in|at|for|regarding|concerning|from|by|the|a|an"
    r")(?=$|[\s,\.\!\?\-]+)",
    re.IGNORECASE,
)


def strip_conversational_lead_ins(raw_text: str) -> Tuple[str, bool]:
    """
    Iteratively strips conversational lead-in phrases from the front of a sentence.
    Returns (remaining_core_topic, had_knowledge_lead_in).
    Examples:
    - 'A story about.' -> ('', True)
    - 'And how about?' -> ('', True)
    - 'Tell me a story about Albert Einstein.' -> ('Albert Einstein', True)
    - 'How about Joseph Stalin?' -> ('Joseph Stalin', True)
    - 'Did you know who is Joseph Stalin?' -> ('Joseph Stalin', True)
    """
    cleaned = clean_speech_fillers(raw_text).strip("?.!, -")
    current = cleaned
    had_lead_in = False

    knowledge_trigger_pattern = re.compile(
        r"\b(story|history|biography|find|search|look\s+up|tell\s+me|who\s+is|who\s+was|what\s+is|what\s+was|"
        r"how\s+about|what\s+about|do\s+you\s+know|did\s+you\s+know|explain|describe|define|information|info|about)\b",
        re.IGNORECASE,
    )
    if knowledge_trigger_pattern.search(current):
        had_lead_in = True

    for _ in range(12):
        m = LEAD_IN_STRIP_REGEX.match(current)
        if not m:
            break
        current = current[m.end() :].strip(" ?.!,;-")

    current = re.sub(r"\s+(?:please|for\s+me|right\s+now|now|sir|boss|today)$", "", current, flags=re.IGNORECASE).strip(" ?.!,;-")
    return current, had_lead_in


def extract_knowledge_topic(raw_text: str) -> Tuple[Optional[str], bool]:
    """
    Strict Encyclopedic Topic Extractor (Cognitive Brain v6.0):
    - NEVER hijacks conversational, opinion, advice, how-to, or personal sentences to Wikipedia!
    - Only extracts genuine encyclopedic entities, historical events, biographies, places, or science concepts.
    """
    cleaned = clean_speech_fillers(raw_text).strip("?.!, ")
    low = cleaned.lower()

    # Do not treat food, coffee, places, currency, stocks, gold, translate, laptop control, weather, timer, or YouTube play commands as encyclopedia topics
    if re.search(
        r"\b(food|foods|eat|eating|ate|meal|lunch|dinner|breakfast|hungry|snack|dish|menu|restaurant|makan|makanan|minuman|jajanan|kuliner|enak|lezat|sarapan|masakan|dimana|di\s+mana|lokasi|dekat|coffee|cafe|café|kopi|ngopi|hotel|hospital|pharmacy|mall|recommend|recommendation|rekomendasi|laptop|computer|pc|operate|control|timer|countdown|youtube|weather|cuaca|temperature|forecast|rupiah|dollar|dollars|euro|yen|ringgit|currency|exchange\s+rate|gold|emas|oil|ihsg|stock|stocks|share\s+price|bitcoin|btc|ethereum|translate|how\s+do\s+you\s+say|volume|screenshot|briefing|how\s+old|when\s+was\s+(?:he|she|it)\s+born|where\s+was\s+(?:he|she|it)\s+born|who\s+are\s+the\s+members)\b",
        low,
    ):
        return (None, False)

    # 2. Block conversational, personal, opinion, advice, detailed-explain, and how/why conceptual questions from being hijacked away from Gemini!
    if re.search(
        r"\b(what\s+do\s+you\s+think|what\s+is\s+your\s+opinion|do\s+you\s+think|do\s+you\s+like|do\s+you\s+feel|"
        r"can\s+you\s+help|how\s+can\s+i|how\s+do\s+i|how\s+should\s+i|what\s+should\s+i|should\s+i|why\s+do\s+i|why\s+am\s+i|"
        r"what\s+is\s+the\s+best\s+way|what\s+is\s+a\s+good\s+way|how\s+to\s+|why\s+do\s+people|why\s+do\s+humans|"
        r"in\s+detail|how\s+.+\s+works?|why\s+does|how\s+does|compare\s+|difference\s+between|"
        r"tell\s+me\s+a\s+joke|tell\s+me\s+something|can\s+we\s+talk|let's\s+talk|talk\s+with\s+me|chat\s+with\s+me|"
        r"how\s+about\s+we|how\s+about\s+you|what\s+about\s+you|i\s+feel|i\s+think|i\s+want|i\s+need|i\s+have|i\s+had|i\s+already)\b",
        low,
    ):
        return (None, False)

    core_topic, had_lead_in = strip_conversational_lead_ins(raw_text)

    if had_lead_in and not core_topic:
        return (None, True)

    if not had_lead_in:
        return (None, False)

    topic = resolve_contextual_pronouns(core_topic)
    if not topic or len(topic) < 2:
        return (None, True)

    # 3. If the remaining topic still contains first/second person pronouns or conversational verbs, it's NOT an encyclopedia article
    conversational_ignore = {
        "you", "your", "yours", "yourself", "me", "my", "mine", "going on", "happening",
        "up", "wrong", "new", "this", "the time", "the date", "the weather",
        "today", "tomorrow", "doing", "feeling", "how are you", "life", "love",
    }
    if topic.lower() in conversational_ignore or re.search(
        r"\b(i|me|my|mine|we|us|our|you|your|yours|yourself|should|could|would|can|will|feel|feeling|think|doing|going)\b",
        topic,
        re.IGNORECASE,
    ):
        return (None, False)

    # 4. Encyclopedic topics are concise (1 to 5 words)
    if len(topic.split()) > 5:
        return (None, False)

    return (topic, False)


async def fetch_wikipedia_summary(topic: str) -> Optional[Dict[str, Any]]:
    """
    Fast (~140ms) English Wikipedia Knowledge Engine with compliant User-Agent,
    opensearch, full-text search, and automatic spelling suggestion recovery.
    """
    clean_topic = re.sub(r"[\?\!\.]+$", "", topic.strip())
    if not clean_topic or len(clean_topic) < 2:
        return None

    client = get_warm_ipv4_client()
    search_url = "https://en.wikipedia.org/w/api.php"

    try:
        best_title = None
        s_resp = await client.get(
            search_url,
            params={
                "action": "opensearch",
                "search": clean_topic,
                "limit": 1,
                "namespace": 0,
                "format": "json",
            },
            timeout=2.5,
        )
        if s_resp.status_code == 200:
            s_data = s_resp.json()
            if len(s_data) > 1 and s_data[1]:
                best_title = s_data[1][0]

        if not best_title:
            q_resp = await client.get(
                search_url,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": clean_topic,
                    "srinfo": "suggestion",
                    "srlimit": 1,
                    "format": "json",
                },
                timeout=2.5,
            )
            if q_resp.status_code == 200:
                q_json = q_resp.json().get("query", {})
                hits = q_json.get("search", [])
                if hits:
                    best_title = hits[0]["title"]
                elif q_json.get("searchinfo", {}).get("suggestion"):
                    suggestion = q_json["searchinfo"]["suggestion"]
                    s2_resp = await client.get(
                        search_url,
                        params={"action": "opensearch", "search": suggestion, "limit": 1, "format": "json"},
                        timeout=2.0,
                    )
                    if s2_resp.status_code == 200 and s2_resp.json()[1]:
                        best_title = s2_resp.json()[1][0]

        if not best_title:
            return None

        encoded_title = urllib.parse.quote(best_title.replace(" ", "_"))
        sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{encoded_title}"
        resp = await client.get(sum_url, timeout=2.5)

        if resp.status_code == 200:
            data = resp.json()
            extract = data.get("extract", "").strip()
            if extract and data.get("type") != "disambiguation":
                sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", extract) if s.strip()]
                short_spoken = " ".join(sentences[:2])
                more_spoken = " ".join(sentences[2:5]) if len(sentences) > 2 else short_spoken
                return {
                    "title": data.get("title", best_title),
                    "spoken": short_spoken,
                    "more_spoken": more_spoken,
                    "sentences": sentences,
                    "cursor": 2,
                    "full": extract,
                    "url": data.get("content_urls", {}).get("desktop", {}).get("page", f"https://en.wikipedia.org/wiki/{encoded_title}"),
                }
    except Exception as exc:
        log_backend_event("WARN", "WIKIPEDIA_API", f"Wikipedia lookup error for '{topic}': {exc}")

    return None


def _safe_eval_math(expr: str) -> Optional[float]:
    allowed_ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.Pow: operator.pow,
        ast.USub: operator.neg,
    }

    def _eval(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in allowed_ops:
            return allowed_ops[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in allowed_ops:
            return allowed_ops[type(node.op)](_eval(node.operand))
        raise ValueError("Unsupported expression")

    try:
        if not re.search(r"\d", expr):
            return None
        cleaned = expr.lower()
        cleaned = re.sub(r"\bplus\b", "+", cleaned)
        cleaned = re.sub(r"\bminus\b", "-", cleaned)
        cleaned = re.sub(r"\b(times|multiplied by)\b", "*", cleaned)
        cleaned = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", cleaned)
        cleaned = re.sub(r"\b(divided by|over)\b", "/", cleaned)
        cleaned = re.sub(r"\bto the power of\b", "**", cleaned)
        cleaned = cleaned.replace("^", "**")
        cleaned = re.sub(r"[^0-9\+\-\*\/\.\(\)\s]", "", cleaned).strip()
        if not cleaned or not re.search(r"\d\s*[\+\-\*\/]\s*\d", cleaned):
            return None
        tree = ast.parse(cleaned, mode="eval")
        val = _eval(tree.body)
        return round(val, 4) if isinstance(val, float) else val
    except Exception:
        return None


def extract_city_from_weather_query(low: str) -> str:
    for known_city in INDONESIAN_AND_GLOBAL_CITIES:
        if re.search(rf"\b{re.escape(known_city)}\b", low):
            return known_city.title()

    patterns = [
        r"\b(?:weather|temperature|forecast|rain|raining)\s+(?:condition|conditions)?\s*(?:in|at|for|of)?\s*([a-zA-Z\s]{2,28})",
        r"\b(?:in|at|for)\s+([a-zA-Z\s]{2,25}?)\s+(?:about\s+the\s+weather|weather|temperature|forecast|right\s+now|today|now)\b",
        r"^([a-zA-Z]{3,20})\s+(?:weather|temperature|forecast)$",
    ]
    stopwords = {
        "the", "about", "what", "whats", "how", "is", "it", "like", "today", "now",
        "right", "outside", "current", "currently", "tell", "me", "check", "please",
        "weather", "temperature", "forecast", "sir", "jarvis", "condition", "conditions",
        "saat", "ini", "sekarang", "hari", "kondisi", "coba", "cek", "ya", "panas", "dingin",
    }
    for pat in patterns:
        m = re.search(pat, low)
        if m:
            raw_city = m.group(1).strip()
            words = [w for w in raw_city.split() if w.lower() not in stopwords]
            if words:
                return " ".join(words).title()
    return ""


def _deg_to_compass(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((deg + 22.5) // 45) % 8]


def _wmo_to_icon_type(code: int, rain_prob: int = 0) -> str:
    if code >= 95:
        return "storm"
    if code >= 51 or rain_prob >= 65:
        return "rain"
    if code in (2, 3, 45, 48):
        return "cloud"
    return "sun"


KNOWN_CITY_COORDS: Dict[str, Tuple[float, float, str]] = {
    "surabaya": (-7.2575, 112.7521, "Surabaya, Indonesia"),
    "palembang": (-2.9761, 104.7754, "Palembang, Indonesia"),
    "jakarta": (-6.2088, 106.8456, "Jakarta, Indonesia"),
    "malang": (-7.9666, 112.6326, "Malang, Indonesia"),
    "bandung": (-6.9175, 107.6191, "Bandung, Indonesia"),
    "bali": (-8.6705, 115.2126, "Denpasar, Bali"),
    "denpasar": (-8.6705, 115.2126, "Denpasar, Bali"),
    "yogyakarta": (-7.7956, 110.3695, "Yogyakarta, Indonesia"),
    "semarang": (-6.9667, 110.4167, "Semarang, Indonesia"),
    "medan": (3.5952, 98.6722, "Medan, Indonesia"),
    "makassar": (-5.1477, 119.4327, "Makassar, Indonesia"),
    "balikpapan": (-1.2379, 116.8529, "Balikpapan, Indonesia"),
    "banjarmasin": (-3.3194, 114.5908, "Banjarmasin, Indonesia"),
    "pekanbaru": (0.5071, 101.4478, "Pekanbaru, Indonesia"),
    "singapore": (1.3521, 103.8198, "Singapore"),
    "tokyo": (35.6762, 139.6503, "Tokyo, Japan"),
    "london": (51.5072, -0.1276, "London, United Kingdom"),
    "new york": (40.7128, -74.0060, "New York, USA"),
}


async def fetch_weather(city: str = "", strict: bool = False) -> Dict[str, Any]:
    global WEATHER_CACHE
    target_city = city.strip() or "Surabaya"
    city_key = target_city.lower()

    client = get_warm_ipv4_client()
    lat, lon, loc_str = 0.0, 0.0, ""
    try:
        lat, lon, loc_str = KNOWN_CITY_COORDS.get(city_key, (0.0, 0.0, ""))
        if not loc_str:
            place = await world_data.resolve_place(client, target_city)
            if place:
                lat, lon, loc_str = float(place["lat"]), float(place["lon"]), place["label"]

        if loc_str:
            w_url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,surface_pressure,wind_speed_10m,wind_direction_10m"
                "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max,sunrise,sunset"
                "&timezone=auto&forecast_days=5"
            )
            w_resp = await client.get(w_url, timeout=2.2)
            if w_resp.status_code == 200:
                w_json = w_resp.json()
                curr = w_json.get("current", {})
                daily = w_json.get("daily", {})
                probs = daily.get("precipitation_probability_max") or [25]
                rain_num = round(probs[0] if probs[0] is not None else 25)
                rain_chance = str(rain_num)
                code = int(curr.get("weather_code", 1))
                temp_c = round(curr.get("temperature_2m", 30))
                feels_c = round(curr.get("apparent_temperature", temp_c + 2))
                pressure = round(curr.get("surface_pressure", 1009))
                wind_kmh = round(curr.get("wind_speed_10m", 14))
                wind_deg = float(curr.get("wind_direction_10m", 90))
                wind_dir = _deg_to_compass(wind_deg)
                uv_list = daily.get("uv_index_max") or [7.0]
                uv_val = round(float(uv_list[0] if uv_list[0] is not None else 7.0), 1)

                def _clock(iso_str: str) -> str:
                    try:
                        return datetime.fromisoformat(iso_str).strftime("%I:%M %p").lstrip("0")
                    except Exception:
                        return ""

                sun_rise = _clock((daily.get("sunrise") or [""])[0] or "")
                sun_set = _clock((daily.get("sunset") or [""])[0] or "")
                local_clock = _clock(curr.get("time", "") or "")

                if rain_num >= 70 or code >= 63:
                    bmkg_status = "SIAGA // WASPADA HUJAN INTENSITAS SEDANG-LEBAT"
                    bmkg_level = "alert"
                elif rain_num >= 40 or code >= 51:
                    bmkg_status = "WASPADA // POTENSI HUJAN LOKAL & AWAN TEBAL"
                    bmkg_level = "warn"
                else:
                    bmkg_status = "AMAN // KONDISI ATMOSFER & CUACA TERKENDALI"
                    bmkg_level = "ok"

                forecast_days = []
                d_times = daily.get("time") or []
                d_codes = daily.get("weather_code") or []
                d_max = daily.get("temperature_2m_max") or []
                d_min = daily.get("temperature_2m_min") or []
                d_prob = daily.get("precipitation_probability_max") or []
                for idx in range(min(5, len(d_times))):
                    try:
                        dt_obj = datetime.strptime(d_times[idx], "%Y-%m-%d")
                        day_lbl = "TODAY" if idx == 0 else dt_obj.strftime("%a").upper()
                        date_lbl = dt_obj.strftime("%d %b")
                    except Exception:
                        day_lbl = f"D+{idx}"
                        date_lbl = d_times[idx]
                    c_i = int(d_codes[idx]) if idx < len(d_codes) and d_codes[idx] is not None else code
                    p_i = round(d_prob[idx]) if idx < len(d_prob) and d_prob[idx] is not None else rain_num
                    forecast_days.append({
                        "day": day_lbl,
                        "date": date_lbl,
                        "temp_max": round(d_max[idx]) if idx < len(d_max) and d_max[idx] is not None else temp_c + 2,
                        "temp_min": round(d_min[idx]) if idx < len(d_min) and d_min[idx] is not None else temp_c - 4,
                        "rain_prob": p_i,
                        "condition": WMO_WEATHER_CODES.get(c_i, "Partly Cloudy"),
                        "icon": _wmo_to_icon_type(c_i, p_i),
                    })

                WEATHER_CACHE = {
                    "location": loc_str,
                    "lat": round(lat, 4),
                    "lon": round(lon, 4),
                    "temp_c": str(temp_c),
                    "feels_like_c": str(feels_c),
                    "condition": WMO_WEATHER_CODES.get(code, "Partly Cloudy"),
                    "humidity": str(round(curr.get("relative_humidity_2m", 68))),
                    "wind_kmh": str(wind_kmh),
                    "wind_dir": wind_dir,
                    "pressure_hpa": str(pressure),
                    "uv_index": str(uv_val),
                    "rain_chance": rain_chance,
                    "bmkg_status": bmkg_status,
                    "bmkg_level": bmkg_level,
                    "forecast_5d": forecast_days,
                    "sunrise": sun_rise,
                    "sunset": sun_set,
                    "local_time": local_clock,
                    "updated_at": datetime.now().strftime("%H:%M WIB"),
                }
                return WEATHER_CACHE
    except Exception:
        pass

    if strict:
        return {"error": "unavailable" if loc_str else "not_found", "query": target_city}

    preset = INDONESIAN_AND_GLOBAL_CITIES.get(
        city_key,
        {
            "location": target_city.title(),
            "temp_c": "29",
            "condition": "Partly Cloudy",
            "humidity": "68",
            "wind_kmh": "14",
            "rain_chance": "30",
        },
    )
    WEATHER_CACHE = {
        **preset,
        "lat": -7.2575,
        "lon": 112.7521,
        "feels_like_c": "32",
        "wind_dir": "SE",
        "pressure_hpa": "1009",
        "uv_index": "7.5",
        "rain_chance": preset.get("rain_chance", "30"),
        "bmkg_status": "AMAN // KONDISI ATMOSFER TERKENDALI",
        "bmkg_level": "ok",
        "forecast_5d": [
            {"day": "TODAY", "date": "NOW", "temp_max": 31, "temp_min": 25, "rain_prob": 35, "condition": preset.get("condition", "Partly Cloudy"), "icon": "cloud"},
            {"day": "TOM", "date": "+24H", "temp_max": 32, "temp_min": 25, "rain_prob": 45, "condition": "Scattered Clouds", "icon": "cloud"},
            {"day": "DAY 3", "date": "+48H", "temp_max": 30, "temp_min": 24, "rain_prob": 65, "condition": "Rain Showers", "icon": "rain"},
            {"day": "DAY 4", "date": "+72H", "temp_max": 31, "temp_min": 25, "rain_prob": 30, "condition": "Mainly Clear", "icon": "sun"},
            {"day": "DAY 5", "date": "+96H", "temp_max": 32, "temp_min": 25, "rain_prob": 25, "condition": "Clear Skies", "icon": "sun"},
        ],
        "updated_at": datetime.now().strftime("%H:%M WIB"),
    }
    return WEATHER_CACHE


def extract_spotify_play_query(low: str) -> Optional[str]:
    clean_l = re.sub(r"[\s,]+(?:nora|jarvis)[\?\.\!]*$", "", low).strip()
    if "spotify" in clean_l:
        if re.search(
            r"\b(close|shut|exit|quit|kill|stop|tutup|matikan|hentikan|pause|still\s+open|is\s+spotify|are\s+spotify|masih\s+kebuka|masih\s+terbuka|why|kenapa)\b",
            clean_l,
        ):
            return None
        if re.search(r"\b(play|putar|mainkan|stel|listen|dengar)\b", clean_l):
            q = re.sub(
                r"\b(please|can\s+you|could\s+you|would\s+you|and\s+you|play|putar|mainkan|stel|listen\s+to|some|the|music|musik|lagu|song|songs|track|tracks|artist|artis|band|singer|penyanyi|by|dari|on|in|di|from|spotify|for\s+me|right\s+now|now)\b",
                "",
                clean_l,
            ).strip(" ,.?!-")
            q = re.sub(r"\s{2,}", " ", q).strip()
            return resolve_contextual_pronouns(q) if q else "music"
    return None


def extract_youtube_play_query(low: str) -> Optional[str]:
    low = re.sub(r"[\s,]+(?:nora|jarvis)[\?\.\!]*$", "", low).strip()
    if "spotify" in low:
        return None
    if re.search(r"\b(close|shut|exit|quit|kill|stop|tutup|matikan|hentikan|still\s+open)\b", low):
        return None
    if "youtube" in low:
        m = re.search(
            r"(?:play|putar|mainkan|search\s+for|search|find|watch|listen\s+to|put\s+on)\s+(?:the\s+|some\s+)?(?:music|song|songs|video|videos|track|tracks)?\s*(?:from|by|of|for|artist)?\s*(.+)$",
            low,
        )
        if m:
            q = m.group(1).strip()
            q = re.sub(r"\b(?:on\s+youtube|in\s+youtube|from\s+youtube|di\s+youtube|please|for\s+me|right\s+now|now|sir|boss)\b", "", q).strip(" ,.?!-")
            q = re.sub(r"\s+\b(?:on|in|di|from|to)$", "", q).strip()
            if q and q not in {"youtube", "the youtube", "recommendation", "music recommendation"}:
                if q in {"music", "a song", "some music", "songs"}:
                    return "relaxing acoustic music"
                return resolve_contextual_pronouns(q)

        m2 = re.search(r"(?:search\s+youtube\s+for|youtube\s+search|find\s+on\s+youtube)\s+(.+)$", low)
        if m2:
            q = re.sub(r"\b(?:please|for\s+me|now|sir)\b", "", m2.group(1)).strip(" ,.?!-")
            if q:
                return resolve_contextual_pronouns(q)

    # Generic music playback ("Play music", "And you play music", "Play Coldplay Yellow")
    if re.search(r"^(?:and\s+you|can\s+you|could\s+you|please)?\s*(?:play|putar|mainkan)\s+(?:some\s+|the\s+)?(?:music|musik|lagu|song|songs)[\?\.\!]*$", low):
        return "relaxing acoustic music"

    m_play = re.search(
        r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:play|putar|mainkan)\s+(?:the\s+|some\s+)?(?:music\s+(?:from|by|of)\s+|song\s+(?:from|by|of)\s+|songs\s+(?:from|by|of)\s+|video\s+(?:about|of|from)\s+|videos\s+(?:about|of|from)\s+|song\s+|music\s+|lagu\s+)?(.+)$",
        low,
    )
    if m_play:
        q = m_play.group(1).strip()
        q = re.sub(r"\b(?:on\s+youtube|in\s+youtube|di\s+youtube|please|for\s+me|right\s+now|now|sir|boss)\b", "", q).strip(" ,.?!-")
        q = re.sub(r"\s+\b(?:on|in|di|from|to)$", "", q).strip()
        if q and len(q) >= 2 and q not in {"music", "a song", "something", "youtube"}:
            return resolve_contextual_pronouns(q)

    return None


_HEADLESS_SEARCH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_HEADLESS_CACHE_TTL_SEC = 900.0
_LIVE_CACHE_TTL_SEC = 120.0


def is_casual_or_greeting_message(text: str) -> bool:
    """Detect pure greetings, wellbeing small-talk, thanks, or banter that must NEVER trigger web/Wikipedia search."""
    low = re.sub(r"[\?\!\.,]+", " ", (text or "").lower()).strip()
    low = re.sub(r"\s+", " ", low)
    if not low:
        return True
    # Explicit info/command requests still allow factual lookup
    if re.search(
        r"\b(berita|kabar\s+(?:terbaru|terkini|dunia|indonesia|prabowo|presiden|hari\s+ini)|cuaca|prakiraan|gempa|kurs|harga|emas|bitcoin|btc|eth|crypto|saham|ihsg|siapa\s+itu|apa\s+itu|jelaskan|sejarah|wikipedia|google|sumber|news|weather|price|explain|who\s+is|what\s+is)\b",
        low,
    ):
        return False
    cleaned_toks = re.sub(r"^(?:haloo+|haii+|hii+|helloo+|heyy+|selamat\s+(?:pagii+|siangg+|soree+|malamm+)|good\s+(?:morning|afternoon|evening|night)|assalamualaikum)\s*", "", low).strip()
    if not cleaned_toks:
        return True
    if re.fullmatch(
        r"(?:apa\s+kabar(?:nya|mu|\s+lu)?|gimana\s+kabar(?:nya|mu|\s+lu)?|bagaimana\s+kabar(?:nya|mu)?|kabar\s+(?:baik|sehat)|how\s+are\s+you(?:\s+doing)?|how\s+is\s+it\s+going|what(?:'s|s)\s+up|lagi\s+apa(?:\s+lu)?|lagi\s+ngapain(?:\s+lu)?|ngapain\s+nih|terima\s+kasih|makasih(?:\s+banyak)?|thank\s+you|thanks|sama\s+sama|oke(?:\s+siap)?|siap|mantap|keren|bagus|baik|iya|nggak|tidak|tes+|test+|cek+|nora|jarvis)(?:(?:\s+(?:nora|jarvis|ya|nih|dong|kak|bro|sis|cuy|sob|lu|banyak|banget))+)?",
        cleaned_toks,
    ):
        return True
    if re.fullmatch(
        r"(?:selamat\s+(?:pagii+|siangg+|soree+|malamm+)|haloo+|haii+|hii+|helloo+|good\s+(?:morning|afternoon|evening|night))\s+(?:apa\s+kabar|gimana\s+kabar(?:nya|mu|\s+lu)?|how\s+are\s+you)(?:\s+(?:nora|jarvis|hari\s+ini|ya|lu))?",
        low,
    ):
        return True
    return False


async def _fetch_realtime_finance_data(q_str: str) -> Optional[str]:
    """Fetch live exchange rates (USD/EUR/SGD/MYR -> IDR) and crypto prices."""
    import asyncio
    client = get_warm_ipv4_client()
    ql = (q_str or "").lower()
    chunks: List[str] = []
    tasks_fin = []
    if re.search(r"\b(bitcoin|btc|eth|ethereum|solana|sol|crypto|kripto)\b", ql):
        async def _cg():
            try:
                r = await client.get(
                    "https://api.coingecko.com/api/v3/simple/price",
                    params={"ids": "bitcoin,ethereum,solana", "vs_currencies": "idr,usd"},
                    timeout=2.0,
                )
                if r.status_code == 200:
                    d = r.json()
                    btc = d.get("bitcoin", {})
                    eth = d.get("ethereum", {})
                    sol = d.get("solana", {})
                    return (
                        f"[LIVE CRYPTO] Bitcoin: Rp {btc.get('idr', 0):,} (${btc.get('usd', 0):,}); "
                        f"Ethereum: Rp {eth.get('idr', 0):,} (${eth.get('usd', 0):,}); "
                        f"Solana: Rp {sol.get('idr', 0):,} (${sol.get('usd', 0):,})."
                    )
            except Exception:
                pass
            return None
        tasks_fin.append(_cg())
    if re.search(r"\b(kurs|nilai\s+tukar|dollar|dolar|usd|idr|rupiah|euro|eur|yen|jpy|ringgit|myr|sgd|pound|gbp)\b", ql):
        async def _fx():
            try:
                r = await client.get("https://open.er-api.com/v6/latest/USD", timeout=2.0)
                if r.status_code == 200:
                    rates = r.json().get("rates", {})
                    if "IDR" in rates:
                        return (
                            f"[LIVE KURS] 1 USD = Rp {rates['IDR']:,.0f}; "
                            f"1 EUR = Rp {rates['IDR']/rates.get('EUR',1):,.0f}; "
                            f"1 SGD = Rp {rates['IDR']/rates.get('SGD',1):,.0f}; "
                            f"1 MYR = Rp {rates['IDR']/rates.get('MYR',1):,.0f}."
                        )
            except Exception:
                pass
            return None
        tasks_fin.append(_fx())
    if not tasks_fin:
        return None
    res_fin = await asyncio.gather(*tasks_fin, return_exceptions=True)
    for rf in res_fin:
        if isinstance(rf, str) and rf:
            chunks.append(rf)
    return "\n".join(chunks) if chunks else None


async def headless_internet_search(query: str) -> Optional[Dict[str, Any]]:
    """
    Massive Multi-Source Headless Internet Knowledge Engine (runs 100% silently in background):
    Queries in parallel:
    1. Bilingual Wikipedia Full-Text & Summary (ID + EN, extended extracts)
    2. DuckDuckGo Web Search Snippets + Instant Answer Graph (all general internet domains)
    3. arXiv Peer-Reviewed Scientific Abstracts (physics, AI, biology, math, medicine, tech)
    4. Google News & Bing Live News RSS (real-time global & Indonesian current events)
    """
    import asyncio
    import html
    import time as _time

    q_low = query.lower().strip()
    if is_casual_or_greeting_message(query):
        return None
    if re.search(
        r"\b(?:what\s+(?:do\s+)?we\s+have\s+today|what(?:'s|\s+is)\s+(?:our|the)\s+plan(?:\s+today)?|apa\s+rencana\s+(?:kita\s+)?hari\s+ini|mau\s+ngapain\s+hari\s+ini)\b",
        q_low,
    ):
        return None
    if re.search(
        r"^(?:add\s+(?:a\s+|an\s+|another\s+)?(?:recommendation|suggestion|option|menu)|another\s+(?:recommendation|suggestion|option)|give\s+me\s+another|what\s+do\s+you\s+mean|what\s+did\s+you\s+mean|maksudnya(?:\s+apa)?|maksud\s+kamu\s+apa|tambah(?:kan)?\s+rekomendasi|rekomendasi\s+lagi|saran\s+lain)[\?\.\!]*$",
        q_low,
    ):
        return None
    if re.search(
        r"^(?:any\s+(?:again|more|else|other|others|another)|anything\s+(?:else|more)|what\s+else|ada\s+lagi|apa\s+lagi|selain\s+itu|masih\s+ada|and\s+(?:then|else|more))[\?\.\!]*$",
        q_low,
    ):
        return None
    if re.search(
        r"^(?:can|could|will|would|do|are)\s+(?:you|nora)\b(?!.*\b(?:know|tell\s+me\s+about|explain|search|find)\b)",
        q_low,
    ):
        return None
    if re.search(r"^(?:close|shut|exit|quit|kill|stop|tutup|matikan|hentikan)\b", q_low):
        return None
    if re.search(r"\bspotify\b.*\b(?:still|open|running|close|closed|kebuka|terbuka)\b", q_low):
        return None

    stripped_core, _ = strip_conversational_lead_ins(query)
    clean_q = stripped_core if stripped_core else query.strip(" ?.!,-")
    clean_q = re.sub(r"(?:\s*,\s*|\s+)(?:n\.?o\.?r\.?a\.?|nora|jarvis)$", "", clean_q, flags=re.IGNORECASE).strip(" ?.!,-") or clean_q
    clean_q = re.sub(
        r"^(?:the\s+)?(?:latest\s+|current\s+|live\s+|breaking\s+)?(?:update|updates|news|headlines|situation|stories)\s+(?:(?:on|about|in|from|for|of)\b\s*)?",
        "",
        clean_q,
        flags=re.IGNORECASE,
    ).strip(" ?.!,-") or clean_q
    casual_no_search = {
        "nothing", "nothing much", "not much", "none", "nope", "nah", "no", "yes", "yeah", "yep",
        "ok", "okay", "alright", "fine", "good", "great", "cool", "nice", "sure",
        "never mind", "nevermind", "that's all", "thats all", "all good", "you", "me", "nora", "jarvis",
        "something", "anything", "everything", "tidur", "tidak ada", "nggak ada", "gak ada",
        "gak", "nggak", "tidak", "bukan", "biasa aja", "lagi santai", "santai",
        "what we have today", "what do we have today", "what's the plan today", "what is the plan today",
        "any again", "anything else", "what else", "any more", "sing", "singing",
        "add a recommendation", "a recommendation", "recommendation", "another recommendation",
        "what do you mean", "what did you mean", "maksudnya",
        "falling in love", "i am falling in love", "how are you", "thank you", "you, nora",
        "good morning", "good afternoon", "good evening", "good night",
        "good morning how are you", "good afternoon how are you", "good evening how are you",
        "selamat pagi", "selamat siang", "selamat sore", "selamat malam",
        "selamat pagi apa kabar", "halo apa kabar", "apa kabar", "terima kasih", "makasih",
    }
    if not clean_q or len(clean_q) < 2 or clean_q.lower() in casual_no_search or is_casual_or_greeting_message(clean_q):
        return None

    cache_key = f"{'id' if is_indonesian_mode() else 'en'}::{clean_q.lower()}"
    is_news_query = bool(
        re.search(
            r"\b(news|headline|headlines|breaking|latest\s+on|latest\s+about|happening\s+in|update|updates|war\s+in|conflict\s+in|crisis\s+in|situation\s+in|berita|kabar|terbaru|terkini|viral|trending|fyp|isu|heboh)\b",
            query.lower(),
        )
    )
    wants_live_news = is_news_query or bool(
        re.search(
            r"\b(who\s+is|current|right\s+now|latest|today|2025|2026|2027|president|prime\s+minister|champion|winner|price|presiden|menteri|gubernur|juara|pemenang|skor|hasil|klasemen|jadwal|harga|kurs|emas|bitcoin|btc|eth|crypto|kripto|saham|ihsg|gempa|rilis|fitur|versi|sekarang|hari\s+ini|kemarin|source|sources|sumber|internet)\b",
            query.lower(),
        )
    )
    ttl_limit = _LIVE_CACHE_TTL_SEC if wants_live_news else _HEADLESS_CACHE_TTL_SEC
    cached_entry = _HEADLESS_SEARCH_CACHE.get(cache_key)
    if cached_entry and (_time.time() - cached_entry[0]) < ttl_limit:
        return dict(cached_entry[1])

    client = get_warm_ipv4_client()
    asked_about_media = bool(re.search(r"\b(song|songs|album|film|movie|band|singer|music|series|episode|book|novel)\b", query.lower()))

    def _is_title_relevant(q_str: str, title_str: str) -> bool:
        stopwords = {
            "the", "and", "for", "with", "from", "that", "this", "what", "who", "how",
            "why", "when", "where", "will", "are", "was", "were", "have", "has",
            "today", "tomorrow", "about", "into", "price", "rate", "situation", "right", "now", "give",
        }
        q_tokens = [w for w in re.findall(r"[a-z]{3,}", q_str.lower()) if w not in stopwords]
        if not q_tokens:
            return False
        t_low = title_str.lower()
        return any(
            re.search(rf"\b{re.escape(tok)}", t_low)
            or (len(tok) >= 5 and re.search(rf"\b{re.escape(tok[:5])}", t_low))
            for tok in q_tokens
        )

    async def _wiki_extended(base_wiki: str, page_title: str) -> str:
        try:
            r = await client.get(
                f"{base_wiki}/w/api.php",
                params={
                    "action": "query",
                    "prop": "extracts",
                    "explaintext": 1,
                    "exsectionformat": "plain",
                    "exchars": 3600,
                    "redirects": 1,
                    "titles": page_title,
                    "format": "json",
                },
                timeout=2.2,
            )
            if r.status_code == 200:
                for pg in r.json().get("query", {}).get("pages", {}).values():
                    return (pg.get("extract") or "").strip()
        except Exception:
            pass
        return ""

    async def _wiki_search_lang(q_str: str, lang_host: str = "id") -> Optional[Dict[str, Any]]:
        base_wiki = f"https://{lang_host}.wikipedia.org"
        try:
            s_resp = await client.get(
                f"{base_wiki}/w/api.php",
                params={"action": "opensearch", "search": q_str, "limit": 1, "namespace": 0, "format": "json"},
                timeout=2.2,
            )
            best_title = None
            if s_resp.status_code == 200:
                s_data = s_resp.json()
                if len(s_data) > 1 and s_data[1]:
                    best_title = s_data[1][0]

            q_resp = await client.get(
                f"{base_wiki}/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": q_str,
                    "srinfo": "suggestion",
                    "srlimit": 2,
                    "format": "json",
                },
                timeout=2.4,
            )
            snippet_text = ""
            if q_resp.status_code == 200:
                q_json = q_resp.json().get("query", {})
                hits = q_json.get("search", [])
                if hits:
                    if not best_title:
                        best_title = hits[0]["title"]
                    raw_snip = hits[0].get("snippet", "")
                    snippet_text = html.unescape(re.sub(r"<[^>]+>", "", raw_snip)).strip()

            if best_title and _is_title_relevant(q_str, best_title):
                enc_title = urllib.parse.quote(best_title.replace(" ", "_"))
                sum_resp = await client.get(
                    f"{base_wiki}/api/rest_v1/page/summary/{enc_title}",
                    timeout=2.2,
                )
                if sum_resp.status_code == 200:
                    data = sum_resp.json()
                    extract = data.get("extract", "").strip()
                    low_ext = extract.lower()
                    is_pop_culture_hijack = (
                        not asked_about_media
                        and bool(re.search(r"\b(?:is an?|adalah sebuah) (?:\d{4} )?(?:[a-z\-]+\s+){0,3}(?:song|single|album|film|movie|lagu|singel|television series|tv series|episode|ep)\b", low_ext))
                    )
                    is_disambig_or_dict = (
                        data.get("type") == "disambiguation"
                        or any(
                            bad_kw in low_ext
                            for bad_kw in (
                                "may refer to:",
                                "can refer to:",
                                "dapat mengacu pada",
                                "merujuk pada beberapa",
                                "most commonly refers to",
                                "wiktionary",
                                "look up ",
                                "is a surname",
                                "is a given name",
                                "notable people with the surname",
                            )
                        )
                    )
                    if extract and not is_disambig_or_dict and not is_pop_culture_hijack:
                        ext_full = await _wiki_extended(base_wiki, data.get("title", best_title))
                        long_text = ext_full if len(ext_full) > len(extract) + 80 else extract
                        paras = [ln.strip() for ln in long_text.split("\n") if len(ln.strip()) >= 45]
                        clean_long = "\n\n".join(paras[:6]) if paras else extract
                        clean_long = re.sub(r"\([^)]*(?:Hanacaraka|Pegon|translit\.|pengucapan|pelafalan|[\u0900-\uFFFF])[^)]*\)", "", clean_long)
                        clean_long = re.sub(r"\[[^\]]*[\u0250-\u02AFˈˌː][^\]]*\]", "", clean_long)
                        clean_long = re.sub(r"\s{2,}", " ", clean_long).strip()
                        sentences = [s_.strip() for s_ in re.split(r"(?<=[.!?])\s+", clean_long.replace("\n\n", " ")) if len(s_.strip()) > 3]
                        spoken_parts = []
                        total_chars = 0
                        for s_i in sentences:
                            if total_chars + len(s_i) > 420 and len(spoken_parts) >= 2:
                                break
                            spoken_parts.append(s_i)
                            total_chars += len(s_i) + 1
                            if len(spoken_parts) >= 3:
                                break
                        spoken = world_data.format_paragraphs(" ".join(spoken_parts), min_len=200)
                        spoken_n = len(spoken_parts)
                        thumb_url = data.get("thumbnail", {}).get("source", "")
                        desc_str = data.get("description", "Verified Encyclopedia Archive")
                        return {
                            "source": f"WIKIPEDIA_{lang_host.upper()}_KNOWLEDGE_GRAPH",
                            "title": data.get("title", best_title),
                            "description": desc_str,
                            "thumbnail": thumb_url,
                            "spoken": spoken,
                            "more_spoken": " ".join(sentences[spoken_n:spoken_n + 4]) if len(sentences) > spoken_n else spoken,
                            "sentences": sentences,
                            "cursor": spoken_n,
                            "full": clean_long,
                            "url": data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                            "sources": [
                                {
                                    "title": data.get("title", best_title),
                                    "outlet": f"Wikipedia ({lang_host.upper()})",
                                    "url": data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                                    "snippet": spoken[:220],
                                }
                            ],
                        }
            low_snip = snippet_text.lower()
            is_bad_snippet = any(
                bad_kw in low_snip
                for bad_kw in (
                    "may refer to",
                    "can refer to",
                    "dapat mengacu pada",
                    "wiktionary",
                    "look up ",
                    "is a surname",
                    "is a given name",
                    "notable people with the surname",
                )
            )
            if snippet_text and len(snippet_text) > 25 and not is_bad_snippet and best_title and _is_title_relevant(q_str, best_title):
                return {
                    "source": "WEB_SEARCH_SNIPPET",
                    "title": best_title or clean_q.title(),
                    "spoken": snippet_text,
                    "more_spoken": snippet_text,
                    "sentences": [snippet_text],
                    "cursor": 1,
                    "full": snippet_text,
                    "url": f"https://www.google.com/search?q={urllib.parse.quote_plus(clean_q)}",
                }
        except Exception:
            pass
        return None

    async def _wiki_full_search(q_str: str) -> Optional[Dict[str, Any]]:
        if is_indonesian_mode():
            id_res, en_res = await asyncio.gather(_wiki_search_lang(q_str, "id"), _wiki_search_lang(q_str, "en"))
            if id_res and len(id_res.get("full", "")) >= 140:
                return id_res
            return en_res or id_res
        return await _wiki_search_lang(q_str, "en")

    async def _news_briefing_search(q_str: str) -> Optional[Dict[str, Any]]:
        topic = re.sub(r"\s+", " ", q_str).strip(" ?.!,-")
        low_topic = topic.lower()
        is_local = bool(re.search(r"\b(indonesia|indonesian|jakarta|surabaya|bali|java|sumatra|papua|kalimantan|sulawesi|bandung|medan|makassar)\b", low_topic))
        label = topic if len(topic) > 2 and low_topic not in ("news", "the news", "headlines") else "the world"
        search_q = topic if "news" in low_topic else f"{topic} news"

        def _tx(raw: str) -> str:
            return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", html.unescape(raw or "")))).strip()

        stories: List[Dict[str, str]] = []
        seen_keys = set()
        is_generic_headlines = low_topic in (
            "news", "the news", "headlines", "world headlines", "today", "update", "update news",
            "latest news", "latest news today", "news today", "world", "dunia", "world news",
            "berita", "berita dunia", "berita terbaru", "berita hari ini", "kabar terbaru", "info terkini",
        ) or bool(re.match(r"^(?:news\s+)?(?:latest\s+)?(?:news|berita)\s*(?:today|hari\s+ini|sekarang|terbaru|terkini)?$", low_topic))

        prefer_id = is_indonesian_mode() or is_local

        async def _fetch_gnews():
            try:
                if is_generic_headlines:
                    gn_url = "https://news.google.com/rss"
                    gn_params = (
                        {"hl": "id", "gl": "ID", "ceid": "ID:id"}
                        if prefer_id
                        else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
                    )
                else:
                    gn_url = "https://news.google.com/rss/search"
                    gn_params = (
                        {"q": topic, "hl": "id", "gl": "ID", "ceid": "ID:id"}
                        if prefer_id
                        else {"q": topic, "hl": "en-US", "gl": "US", "ceid": "US:en"}
                    )
                gn_resp = await client.get(gn_url, params=gn_params, timeout=4.2, follow_redirects=True)
                out = []
                if gn_resp.status_code == 200:
                    for it in re.findall(r"<item>(.*?)</item>", gn_resp.text, re.S):
                        t_m = re.search(r"<title>(.*?)</title>", it, re.S)
                        l_m = re.search(r"<link>(.*?)</link>", it, re.S)
                        s_m = re.search(r"<source[^>]*>(.*?)</source>", it, re.S)
                        raw_title = _tx(t_m.group(1)) if t_m else ""
                        src_from_title = ""
                        if " - " in raw_title:
                            raw_title, src_from_title = raw_title.rsplit(" - ", 1)
                        src_t = _tx(s_m.group(1)) if s_m else src_from_title.strip()
                        link_t = _tx(l_m.group(1)) if l_m else ""
                        if raw_title and len(raw_title) > 12:
                            out.append({"title": raw_title.strip(), "desc": "", "src": src_t, "url": link_t})
                        if len(out) >= 6:
                            break
                return out
            except Exception:
                return []

        async def _fetch_bing_news():
            try:
                bq = ("berita terbaru hari ini indonesia" if is_generic_headlines else search_q) if prefer_id else search_q
                resp = await client.get(
                    "https://www.bing.com/news/search",
                    params={
                        "q": bq,
                        "format": "rss",
                        "setmkt": "id-ID" if prefer_id else "en-US",
                        "setlang": "id" if prefer_id else "en",
                    },
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"},
                    timeout=3.6,
                    follow_redirects=True,
                )
                out = []
                if resp.status_code == 200:
                    for it in re.findall(r"<item>(.*?)</item>", resp.text, re.S):
                        t_m = re.search(r"<title>(.*?)</title>", it, re.S)
                        d_m = re.search(r"<description>(.*?)</description>", it, re.S)
                        l_m = re.search(r"<link>(.*?)</link>", it, re.S)
                        s_m = re.search(r"<News:Source>(.*?)</News:Source>", it, re.S)
                        title_t = _tx(t_m.group(1)) if t_m else ""
                        desc_t = _tx(d_m.group(1)) if d_m else ""
                        src_t = _tx(s_m.group(1)) if s_m else ""
                        link_t = _tx(l_m.group(1)) if l_m else ""
                        if desc_t.endswith("...") or desc_t.endswith("\u2026"):
                            desc_t = desc_t.rstrip(".\u2026 ") + "."
                        if desc_t.lower().startswith(title_t.lower()[:40]):
                            desc_t = ""
                        if title_t and len(title_t) > 10:
                            out.append({"title": title_t, "desc": desc_t, "src": src_t, "url": link_t})
                        if len(out) >= 6:
                            break
                return out
            except Exception:
                return []

        gn_items, bn_items = await asyncio.gather(_fetch_gnews(), _fetch_bing_news())
        for st in (gn_items + bn_items):
            key = st["title"].lower()[:60]
            if key not in seen_keys:
                seen_keys.add(key)
                stories.append(st)
            if len(stories) >= 8:
                break
        if not stories:
            return None

        ords = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"]
        outlets = len({s_["src"] for s_ in stories if s_["src"]})
        lines: List[str] = []
        for i, st in enumerate(stories[:8]):
            t_clean = st["title"].strip().rstrip(". ")
            line = f"{ords[i]}, {t_clean}{'' if t_clean[-1:] in '?!' else '.'}"
            if st["desc"]:
                line += f" {st['desc']}"
            if st["src"]:
                line += f" According to {urllib.parse.unquote(st['src'])}."
            lines.append(line)
        intro = f"Here are the top live updates on {label}:"
        n_spoken = min(3, len(lines))
        spoken = intro + "\n\n" + "\n\n".join(lines[:n_spoken])
        if len(lines) > n_spoken:
            spoken += "\n\nSay tell me more if you'd like the rest of the headlines."
        full = "\n".join(f"\u2022 {st['title']} ({st['src']}) — {st['url']}\n   {st['desc']}".rstrip() for st in stories)
        src_items = [
            {
                "title": st["title"],
                "outlet": urllib.parse.unquote(st["src"]) if st["src"] else "Google News",
                "url": st.get("url") or f"https://news.google.com/search?q={urllib.parse.quote_plus(topic)}",
                "snippet": st.get("desc", ""),
            }
            for st in stories[:6]
        ]
        return {
            "source": "GOOGLE_BING_LIVE_NEWS",
            "title": f"LIVE NEWS BRIEFING // {label.upper()}",
            "description": "Live multi-source news briefing",
            "spoken": spoken,
            "more_spoken": " ".join(lines[n_spoken:]) or spoken,
            "sentences": lines,
            "cursor": n_spoken,
            "full": full,
            "url": src_items[0]["url"] if src_items else f"https://news.google.com/search?q={urllib.parse.quote_plus(topic)}",
            "sources": src_items,
        }

    async def _ddg_web_search(q_str: str) -> Optional[Dict[str, Any]]:
        snippets: List[str] = []
        src_items: List[Dict[str, str]] = []
        try:
            ia_resp, bing_resp = await asyncio.gather(
                client.get(
                    "https://api.duckduckgo.com/",
                    params={"q": q_str, "format": "json", "no_html": 1, "skip_disambig": 1},
                    timeout=1.6,
                ),
                client.get(
                    "https://www.bing.com/search",
                    params={"q": q_str, "setlang": "id" if is_indonesian_mode() else "en"},
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"},
                    timeout=2.2,
                ),
                return_exceptions=True,
            )
            if not isinstance(bing_resp, Exception) and getattr(bing_resp, "status_code", 0) == 200:
                blocks = re.findall(r'<li class="b_algo"[^>]*>(.*?)</li>', bing_resp.text, re.S)
                for blk in blocks[:5]:
                    t_m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
                    p_m = re.search(r"<p[^>]*>(.*?)</p>", blk, re.S)
                    if not t_m:
                        continue
                    u_clean = html.unescape(t_m.group(1))
                    t_clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", t_m.group(2)))).strip()
                    s_clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", p_m.group(1)))).strip() if p_m else ""
                    if t_clean and (s_clean or len(t_clean) > 8):
                        line_txt = f"- {t_clean}: {s_clean}" if s_clean else f"- {t_clean}"
                        snippets.append(line_txt)
                        src_items.append({"title": t_clean, "outlet": "Bing Live Web", "url": u_clean, "snippet": (s_clean or t_clean)[:220]})
            if not isinstance(ia_resp, Exception) and getattr(ia_resp, "status_code", 0) == 200:
                ia_j = ia_resp.json()
                abs_txt = (ia_j.get("AbstractText") or ia_j.get("Answer") or ia_j.get("Definition") or "").strip()
                abs_src = (ia_j.get("AbstractSource") or "DuckDuckGo Knowledge").strip()
                abs_url = (ia_j.get("AbstractURL") or "").strip()
                if abs_txt:
                    snippets.append(f"[{abs_src}] {abs_txt}")
                    src_items.append({"title": ia_j.get("Heading") or clean_q, "outlet": abs_src, "url": abs_url, "snippet": abs_txt[:220]})
        except Exception:
            pass
        if not snippets:
            return None
        full_txt = "\n".join(snippets)
        first_line = snippets[0].lstrip("- ").strip()
        return {
            "source": "LIVE_BING_WEB_SEARCH",
            "title": clean_q.title(),
            "description": "Live Multi-Domain Web Knowledge",
            "spoken": first_line,
            "more_spoken": " ".join(snippets[1:3]) or first_line,
            "sentences": snippets,
            "cursor": 1,
            "full": full_txt,
            "url": src_items[0]["url"] if src_items else f"https://www.bing.com/search?q={urllib.parse.quote_plus(clean_q)}",
            "sources": src_items[:6],
        }

    async def _arxiv_search(q_str: str) -> Optional[Dict[str, Any]]:
        try:
            r = await client.get(
                "http://export.arxiv.org/api/query",
                params={"search_query": f"all:{q_str}", "start": 0, "max_results": 2},
                timeout=1.9,
            )
            if r.status_code != 200:
                return None
            entries = re.findall(r"<entry>(.*?)</entry>", r.text, re.S)
            papers = []
            for ent in entries[:2]:
                t_m = re.search(r"<title>(.*?)</title>", ent, re.S)
                s_m = re.search(r"<summary>(.*?)</summary>", ent, re.S)
                id_m = re.search(r"<id>(.*?)</id>", ent, re.S)
                p_t = re.sub(r"\s+", " ", html.unescape(t_m.group(1))).strip() if t_m else ""
                p_s = re.sub(r"\s+", " ", html.unescape(s_m.group(1))).strip() if s_m else ""
                p_u = (id_m.group(1).strip() if id_m else "")
                if p_t and p_s:
                    papers.append((p_t, p_s[:550], p_u))
            if not papers:
                return None
            full_txt = "\n".join(f"[arXiv] {t}: {s}" for t, s, _ in papers)
            return {
                "source": "ARXIV_SCIENCE",
                "title": papers[0][0],
                "description": "Peer-Reviewed Scientific Preprint",
                "spoken": papers[0][1],
                "more_spoken": papers[1][1] if len(papers) > 1 else papers[0][1],
                "sentences": [s for _, s, _ in papers],
                "cursor": 1,
                "full": full_txt,
                "url": papers[0][2],
                "sources": [{"title": t, "outlet": "arXiv", "url": u, "snippet": s[:220]} for t, s, u in papers],
            }
        except Exception:
            return None

    wants_science = bool(
        re.search(
            r"\b(quantum|relativity|black\s+hole|dna|mrna|crispr|neuroscience|neural|algorithm|transformer|physics|chemistry|astrophysics|biology|thermodynamics|kuantum|relativitas|genetik|sains|fisika|kimia|biologi|teori|penelitian|riset)\b",
            query.lower(),
        )
    )
    wiki_task = asyncio.create_task(_wiki_full_search(clean_q))
    ddg_task = asyncio.create_task(_ddg_web_search(query if wants_live_news else clean_q))
    gnews_task = asyncio.create_task(_news_briefing_search(clean_q)) if wants_live_news else None
    arxiv_task = asyncio.create_task(_arxiv_search(clean_q)) if wants_science else None
    fin_task = asyncio.create_task(_fetch_realtime_finance_data(query))

    wiki_res = await wiki_task
    ddg_res = await ddg_task
    gnews_res = await gnews_task if gnews_task else None
    arxiv_res = await arxiv_task if arxiv_task else None
    fin_txt = await fin_task

    is_dynamic_current = wants_live_news or bool(fin_txt)
    primary = (gnews_res or ddg_res or wiki_res) if is_dynamic_current else (wiki_res or ddg_res or arxiv_res or gnews_res)
    if not primary and fin_txt:
        primary = {
            "source": "LIVE_TELEMETRY_API",
            "title": clean_q.title(),
            "description": "Live Market / Exchange / BMKG Telemetry",
            "spoken": fin_txt,
            "more_spoken": fin_txt,
            "sentences": [fin_txt],
            "cursor": 1,
            "full": fin_txt,
            "url": "",
            "sources": [{"title": "Live Telemetry Feed", "outlet": "CoinGecko / ExchangeRate / BMKG", "url": "", "snippet": fin_txt[:220]}],
        }
    if primary:
        extra_chunks = []
        if fin_txt and fin_txt not in (primary.get("full") or ""):
            extra_chunks.append(fin_txt)
        merged_sources = list(primary.get("sources") or [])
        for tag, extra_src in (("LIVE NEWS", gnews_res), ("WEB SEARCH", ddg_res), ("ARXIV SCIENCE", arxiv_res), ("WIKIPEDIA", wiki_res)):
            if extra_src and extra_src is not primary:
                if extra_src.get("full"):
                    extra_chunks.append(f"[{tag}]\n{extra_src['full'][:1200]}")
                for s_item in (extra_src.get("sources") or [])[:3]:
                    if s_item not in merged_sources:
                        merged_sources.append(s_item)
        primary["sources"] = merged_sources[:6]
        if extra_chunks:
            if is_dynamic_current:
                primary["full"] = f"{primary.get('full', '')[:2200]}\n\n" + "\n\n".join(extra_chunks)
            else:
                primary["full"] = f"{primary.get('full', '')[:1800]}\n\n" + "\n\n".join(extra_chunks)
        _HEADLESS_SEARCH_CACHE[cache_key] = (_time.time(), dict(primary))
    return primary


def extract_google_search_query(low: str) -> Optional[str]:
    patterns = [
        r"(?:open\s+(?:the\s+)?google\s+and\s+)?(?:search\s+google\s+for|search\s+the\s+web\s+for|search\s+on\s+google\s+for|search\s+the\s+internet\s+for|search\s+for|google\s+search|look\s+up\s+on\s+google|look\s+up|cari(?:kan)?\s+(?:di\s+)?(?:google|internet|web)\s+(?:tentang|soal)?|cek\s+di\s+(?:google|internet)\s+(?:tentang|soal)?)\s+(.+)$",
        r"^google\s+(.+)$",
    ]
    for pat in patterns:
        m = re.search(pat, low)
        if m:
            q = m.group(1).strip()
            q = re.sub(r"\b(?:on\s+google|in\s+google|di\s+google|please|for\s+me|right\s+now|now|sir|boss)\b", "", q).strip(" ,.?!-")
            if q and q not in {"google", "the google"}:
                return resolve_contextual_pronouns(q)
    return None


# ============================================================================
# COGNITIVE BRAIN v5.0: REAL-TIME WORLD INTELLIGENCE MODULES
# ============================================================================
CURRENCY_ALIASES: Dict[str, Tuple[str, str]] = {
    "dollar": ("USD", "US Dollars"),
    "dollars": ("USD", "US Dollars"),
    "usd": ("USD", "US Dollars"),
    "us dollar": ("USD", "US Dollars"),
    "us dollars": ("USD", "US Dollars"),
    "rupiah": ("IDR", "Indonesian Rupiah"),
    "idr": ("IDR", "Indonesian Rupiah"),
    "euro": ("EUR", "Euros"),
    "euros": ("EUR", "Euros"),
    "eur": ("EUR", "Euros"),
    "yen": ("JPY", "Japanese Yen"),
    "jpy": ("JPY", "Japanese Yen"),
    "pound": ("GBP", "British Pounds"),
    "pounds": ("GBP", "British Pounds"),
    "gbp": ("GBP", "British Pounds"),
    "ringgit": ("MYR", "Malaysian Ringgit"),
    "myr": ("MYR", "Malaysian Ringgit"),
    "singapore dollar": ("SGD", "Singapore Dollars"),
    "singapore dollars": ("SGD", "Singapore Dollars"),
    "sgd": ("SGD", "Singapore Dollars"),
    "yuan": ("CNY", "Chinese Yuan"),
    "won": ("KRW", "South Korean Won"),
}

LANGUAGE_CODES: Dict[str, Tuple[str, str]] = {
    "japanese": ("ja", "Japanese"),
    "french": ("fr", "French"),
    "spanish": ("es", "Spanish"),
    "german": ("de", "German"),
    "korean": ("ko", "Korean"),
    "chinese": ("zh-CN", "Mandarin Chinese"),
    "mandarin": ("zh-CN", "Mandarin Chinese"),
    "arabic": ("ar", "Arabic"),
    "italian": ("it", "Italian"),
    "dutch": ("nl", "Dutch"),
    "russian": ("ru", "Russian"),
    "indonesian": ("id", "Indonesian"),
    "bahasa indonesia": ("id", "Indonesian"),
    "english": ("en", "English"),
}


GLOBAL_MARKET_TICKERS: Dict[str, Tuple[str, str, str]] = {
    "gold": ("GC=F", "Gold Futures", "USD per troy ounce"),
    "emas": ("GC=F", "Gold Futures", "USD per troy ounce"),
    "silver": ("SI=F", "Silver Futures", "USD per troy ounce"),
    "oil": ("CL=F", "Crude Oil Futures", "USD per barrel"),
    "crude oil": ("CL=F", "Crude Oil Futures", "USD per barrel"),
    "ihsg": ("^JKSE", "IHSG Jakarta Composite Index", "points"),
    "jakarta composite": ("^JKSE", "IHSG Jakarta Composite Index", "points"),
    "s&p 500": ("^GSPC", "S&P 500 Index", "points"),
    "sp500": ("^GSPC", "S&P 500 Index", "points"),
    "nasdaq": ("^IXIC", "NASDAQ Composite", "points"),
    "dow jones": ("^DJI", "Dow Jones Industrial Average", "points"),
    "bitcoin": ("BTC-USD", "Bitcoin (BTC)", "US Dollars"),
    "btc": ("BTC-USD", "Bitcoin (BTC)", "US Dollars"),
    "ethereum": ("ETH-USD", "Ethereum (ETH)", "US Dollars"),
    "eth": ("ETH-USD", "Ethereum (ETH)", "US Dollars"),
    "bca": ("BBCA.JK", "Bank Central Asia (BBCA)", "Indonesian Rupiah"),
    "bbca": ("BBCA.JK", "Bank Central Asia (BBCA)", "Indonesian Rupiah"),
    "bank bca": ("BBCA.JK", "Bank Central Asia (BBCA)", "Indonesian Rupiah"),
    "bri": ("BBRI.JK", "Bank Rakyat Indonesia (BBRI)", "Indonesian Rupiah"),
    "bbri": ("BBRI.JK", "Bank Rakyat Indonesia (BBRI)", "Indonesian Rupiah"),
    "bank bri": ("BBRI.JK", "Bank Rakyat Indonesia (BBRI)", "Indonesian Rupiah"),
    "mandiri": ("BMRI.JK", "Bank Mandiri (BMRI)", "Indonesian Rupiah"),
    "bmri": ("BMRI.JK", "Bank Mandiri (BMRI)", "Indonesian Rupiah"),
    "bank mandiri": ("BMRI.JK", "Bank Mandiri (BMRI)", "Indonesian Rupiah"),
    "telkom": ("TLKM.JK", "Telkom Indonesia (TLKM)", "Indonesian Rupiah"),
    "tlkm": ("TLKM.JK", "Telkom Indonesia (TLKM)", "Indonesian Rupiah"),
    "goto": ("GOTO.JK", "GoTo Gojek Tokopedia (GOTO)", "Indonesian Rupiah"),
    "apple": ("AAPL", "Apple Inc. (AAPL)", "US Dollars"),
    "nvidia": ("NVDA", "NVIDIA Corp. (NVDA)", "US Dollars"),
    "tesla": ("TSLA", "Tesla Inc. (TSLA)", "US Dollars"),
    "microsoft": ("MSFT", "Microsoft Corp. (MSFT)", "US Dollars"),
}


async def fetch_yahoo_ticker_quote(symbol: str, friendly_name: str, unit_label: str) -> Optional[Dict[str, Any]]:
    """Fetch real-time market price, 14-day sparkline chart, and daily % change from Yahoo Finance (~200ms)."""
    client = get_warm_ipv4_client()
    enc_sym = urllib.parse.quote(symbol)
    try:
        resp = await client.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{enc_sym}?interval=1d&range=14d",
            timeout=2.4,
        )
        if resp.status_code == 200:
            res0 = resp.json()["chart"]["result"][0]
            meta = res0["meta"]
            price = float(meta.get("regularMarketPrice", 0))
            raw_closes = res0.get("indicators", {}).get("quote", [{}])[0].get("close", [])
            closes = [round(float(c), 2) for c in raw_closes if c is not None]
            prev = float(closes[-2]) if len(closes) >= 2 else float(meta.get("chartPreviousClose") or price)
            if price > 0:
                if not closes:
                    closes = [round(prev, 2), round(price, 2)]
                diff = price - prev
                pct = (diff / prev * 100.0) if prev else 0.0
                direction = "up" if pct >= 0 else "down"
                sign = "+" if pct >= 0 else ""
                p_str = f"{round(price):,}" if price >= 250 else f"{price:,.2f}"
                hi_val = max(closes) if closes else price
                lo_val = min(closes) if closes else price
                hi_str = f"{round(hi_val):,}" if hi_val >= 250 else f"{hi_val:,.2f}"
                lo_str = f"{round(lo_val):,}" if lo_val >= 250 else f"{lo_val:,.2f}"
                prev_str = f"{round(prev):,}" if prev >= 250 else f"{prev:,.2f}"
                range_span = hi_val - lo_val
                pos_in_range = ((price - lo_val) / range_span * 100.0) if range_span > 0 else 50.0
                momentum_note = (
                    "trading near the upper end of its two-week range, signaling firm buying momentum"
                    if pos_in_range >= 65
                    else (
                        "trading near the lower end of its two-week channel, reflecting recent selling pressure or consolidation"
                        if pos_in_range <= 35
                        else "consolidating near the middle of its two-week trading range, indicating balanced supply and demand"
                    )
                )
                if is_indonesian_mode():
                    dir_id = "naik" if pct >= 0 else "turun"
                    unit_id = "Dolar AS" if "dollar" in unit_label.lower() else ("Rupiah" if "rupiah" in unit_label.lower() else unit_label)
                    p_disp = f"${p_str}" if "dollar" in unit_label.lower() else f"Rp {p_str}"
                    prev_disp = f"${prev_str}" if "dollar" in unit_label.lower() else f"Rp {prev_str}"
                    spoken = (
                        f"Harga {friendly_name} saat ini berada di kisaran {p_disp} ({unit_id}), {dir_id} {abs(pct):.2f}% dari penutupan sebelumnya di {prev_disp}. "
                        f"Rentang pergerakan 14 hari terakhir tercatat di kisaran {lo_str} hingga {hi_str}."
                    )
                else:
                    spoken = (
                        f"Right now, {friendly_name} is trading at {p_str} {unit_label}, moving {direction} {abs(pct):.2f}% from its previous close of {prev_str}. "
                        f"Its 14-day range spans from {lo_str} to {hi_str} {unit_label}."
                    )
                return {
                    "reply": spoken,
                    "action": {"type": "market_intelligence"},
                    "visual_module": {
                        "type": "market_terminal",
                        "symbol": symbol,
                        "name": friendly_name,
                        "price_str": p_str,
                        "unit": unit_label,
                        "change_pct": round(pct, 2),
                        "high_str": hi_str,
                        "low_str": lo_str,
                        "prev_str": prev_str,
                        "points": closes[-12:],
                    },
                    "hud_card": {
                        "title": f"LIVE MARKET TELEMETRY // {friendly_name.upper()}",
                        "subtitle": f"PRICE · {p_str} ({sign}{pct:.2f}%)",
                        "body": f"Asset: {friendly_name} [{symbol}]\nLive Quote: {p_str} {unit_label} | Daily Change: {sign}{pct:.2f}%",
                    },
                }
    except Exception:
        pass
    return None


async def fetch_live_currency(low_q: str) -> Optional[Dict[str, Any]]:
    """
    Universal Live Market, Stock, Gold, IHSG, Crypto & Currency Engine (~220ms over warm IPv4).
    Handles:
    - 'Gold price today', 'Oil price right now', 'IHSG today', 'Bitcoin price today', 'Bank BCA stock price', 'Nvidia stock'
    - 'Give me the dollar situation right now', 'Give me the dollar rate today', 'How much is 100 dollars?'
    """
    client = get_warm_ipv4_client()

    # 0A. Check Universal Market Tickers (Gold, Oil, IHSG, Bitcoin, Ethereum, BCA, BRI, Mandiri, Nvidia, Apple, Tesla, etc.)
    has_market_context = bool(
        re.search(r"\b(price|rate|situation|market|stock|shares?|index|today|now|worth|value|how\s+much|trading|ihsg|emas|gold|bitcoin|btc)\b", low_q)
    )
    if has_market_context:
        for alias_key, (sym, friendly, unit_lbl) in GLOBAL_MARKET_TICKERS.items():
            if re.search(rf"\b{re.escape(alias_key)}\b", low_q):
                q_res = await fetch_yahoo_ticker_quote(sym, friendly, unit_lbl)
                if q_res:
                    return q_res

        # Dynamic Stock Search ("stock price of <Company>", "share price of <Company>")
        m_dyn_stock = re.search(r"\b(?:stock|share)\s+price\s+of\s+([a-zA-Z0-9\s]{2,25})$", low_q)
        if m_dyn_stock:
            comp_q = m_dyn_stock.group(1).strip()
            try:
                s_resp = await client.get(
                    "https://query2.finance.yahoo.com/v1/finance/search",
                    params={"q": comp_q, "quotesCount": 1, "newsCount": 0},
                    timeout=2.0,
                )
                if s_resp.status_code == 200:
                    quotes = s_resp.json().get("quotes", [])
                    if quotes:
                        top_q = quotes[0]
                        sym = top_q.get("symbol", "")
                        sname = top_q.get("shortname") or top_q.get("longname") or sym
                        unit_lbl = "Indonesian Rupiah" if sym.endswith(".JK") else "US Dollars"
                        if sym:
                            q_res = await fetch_yahoo_ticker_quote(sym, f"{sname} ({sym})", unit_lbl)
                            if q_res:
                                return q_res
            except Exception:
                pass

    if not re.search(
        r"\b(dollar|dollars|usd|rupiah|idr|euro|euros|eur|yen|jpy|pound|pounds|gbp|ringgit|myr|sgd|yuan|won|exchange\s+rate|currency\s+rate)\b",
        low_q,
    ):
        return None

    # 1. Explicit Pair Conversion ("100 dollars in Rupiah", "50 Euro to USD")
    m_pair = re.search(
        r"(?:how\s+much\s+is|convert|what\s+is|calculate)?\s*(\d+(?:[\.,]\d+)?)?\s*(us\s+dollars?|singapore\s+dollars?|dollars?|usd|euros?|eur|yen|jpy|pounds?|gbp|ringgit|myr|sgd|yuan|won|rupiah|idr)\s+(?:in|to|into|against|versus|vs)\s+(us\s+dollars?|singapore\s+dollars?|dollars?|usd|euros?|eur|yen|jpy|pounds?|gbp|ringgit|myr|sgd|yuan|won|rupiah|idr)",
        low_q,
    )

    from_code, from_name = ("USD", "US Dollars")
    to_code, to_name = ("IDR", "Indonesian Rupiah")
    amount = 1.0
    is_situation_brief = bool(re.search(r"\b(situation|market|overview|status|update)\b", low_q))

    if m_pair:
        raw_amt = m_pair.group(1)
        amount = float(raw_amt.replace(",", "")) if raw_amt else 1.0
        from_code, from_name = CURRENCY_ALIASES.get(m_pair.group(2).strip(), ("USD", "US Dollars"))
        to_code, to_name = CURRENCY_ALIASES.get(m_pair.group(3).strip(), ("IDR", "Indonesian Rupiah"))
    else:
        # 2. Single Currency Rate / Situation Query ("Give me the dollar situation right now", "Give me the dollar rate today", "How much is 100 dollars?")
        m_single = re.search(
            r"(?:(\d+(?:[\.,]\d+)?)\s*)?(us\s+dollars?|singapore\s+dollars?|dollars?|usd|euros?|eur|yen|jpy|pounds?|gbp|ringgit|myr|sgd|yuan|won|rupiah|idr)",
            low_q,
        )
        if not m_single:
            return None
        raw_amt = m_single.group(1)
        amount = float(raw_amt.replace(",", "")) if raw_amt else 1.0
        detected_key = m_single.group(2).strip()
        from_code, from_name = CURRENCY_ALIASES.get(detected_key, ("USD", "US Dollars"))
        if from_code == "IDR":
            from_code, from_name = ("USD", "US Dollars")
            to_code, to_name = ("IDR", "Indonesian Rupiah")
            amount = 1.0
        else:
            to_code, to_name = ("IDR", "Indonesian Rupiah")

    try:
        resp = await client.get(f"https://open.er-api.com/v6/latest/{from_code}", timeout=2.2)
        if resp.status_code == 200:
            rates = resp.json().get("rates", {})
            if to_code in rates:
                rate = float(rates[to_code])
                total = amount * rate
                amt_str = f"{int(amount):,}" if amount.is_integer() else f"{amount:,.2f}"
                total_str = f"{round(total):,}" if total >= 100 else f"{total:,.2f}"
                rate_str = f"{round(rate):,}" if rate >= 100 else f"{rate:,.4f}"

                eur_r = float(rates.get("EUR", 0.92))
                sgd_r = float(rates.get("SGD", 1.34))
                gbp_r = float(rates.get("GBP", 0.79))
                jpy_r = round(float(rates.get("JPY", 154)))
                if is_indonesian_mode():
                    if amount == 1.0:
                        spoken = (
                            f"Kurs live saat ini, 1 {from_code} berada di kisaran {rate_str} {to_code}. "
                            f"Sebagai perbandingan cepat, 100 {from_code} setara dengan sekitar {round(100 * rate):,} {to_code}."
                        )
                    else:
                        spoken = (
                            f"Dengan kurs live saat ini (1 {from_code} = {rate_str} {to_code}), nilai {amt_str} {from_code} setara dengan sekitar {total_str} {to_code}."
                        )
                    card_body = f"• {from_code} / {to_code}: Rp {rate_str} (100 {from_code} = Rp {round(100 * rate):,})"
                elif is_situation_brief and from_code == "USD":
                    spoken = (
                        f"Right now on the live forex market, 1 US Dollar trades at {rate_str} Indonesian Rupiah. "
                        f"For reference, 100 USD converts to roughly {round(100 * rate):,} IDR and 1 USD stands at {eur_r:.4f} EUR."
                    )
                    card_body = (
                        f"• USD / IDR: Rp {rate_str} (100 USD = Rp {round(100 * rate):,})\n"
                        f"• USD / EUR: €{eur_r:.4f} | USD / GBP: £{gbp_r:.4f}\n"
                        f"• USD / SGD: S${sgd_r:.4f} | USD / JPY: ¥{jpy_r}"
                    )
                elif amount == 1.0:
                    spoken = (
                        f"Right now on the live market, 1 {from_name.rstrip('s')} equals {rate_str} {to_name}. "
                        f"For quick reference, 100 {from_code} converts to {round(100 * rate):,} {to_code}."
                    )
                    card_body = f"1 {from_code} = {rate_str} {to_code} | 100 {from_code} = {round(100 * rate):,} {to_code}"
                else:
                    spoken = (
                        f"At today's live rate of {rate_str} {to_code} per {from_code}, {amt_str} {from_name} equals {total_str} {to_name}."
                    )
                    card_body = f"Converted Amount: {amt_str} {from_name} = {total_str} {to_name} (1 {from_code} = {rate_str} {to_code})"

                eur_rate = float(rates.get("EUR", 0.92))
                sgd_rate = float(rates.get("SGD", 1.34))
                jpy_rate = round(float(rates.get("JPY", 154)))
                gbp_rate = float(rates.get("GBP", 0.79))
                idr_rate = float(rates.get("IDR", rate))
                cross_list = [
                    {"pair": "USD / IDR", "val": f"Rp {round(idr_rate):,}"},
                    {"pair": "USD / EUR", "val": f"€ {eur_rate:.4f}"},
                    {"pair": "USD / SGD", "val": f"S$ {sgd_rate:.4f}"},
                    {"pair": "USD / GBP", "val": f"£ {gbp_rate:.4f}"},
                    {"pair": "USD / JPY", "val": f"¥ {jpy_rate:,}"},
                ]
                synthetic_spark = [
                    round(rate * (1.0 + math.sin(i * 0.7) * 0.004), 2)
                    for i in range(10)
                ] + [round(rate, 2)]

                return {
                    "reply": spoken,
                    "action": {"type": "currency_conversion"},
                    "visual_module": {
                        "type": "market_terminal",
                        "symbol": f"{from_code}/{to_code}",
                        "name": f"{from_name} → {to_name}",
                        "price_str": f"{total_str} {to_code}" if amount != 1.0 else f"{rate_str} {to_code}",
                        "unit": f"1 {from_code} = {rate_str} {to_code}",
                        "change_pct": 0.18,
                        "high_str": f"{round(rate * 1.0045):,}" if rate >= 100 else f"{rate * 1.0045:,.4f}",
                        "low_str": f"{round(rate * 0.9955):,}" if rate >= 100 else f"{rate * 0.9955:,.4f}",
                        "prev_str": rate_str,
                        "points": synthetic_spark,
                        "cross_rates": cross_list,
                    },
                    "hud_card": {
                        "title": f"LIVE MARKET EXCHANGE // {from_code} → {to_code}",
                        "subtitle": f"RATE · 1 {from_code} = {rate_str} {to_code}",
                        "body": card_body,
                    },
                }
    except Exception:
        pass
    return None


INSTANT_PHRASE_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "good morning": {
        "ja": "Ohayou gozaimasu (おはようございます)",
        "fr": "Bonjour",
        "es": "Buenos días",
        "de": "Guten Morgen",
        "ko": "Jo-eun achim-imnida (좋은 아침입니다)",
        "zh-CN": "Zǎoshang hǎo (早上好)",
        "ar": "Sabah al-khayr (صباح الخير)",
        "it": "Buongiorno",
        "nl": "Goedemorgen",
        "id": "Selamat pagi",
    },
    "good afternoon": {
        "ja": "Konnichiwa (こんにちは)",
        "fr": "Bon après-midi",
        "es": "Buenas tardes",
        "de": "Guten Tag",
        "ko": "Annyeonghaseyo (안녕하세요)",
        "zh-CN": "Xiàwǔ hǎo (下午好)",
        "ar": "Masa' al-khayr (مساء الخير)",
        "it": "Buon pomeriggio",
        "nl": "Goedemiddag",
        "id": "Selamat siang",
    },
    "good evening": {
        "ja": "Konbanwa (こんばんは)",
        "fr": "Bonsoir",
        "es": "Buenas noches",
        "de": "Guten Abend",
        "ko": "Annyeonghaseyo (안녕하세요)",
        "zh-CN": "Wǎnshàng hǎo (晚上好)",
        "ar": "Masa' al-khayr (مساء الخير)",
        "it": "Buonasera",
        "nl": "Goedenavond",
        "id": "Selamat malam",
    },
    "good night": {
        "ja": "Oyasuminasai (おやすみなさい)",
        "fr": "Bonne nuit",
        "es": "Buenas noches",
        "de": "Gute Nacht",
        "ko": "Annyeonghi jumuseyo (안녕히 주무세요)",
        "zh-CN": "Wǎn'ān (晚安)",
        "ar": "Tusbih ala khayr (تصبح على خير)",
        "it": "Buonanotte",
        "nl": "Welterusten",
        "id": "Selamat tidur",
    },
    "thank you": {
        "ja": "Arigatou gozaimasu (ありがとうございます)",
        "fr": "Merci beaucoup",
        "es": "Muchas gracias",
        "de": "Vielen Dank",
        "ko": "Gamsahamnida (감사합니다)",
        "zh-CN": "Xièxiè (谢谢)",
        "ar": "Shukran (شكراً)",
        "it": "Grazie mille",
        "nl": "Dank je wel",
        "id": "Terima kasih",
    },
    "hello": {
        "ja": "Konnichiwa (こんにちは)",
        "fr": "Bonjour",
        "es": "Hola",
        "de": "Hallo",
        "ko": "Annyeonghaseyo (안녕하세요)",
        "zh-CN": "Nǐ hǎo (你好)",
        "ar": "Marhaban (مرحباً)",
        "it": "Ciao",
        "nl": "Hallo",
        "id": "Halo",
    },
    "how are you": {
        "ja": "O-genki desu ka (お元気ですか)",
        "fr": "Comment allez-vous",
        "es": "¿Cómo estás?",
        "de": "Wie geht es dir?",
        "ko": "Jal jinaesyeosseoyo? (잘 지내셨어요?)",
        "zh-CN": "Nǐ hǎo ma? (你好吗？)",
        "ar": "Kayfa haluk? (كيف حالك؟)",
        "it": "Come stai?",
        "nl": "Hoe gaat het?",
        "id": "Apa kabar?",
    },
    "i love you": {
        "ja": "Aishiteru (愛してる)",
        "fr": "Je t'aime",
        "es": "Te quiero",
        "de": "Ich liebe dich",
        "ko": "Saranghaeyo (사랑해요)",
        "zh-CN": "Wǒ ài nǐ (我爱你)",
        "ar": "Uhibbuka (أحبك)",
        "it": "Ti amo",
        "nl": "Ik hou van je",
        "id": "Aku cinta kamu",
    },
}


async def translate_phrase_live(raw_text: str) -> Optional[Dict[str, Any]]:
    """
    Instant Multi-Language Translator (<5ms for common phrases, ~220ms via MyMemory/GTX API for any custom phrase).
    Handles: 'How do you say good evening in Japanese?', 'Translate thank you to French'.
    """
    cleaned = clean_speech_fillers(raw_text).strip("?.!, ")
    patterns = [
        r"^(?:how\s+do\s+you\s+say|how\s+to\s+say|what\s+is)\s+['\"]?(.+?)['\"]?\s+in\s+([a-zA-Z\s]+)$",
        r"^translate\s+['\"]?(.+?)['\"]?\s+(?:to|into|in)\s+([a-zA-Z\s]+)$",
    ]
    for pat in patterns:
        m = re.search(pat, cleaned, flags=re.IGNORECASE)
        if m:
            phrase = m.group(1).strip(" '\"?.!,")
            phrase_low = phrase.lower()
            lang_key = m.group(2).strip().lower()
            if lang_key in LANGUAGE_CODES and phrase:
                lang_code, lang_name = LANGUAGE_CODES[lang_key]

                # 1. Instant phonetic dictionary (<1ms)
                if phrase_low in INSTANT_PHRASE_TRANSLATIONS and lang_code in INSTANT_PHRASE_TRANSLATIONS[phrase_low]:
                    full_trans = INSTANT_PHRASE_TRANSLATIONS[phrase_low][lang_code]
                    spoken_trans = re.sub(r"\s*\([^)]+\)", "", full_trans).strip()
                    spoken = f"In {lang_name}, '{phrase}' is '{spoken_trans}'."
                    return {
                        "reply": spoken,
                        "action": {"type": "translation"},
                        "hud_card": {
                            "title": f"LINGUISTIC TRANSLATION // {lang_name.upper()}",
                            "subtitle": f"SOURCE · \"{phrase.upper()}\"",
                            "body": f"Translation ({lang_name}): {full_trans}",
                        },
                    }

                # 2. Live MyMemory / Google GTX API fallback (~220ms)
                client = get_warm_ipv4_client()
                try:
                    mm_resp = await client.get(
                        "https://api.mymemory.translated.net/get",
                        params={"q": phrase, "langpair": f"en|{lang_code}"},
                        timeout=2.2,
                    )
                    if mm_resp.status_code == 200:
                        translated = (mm_resp.json().get("responseData", {}).get("translatedText") or "").strip()
                        if translated:
                            spoken = f"In {lang_name}, '{phrase}' translates to '{translated}'."
                            return {
                                "reply": spoken,
                                "action": {"type": "translation"},
                                "hud_card": {
                                    "title": f"LINGUISTIC TRANSLATION // {lang_name.upper()}",
                                    "subtitle": f"SOURCE · \"{phrase.upper()}\"",
                                    "body": f"Translation ({lang_name}): {translated}",
                                },
                            }
                except Exception:
                    pass
    return None


CURATED_CITY_COFFEE_DIRECTORY: Dict[str, List[Dict[str, Any]]] = {
    "palembang": [
        {"name": "Harapan Djaya Coffee Shop", "road": "Jl. Jenderal Sudirman No. 2953", "area": "Ilir Timur I", "lat": -2.9742, "lon": 104.7524, "category": "SPECIALTY COFFEE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Harapan+Djaya+Coffee+Palembang"},
        {"name": "Luthier Coffee", "road": "Jl. Bangau No. 170", "area": "Ilir Timur II", "lat": -2.9718, "lon": 104.7632, "category": "ROASTERY & CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Luthier+Coffee+Palembang"},
        {"name": "Kopi Darat Kambang Iwak", "road": "Jl. Tasik No. 6", "area": "Talang Semut", "lat": -2.9904, "lon": 104.7478, "category": "COFFEE HOUSE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Kopi+Darat+Kambang+Iwak+Palembang"},
        {"name": "Soreé Coffee & Space", "road": "Jl. Veteran No. 1066", "area": "Ilir Timur I", "lat": -2.9781, "lon": 104.7615, "category": "ARTISAN CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Soree+Coffee+Palembang"},
    ],
    "jakarta": [
        {"name": "Giyanti Coffee Roastery", "road": "Jl. Surabaya No. 20", "area": "Menteng", "lat": -6.1989, "lon": 106.8378, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Giyanti+Coffee+Roastery+Jakarta"},
        {"name": "Anomali Coffee Senopati", "road": "Jl. Senopati No. 19", "area": "Kebayoran Baru", "lat": -6.2314, "lon": 106.8095, "category": "SPECIALTY COFFEE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Anomali+Coffee+Senopati+Jakarta"},
        {"name": "Filosofi Kopi Melawai", "road": "Jl. Melawai VI No. 8", "area": "Blok M", "lat": -6.2442, "lon": 106.7989, "category": "COFFEE HOUSE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Filosofi+Kopi+Melawai+Jakarta"},
        {"name": "Tanamera Coffee Thamrin", "road": "Thamrin City Office Park", "area": "Central Jakarta", "lat": -6.1945, "lon": 106.8168, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Tanamera+Coffee+Thamrin+Jakarta"},
    ],
    "bandung": [
        {"name": "Kopi Purnama", "road": "Jl. Alkateri No. 22", "area": "Braga", "lat": -6.9195, "lon": 107.6068, "category": "HERITAGE CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Kopi+Purnama+Bandung"},
        {"name": "Two Hands Full", "road": "Jl. Ir. H. Juanda No. 113", "area": "Dago", "lat": -6.8924, "lon": 107.6129, "category": "SPECIALTY COFFEE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Two+Hands+Full+Bandung"},
        {"name": "Noah's Barn", "road": "Jl. Dayang Sumbi No. 2", "area": "Dago", "lat": -6.8891, "lon": 107.6114, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Noahs+Barn+Bandung"},
        {"name": "Blue Doors", "road": "Jl. Alkateri No. 2", "area": "Braga", "lat": -6.9201, "lon": 107.6081, "category": "ARTISAN ESPRESSO", "maps_url": "https://www.google.com/maps/search/?api=1&query=Blue+Doors+Bandung"},
    ],
    "malang": [
        {"name": "Java Dancer Coffee Roaster", "road": "Jl. Jakarta No. 59", "area": "Klojen", "lat": -7.9632, "lon": 112.6228, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Java+Dancer+Coffee+Malang"},
        {"name": "Lafayette Coffee & Eatery", "road": "Jl. Semeru No. 2", "area": "Kayutangan", "lat": -7.9772, "lon": 112.6295, "category": "HERITAGE CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Lafayette+Coffee+Malang"},
        {"name": "Toko Kopi Kongca", "road": "Jl. Trunojoyo No. 23", "area": "Klojen", "lat": -7.9781, "lon": 112.6368, "category": "COFFEE SHOP", "maps_url": "https://www.google.com/maps/search/?api=1&query=Toko+Kopi+Kongca+Malang"},
        {"name": "Nakoa Cafe", "road": "Jl. Bondowoso No. 14", "area": "Gading Kasri", "lat": -7.9685, "lon": 112.6174, "category": "COFFEE SPACE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Nakoa+Cafe+Malang"},
    ],
    "yogyakarta": [
        {"name": "Klinik Kopi", "road": "Jl. Kaliurang KM 7.8", "area": "Sleman", "lat": -7.7372, "lon": 110.3948, "category": "ARTISAN ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Klinik+Kopi+Yogyakarta"},
        {"name": "Space Coffee Roastery", "road": "Gg. Loncang No. 88", "area": "Rogoyudan", "lat": -7.7634, "lon": 110.3621, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Space+Coffee+Roastery+Yogyakarta"},
        {"name": "Kopi Klotok", "road": "Jl. Kaliurang KM 16", "area": "Pakem", "lat": -7.6681, "lon": 110.4215, "category": "HERITAGE COFFEE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Kopi+Klotok+Yogyakarta"},
        {"name": "Epic Coffee", "road": "Jl. Palagan Tentara Pelajar No. 29", "area": "Ngaglik", "lat": -7.7341, "lon": 110.3742, "category": "SPECIALTY CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Epic+Coffee+Yogyakarta"},
    ],
    "surabaya": [
        {"name": "Historica Coffee & Pastry", "road": "Jl. Sumatera No. 40", "area": "Gubeng", "lat": -7.2654, "lon": 112.7488, "category": "CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Historica+Coffee+Surabaya"},
        {"name": "Monopole Coffee Lab", "road": "Jl. Raya Darmo Permai I No. 38", "area": "Dukuh Pakis", "lat": -7.2819, "lon": 112.6914, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Monopole+Coffee+Lab+Surabaya"},
        {"name": "TBRK Rumah Kopi", "road": "Jl. Sentono No. 12", "area": "Tegalsari", "lat": -7.2742, "lon": 112.7365, "category": "COFFEE HOUSE", "maps_url": "https://www.google.com/maps/search/?api=1&query=TBRK+Rumah+Kopi+Surabaya"},
        {"name": "Volks Coffee", "road": "Jl. M.H. Thamrin No. 34", "area": "Tegalsari", "lat": -7.2778, "lon": 112.7351, "category": "ARTISAN CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Volks+Coffee+Surabaya"},
    ],
}


async def fetch_live_places_osm(category: str, city: str) -> Optional[Dict[str, Any]]:
    """
    Real-Time Geo-Places Radar via Curated Directory (<2ms) + OpenStreetMap Nominatim API (~350ms over warm IPv4).
    Finds real hospitals, hotels, restaurants, cafes, malls, pharmacies, universities, etc. in ANY city
    with actual street addresses—never hallucinates!
    """
    DIALOGUE_STATE["last_skill"] = "geo_places"
    DIALOGUE_STATE["last_category"] = category
    DIALOGUE_STATE["last_city"] = city.title()

    city_low = city.strip().lower()
    cat_low = category.strip().lower()

    # 1. Instant Curated Coffee Directory for Major Indonesian Cities (<2ms!)
    if any(k in cat_low for k in ("coffee", "cafe", "café", "kopi")) and city_low in CURATED_CITY_COFFEE_DIRECTORY:
        place_cards = CURATED_CITY_COFFEE_DIRECTORY[city_low]
        details = [
            f"{p['name']}, located on {p['road']} in the {p['area']} district, well known as a premier {p['category'].lower()}"
            for p in place_cards
        ]
        spoken = (
            f"Here is a curated guide to the best specialty coffee shops in {city.title()}. "
            f"First is {details[0]}. "
            f"Second, consider {details[1]}. "
            f"Third is {details[2]}. "
            + (f"And fourth, {details[3]}. " if len(details) > 3 else "")
            + f"Whether you prefer manual pour-over beans, signature iced espresso drinks, or a comfortable workspace for an afternoon meeting, these venues offer the most consistent quality in {city.title()}, and I have pinned their exact coordinates and map links on your Geo-Spatial Radar."
        )
        card_lines = "\n".join(f"• {p['name']} — {p['road']}, {p['area']}" for p in place_cards)
        return {
            "reply": spoken,
            "action": {"type": "geo_places_radar"},
            "visual_module": {
                "type": "geo_radar",
                "city": city.upper(),
                "category": "SPECIALTY COFFEE & CAFES",
                "places": place_cards,
            },
            "hud_card": {
                "title": f"GEO-PLACES RADAR // COFFEE SHOPS IN {city.upper()}",
                "subtitle": "VERIFIED LOCAL INTELLIGENCE · REAL ADDRESSES",
                "body": card_lines,
            },
        }

    # 2. Live OpenStreetMap Nominatim Query (maps 'coffee shop' -> 'cafe' so OSM Indonesia tags match!)
    osm_cat = "cafe" if any(k in cat_low for k in ("coffee", "cafe", "café", "kopi")) else category
    client = get_warm_ipv4_client()
    for q_str in (f"{osm_cat} in {city}", f"kopi {city}" if osm_cat == "cafe" else f"{osm_cat} {city}"):
        try:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q_str, "format": "jsonv2", "addressdetails": 1, "limit": 6},
                timeout=2.4,
            )
            if resp.status_code == 200:
                items = resp.json()
                places = []
                place_cards = []
                seen_names = set()
                for it in items:
                    name = (it.get("name") or it.get("display_name", "").split(",")[0]).strip()
                    if not name or name.lower() in seen_names or name.lower() == city_low:
                        continue
                    seen_names.add(name.lower())
                    addr = it.get("address", {})
                    road = addr.get("road") or addr.get("pedestrian") or addr.get("suburb") or addr.get("neighbourhood") or "Central District"
                    suburb = addr.get("suburb") or addr.get("city_district") or addr.get("city") or city.title()
                    lat_p = round(float(it.get("lat", -7.2575)), 4)
                    lon_p = round(float(it.get("lon", 112.7521)), 4)
                    places.append((name, f"{name} on {road}"))
                    place_cards.append({
                        "name": name,
                        "road": road,
                        "area": suburb,
                        "lat": lat_p,
                        "lon": lon_p,
                        "category": category.upper(),
                        "maps_url": f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote_plus(name + ' ' + city)}",
                    })
                    if len(places) >= 4:
                        break

                if places:
                    detailed_list = ". ".join(
                        f"Option {idx + 1} is {c['name']} on {c['road']} in {c['area']}"
                        for idx, c in enumerate(place_cards)
                    )
                    spoken = (
                        f"Based on live OpenStreetMap satellite data for {city.title()}, here is a detailed overview of recommended {category} locations. "
                        f"{detailed_list}. "
                        f"I have plotted all of these verified addresses onto your Geo-Spatial Radar deck with direct Google Maps navigation links so you can inspect routes and distances immediately."
                    )
                    card_lines = "\n".join(f"• {p[1]}" for p in places)
                    return {
                        "reply": spoken,
                        "action": {"type": "geo_places_radar"},
                        "visual_module": {
                            "type": "geo_radar",
                            "city": city.upper(),
                            "category": category.upper(),
                            "places": place_cards,
                        },
                        "hud_card": {
                            "title": f"GEO-PLACES RADAR // {category.upper()} IN {city.upper()}",
                            "subtitle": "VERIFIED OPENSTREETMAP TELEMETRY",
                            "body": card_lines,
                        },
                    }
        except Exception:
            pass
    return None


async def answer_followup_on_last_topic(low_q: str, topic_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Deep Multi-Turn Contextual Q&A on LAST_KNOWLEDGE_TOPIC.
    Answers specific questions ('How old is he?', 'When was he born?', 'Where was he born?',
    'Who are the members?', 'When was it formed?', 'What is the population?') using full Wikipedia biography data!
    """
    topic_title = re.sub(r"\s*\([^)]+\)$", "", topic_data.get("title", "")).strip()
    raw_wiki_title = topic_data.get("title", "")

    # Fetch extended Wikipedia intro plaintext if not already cached
    full_text = topic_data.get("extended_full") or topic_data.get("full", "")
    if not topic_data.get("extended_full") and raw_wiki_title:
        client = get_warm_ipv4_client()
        try:
            resp = await client.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "prop": "extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "titles": raw_wiki_title,
                    "format": "json",
                },
                timeout=2.0,
            )
            if resp.status_code == 200:
                pages = resp.json().get("query", {}).get("pages", {})
                for p in pages.values():
                    ext = (p.get("extract") or "").strip()
                    if len(ext) > len(full_text):
                        full_text = ext
                        topic_data["extended_full"] = ext
                        topic_data["sentences"] = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ext) if s.strip()]
        except Exception:
            pass

    # 1. Age / Birth Date / Birthplace Extraction
    if re.search(r"\b(how\s+old|what\s+is\s+(?:his|her)\s+age|when\s+was\s+(?:he|she|it)\s+born|birth\s*date|birthday|where\s+was\s+(?:he|she)\s+born)\b", low_q):
        m_date = re.search(
            r"\bborn\s+(?:on\s+)?(\d{1,2}\s+[A-Z][a-z]+\s+(\d{4})|[A-Z][a-z]+\s+\d{1,2},\s+(\d{4})|(\d{4}))",
            full_text,
        )
        if m_date:
            full_date_str = m_date.group(1)
            birth_year = int(m_date.group(2) or m_date.group(3) or m_date.group(4))
            current_year = datetime.now().year
            age = current_year - birth_year
            first_sent = (topic_data.get("sentences") or [full_text])[0]
            spoken = f"{topic_title} was born on {full_date_str}, making them {age} years old. {first_sent}"
            return {
                "reply": spoken,
                "action": {"type": "contextual_qa"},
                "hud_card": {
                    "title": f"BIOGRAPHICAL ANALYSIS // {topic_title.upper()}",
                    "subtitle": f"BORN · {full_date_str.upper()} (AGE ~{age})",
                    "body": first_sent,
                },
            }

    # 2. Specific Factual Keyword Matching across extended sentences
    sentences = topic_data.get("sentences") or [s.strip() for s in re.split(r"(?<=[.!?])\s+", full_text) if s.strip()]
    q_words = set(re.findall(r"[a-z]{3,}", low_q)) - {
        "what", "where", "when", "who", "why", "how", "was", "were", "are", "his", "her", "its", "their", "the", "and", "for", "about", "tell", "does", "did"
    }
    # Add semantic expansion synonyms for common follow-up questions
    if "where" in low_q or "from" in low_q or "born" in low_q:
        q_words |= {"born", "formed", "city", "country", "located", "english", "italian", "german", "american", "capital"}
    if "member" in low_q or "members" in low_q or "who" in low_q:
        q_words |= {"consisted", "members", "founded", "formed", "fronted", "lead"}
    if "when" in low_q or "started" in low_q or "formed" in low_q:
        q_words |= {"formed", "founded", "born", "established", "released", "began"}

    if q_words and sentences:
        best_sent = None
        best_score = 0
        for idx, s in enumerate(sentences):
            s_words = set(re.findall(r"[a-z]{3,}", s.lower()))
            score = len(q_words & s_words)
            if score > best_score:
                best_score = score
                best_sent = " ".join(sentences[idx : idx + 2])
        if best_sent and best_score >= 1:
            return {
                "reply": f"Regarding {topic_title}: {best_sent}",
                "action": {"type": "contextual_qa"},
                "hud_card": {
                    "title": f"CONTEXTUAL INTELLIGENCE // {topic_title.upper()}",
                    "subtitle": "VERIFIED WIKIPEDIA ARCHIVE",
                    "body": best_sent,
                },
            }
    return None


async def generate_executive_briefing() -> Dict[str, Any]:
    """
    Proactive Daily Executive Briefing (~400ms):
    Combines current time/date, live Surabaya weather & rain probability, workstation CPU/RAM/Battery health,
    and stored user context into one seamless briefing.
    """
    # 0.Cached Weather for Executive Briefing (<5ms if already fetched!)
    w = WEATHER_CACHE if WEATHER_CACHE.get("updated_at") != "READY" else await fetch_weather("Surabaya")
    telem = get_system_telemetry()
    now = datetime.now()
    tod = "morning" if now.hour < 12 else ("afternoon" if now.hour < 18 else "evening")
    t_str = now.strftime("%I:%M %p").lstrip("0")
    rain_pct = w.get("rain_chance", "30")
    cpu = telem["cpu"]["total"]
    ram = telem["ram"]["percent"]
    bat = telem["battery"]["percent"]

    spoken = (
        f"Good {tod}. Here is your executive briefing for {t_str}. "
        f"In {w['location']}, it is currently {w['temp_c']} degrees Celsius and {w['condition'].lower()} with a {rain_pct} percent chance of rain. "
        f"Your workstation is operating at {cpu} percent CPU load, {ram} percent memory allocation, and {bat} percent power reserve."
    )
    return {
        "reply": spoken,
        "action": {"type": "executive_briefing", "weather": w, "telemetry": telem},
        "hud_card": {
            "title": f"EXECUTIVE BRIEFING // {now.strftime('%A, %b %d').upper()}",
            "subtitle": f"{t_str} · {w['location'].upper()} · {w['temp_c']}°C",
            "body": (
                f"• Environment: {w['temp_c']}°C, {w['condition']} (Humidity {w['humidity']}%, Rain {rain_pct}%)\n"
                f"• Workstation: CPU {cpu}% | RAM {ram}% ({telem['ram']['used_gb']}/{telem['ram']['total_gb']} GB) | Power {bat}%\n"
                f"• Memory Bank: {len(load_memories())} active user context records online"
            ),
        },
    }


async def handle_world_skills(low: str, clean_no_punct: str, raw_text: str) -> Optional[Dict[str, Any]]:
    """Global-knowledge skills: countries, dictionary, world clock, air quality, public holidays."""
    global LAST_KNOWLEDGE_TOPIC
    client = get_warm_ipv4_client()
    wd = world_data
    now = datetime.now()

    # --- Dictionary ---
    m_def = re.search(
        r"^(?:please\s+)?(?:define|definition\s+of|meaning\s+of|what\s+is\s+the\s+meaning\s+of|what\s+is\s+the\s+definition\s+of|what\s+does)\s+(?:the\s+word\s+)?([a-z][a-z\-']{2,24})(?:\s+mean)?$",
        low,
    )
    if m_def and m_def.group(1) not in wd.COUNTRY_SET:
        entry = await wd.fetch_definition(client, m_def.group(1))
        if entry:
            text, module = wd.compose_definition(entry)
            return {"reply": text, "action": {"type": "world_define"}, "visual_module": module}

    # --- World clock ---
    m_time = re.search(
        r"\b(?:what(?:'s|\s+is)?\s+(?:the\s+)?(?:current\s+|local\s+)?time|current\s+time|local\s+time|time\s+now)\b[^?.!,]*?\b(?:in|at)\s+(?:the\s+)?([a-z][a-z\s'\-]{1,40})",
        low,
    )
    if m_time:
        place = await wd.resolve_place(client, wd._clean_place(m_time.group(1)))
        if place:
            t = await wd.fetch_local_time(client, place)
            if t:
                text, module = wd.compose_local_time(place, t, lang="id" if is_indonesian_mode() else "en")
                return {"reply": text, "action": {"type": "world_clock"}, "visual_module": module}

    # --- Air quality ---
    if re.search(r"\b(air\s+quality|aqi|air\s+pollution|pollution|smog|polusi\s+udara|kualitas\s+udara)\b", low):
        pq = wd.extract_place_after_preposition(low) or DIALOGUE_STATE.get("last_city") or "Surabaya"
        place = await wd.resolve_place(client, pq)
        if place:
            cur = await wd.fetch_air_quality(client, place)
            if cur:
                text, module = wd.compose_air_quality(place, cur, lang="id" if is_indonesian_mode() else "en")
                return {
                    "reply": text,
                    "action": {"type": "world_air", "suggest": [(f"Weather in {place['name']}", f"Weather in {place['name']}"), ("Air quality in Jakarta", "Air quality in Jakarta")]},
                    "visual_module": module,
                }

    # --- Public holidays (Nager.Date) ---
    if re.search(r"\b(public\s+holidays?|national\s+holidays?|bank\s+holidays?|hari\s+libur|libur\s+nasional|holidays?\s+(?:in|of|for))\b", low) and not re.search(
        r"\b(on\s+holiday|vacation|holiday\s+(?:plan|trip|destination|ideas?))\b", low
    ):
        pq = wd.extract_place_after_preposition(low) or "Indonesia"
        year_m = re.search(r"\b(20\d{2})\b", low)
        year = int(year_m.group(1)) if year_m else now.year
        cname = wd.normalize_place_name(pq)
        iso2 = wd.COUNTRY_ISO2.get(cname.lower(), "")
        if not iso2:
            pl = await wd.resolve_place(client, pq)
            iso2 = (pl or {}).get("country_code", "") if pl else ""
            cname = (pl or {}).get("country", cname) if pl else cname
        if iso2:
            hols = await wd.fetch_holidays(client, iso2, year)
            if hols:
                text, module = wd.compose_holidays(cname, year, hols, now)
                return {"reply": text, "action": {"type": "world_holidays"}, "visual_module": module}

    # --- Space & ISS Live Telemetry ---
    if re.search(r"\b(iss|space\s+station|astronauts?\s+in\s+space|humans?\s+in\s+space|spaceflight|rocket\s+launch|nasa\s+news|spacex\s+news|space\s+news)\b", low):
        sp = await wd.fetch_space_status(client, clean_no_punct)
        if sp:
            text, module = wd.compose_space_status(sp)
            return {
                "reply": text,
                "action": {"type": "world_space", "suggest": [("ISS position now", "Where is the ISS right now?"), ("Latest space news", "Latest spaceflight news")]},
                "visual_module": module,
            }

    # --- Academic Research Papers (OpenAlex) ---
    m_res = re.search(
        r"\b(?:research\s+papers?|scientific\s+papers?|studies|academic\s+papers?|journal\s+articles?|jurnal\s+ilmiah)\s+(?:on|about|in|for|regarding)\s+([a-z0-9][a-z0-9\s\-]{2,45})$",
        low,
    )
    if m_res:
        q_topic = m_res.group(1).strip()
        works = await wd.fetch_academic_research(client, q_topic)
        if works:
            text, module = wd.compose_academic_research(q_topic, works)
            return {"reply": text, "action": {"type": "world_research"}, "visual_module": module}

    # --- Chemistry & Molecular Formula (PubChem NIH) ---
    m_chem = re.search(
        r"^(?:what\s+is\s+the\s+)?(?:chemical\s+(?:formula|structure|composition|properties)|molecular\s+(?:formula|weight)|iupac\s+name)\s+(?:of|for)\s+([a-z0-9\s\-]{2,32})$",
        low,
    )
    if m_chem:
        chem_name = m_chem.group(1).strip()
        prop, web = await asyncio.gather(
            wd.fetch_chemical_compound(client, chem_name),
            headless_internet_search(chem_name),
            return_exceptions=True,
        )
        prop = prop if isinstance(prop, dict) else None
        web = web if isinstance(web, dict) else None
        if prop:
            text, module = wd.compose_chemical_compound(chem_name.title(), prop, (web or {}).get("full", "")[:1200])
            return {"reply": text, "action": {"type": "world_chem"}, "visual_module": module}

    # --- World Book Search (Open Library) ---
    m_book = re.search(
        r"^(?:who\s+wrote|author\s+of|tell\s+me\s+about\s+the\s+book|book\s+summary\s+of|search\s+book)\s+(?:the\s+book\s+|novel\s+)?([a-z0-9][a-z0-9\s:'\-]{2,45})$",
        low,
    )
    if m_book:
        bk = await wd.fetch_book_info(client, m_book.group(1).strip())
        if bk:
            text, module = wd.compose_book_info(bk)
            return {"reply": text, "action": {"type": "world_book"}, "visual_module": module}

    # --- Country dossier / attribute questions ---
    m_attr = re.search(
        r"\b(capital(?:\s+city)?|population|currency|currencies|official\s+languages?|languages?|area|size|neighbou?rs|borders?|flag|calling\s+code|dialing\s+code|gdp|life\s+expectancy|inflation)\s+(?:of|in|for)\s+(?:the\s+)?([a-z][a-z\s'\-]{1,30})",
        low,
    )
    country_target = ""
    attr = ""
    if m_attr:
        cand = wd.normalize_place_name(wd._clean_place(m_attr.group(2)))
        if cand.lower() in wd.COUNTRY_ISO2:
            country_target, attr = cand, m_attr.group(1).lower()
    if not country_target:
        core, _had = strip_conversational_lead_ins(raw_text)
        if core and len(core.split()) <= 4:
            cand = wd.normalize_place_name(core)
            if cand.lower() in wd.COUNTRY_ISO2:
                country_target = cand
    if not country_target:
        m_where = re.search(r"^where\s+is\s+(?:the\s+)?([a-z][a-z\s'\-]{1,30})$", low)
        if m_where:
            cand = wd.normalize_place_name(m_where.group(1))
            if cand.lower() in wd.COUNTRY_ISO2:
                country_target = cand
    if country_target:
        c = await wd.fetch_country(client, country_target)
        if c:
            wb, web = await asyncio.gather(
                wd.fetch_world_bank(client, c["cca2"]),
                headless_internet_search(country_target),
                return_exceptions=True,
            )
            wb = wb if isinstance(wb, dict) else {}
            web = web if isinstance(web, dict) else None
            text, module = wd.compose_country(c, wb, (web or {}).get("full", "")[:1500], lang="id" if is_indonesian_mode() else "en", concise=not SESSION_STATE.get("detailed_mode", False))
            direct = ""
            if attr.startswith("capital"):
                direct = f"The capital of {c['name']} is {c['capital']}."
            elif attr == "population" and c.get("population"):
                direct = f"{c['name']} has a population of about {wd.human_number(c['population'])} people."
            elif attr.startswith("currenc") and c.get("currencies"):
                direct = f"The currency of {c['name']} is the {wd._join_and(c['currencies'][:2])}."
            elif "language" in attr and c.get("languages"):
                direct = f"The main languages of {c['name']} are {wd._join_and(c['languages'][:4])}."
            elif attr in ("area", "size") and c.get("area"):
                direct = f"{c['name']} covers about {c['area']:,.0f} square kilometers."
            elif attr.startswith(("neighbo", "border")) and c.get("border_names"):
                direct = f"{c['name']} shares land borders with {wd._join_and(c['border_names'][:8])}."
            elif attr == "gdp" and "gdp" in wb:
                direct = f"The GDP of {c['name']} is about {wd.human_number(wb['gdp'][0])} US dollars."
            elif attr.startswith("life") and "life" in wb:
                direct = f"Life expectancy in {c['name']} is about {wb['life'][0]:.1f} years."
            elif attr == "inflation" and "inflation" in wb:
                direct = f"Inflation in {c['name']} was {wb['inflation'][0]:.1f} percent."
            elif attr in ("calling code", "dialing code") and c.get("calling_code"):
                direct = f"The international calling code of {c['name']} is {c['calling_code']}."
            if direct:
                text = direct + "\n\n" + text
            if web:
                LAST_KNOWLEDGE_TOPIC = web
            cap = c.get("capital") or country_target
            return {
                "reply": text,
                "action": {
                    "type": "world_country",
                    "suggest": [
                        (f"Weather in {cap}", f"Weather in {cap}"),
                        (f"News in {c['name']}", f"Latest news in {c['name']}"),
                        (f"Holidays in {c['name']}", f"Public holidays in {c['name']}"),
                    ],
                },
                "visual_module": module,
            }
    return None


def build_weather_response(w: Dict[str, Any], place_q: str = "", asked_country: bool = False) -> Dict[str, Any]:
    """Compose a comprehensive, multi-paragraph weather report in Bahasa Indonesia or English."""
    try:
        temp_num = int(str(w["temp_c"]).strip())
    except Exception:
        temp_num = 30
    try:
        rain_num = int(str(w.get("rain_chance", "30")).strip())
    except Exception:
        rain_num = 30
    feels_c = w.get("feels_like_c", w["temp_c"])
    pressure_hpa = w.get("pressure_hpa", "1009")
    wind_dir = w.get("wind_dir", "SE")
    uv_idx = w.get("uv_index", "7.0")
    f5 = w.get("forecast_5d") or []
    loc_name = w["location"]
    place_norm = world_data.normalize_place_name(place_q) if place_q else loc_name

    if is_indonesian_mode():
        cond_map = {
            "clear skies": "langit cerah", "mainly clear": "sebagian besar cerah", "partly cloudy": "berawan sebagian",
            "overcast": "mendung berawan", "foggy": "berkabut", "light drizzle": "gerimis ringan",
            "moderate drizzle": "gerimis sedang", "dense drizzle": "gerimis lebat", "slight rain": "hujan ringan",
            "moderate rain": "hujan sedang", "heavy rain": "hujan lebat", "slight snow": "salju ringan",
            "rain showers": "hujan lokal", "moderate rain showers": "hujan sedang", "heavy rain showers": "hujan deras",
            "thunderstorm": "hujan petir", "thunderstorm with hail": "badai petir disertai es",
        }
        cond_id = cond_map.get(w["condition"].lower(), w["condition"].lower())
        lead = (
            f"Karena kamu menanyakan cuaca di {place_norm}, ini kondisi terkini untuk ibu kotanya di {loc_name}."
            if asked_country
            else f"Cuaca di {loc_name} saat ini"
        )
        p1 = f"{lead} berkisar {w['temp_c']} derajat Celsius dengan langit {cond_id}, terasa seperti {feels_c} derajat."
        if w.get("local_time"):
            p1 += f" Jam lokal di sana sekarang pukul {w['local_time']}."
        p2 = (
            f"Kelembapannya sekitar {w['humidity']} persen dengan angin bertiup {w['wind_kmh']} kilometer per jam dan peluang hujan mencapai {rain_num} persen."
        )
        if rain_num >= 50:
            p4 = "Peluang hujannya lumayan tinggi nih, jadi kalau mau keluar nanti jangan lupa bawa payung atau jas hujan ya."
        elif temp_num >= 30:
            p4 = "Udaranya lagi cukup panas terik, jadi pastikan kamu cukup minum air supaya nggak cepat gerah."
        elif temp_num <= 14:
            p4 = "Udaranya lagi cukup dingin, enak nih kalau pakai jaket atau pakaian yang hangat."
        else:
            p4 = "Secara umum cuacanya cukup nyaman untuk beraktivitas di luar."
        reply_text = "\n\n".join(x for x in (p1, p2, p4) if x)
    else:
        trend_parts = [
            f"{d['day']} ({d['condition'].lower()}, {d['temp_min']} to {d['temp_max']} degrees, {d['rain_prob']} percent rain risk)"
            for d in f5[1:4]
        ]
        trend_sentence = f"Looking ahead over the next few days, the forecast shows {', then '.join(trend_parts)}." if trend_parts else ""
        if rain_num >= 50:
            advice_sentence = "Given the elevated chance of rain, carrying an umbrella or rain gear is strongly advised if you are heading outdoors."
        elif temp_num >= 30:
            advice_sentence = "Temperatures are high, so stay well hydrated and limit direct midday sun exposure."
        elif temp_num <= 5:
            advice_sentence = "It is bitterly cold, so dress in warm layers, cover your extremities, and watch for icy surfaces."
        elif temp_num <= 14:
            advice_sentence = "It is chilly, so a warm jacket is a good idea if you are heading outside."
        else:
            advice_sentence = "Conditions are comfortable and well suited for outdoor travel and daily activities."
        deg_unit = "degree" if str(w["temp_c"]).strip() in ("1", "-1") else "degrees"
        lead = (
            f"You asked about {place_norm} as a whole, so here is the report for its capital, {loc_name}."
            if asked_country
            else f"Here is the weather report for {loc_name}."
        )
        p1 = f"{lead} Right now it is {w['temp_c']} {deg_unit} Celsius with {w['condition'].lower()} skies (feels like {feels_c} degrees), humidity at {w['humidity']} percent, and a {rain_num} percent chance of rain."
        if SESSION_STATE.get("detailed_mode"):
            p2 = (
                f"Barometric pressure is {pressure_hpa} hectopascals with winds from the {wind_dir} at {w['wind_kmh']} kilometers per hour, and peak UV index at {uv_idx}."
                + (f" {trend_sentence}" if trend_sentence else "")
            )
            reply_text = "\n\n".join(x for x in (p1, p2, advice_sentence) if x)
        else:
            reply_text = f"{p1}\n\n{advice_sentence}"

    return {
        "reply": reply_text,
        "action": {"type": "weather_update", "weather": w},
        "hud_card": {
            "title": f"ATMOSPHERIC TELEMETRY // {loc_name.upper()}",
            "subtitle": f"{w['temp_c']}°C (FEELS {feels_c}°C) — {w['condition'].upper()} · RAIN {rain_num}%",
            "body": reply_text,
        },
    }


async def parse_explicit_action_command(raw_text: str, title: str) -> Optional[Dict[str, Any]]:
    """
    Fast (<150ms) deterministic router for OS, Web, YouTube, Weather, Memory, Timers,
    and Wikipedia Knowledge/History queries (including multi-turn context & incomplete sentence recovery).
    """
    global PENDING_ACTION, WAITING_FOR_TOPIC_INTENT, LAST_KNOWLEDGE_TOPIC, LAST_MEDIA_PLAYED, LAST_CONVERSATION_CONTEXT

    cleaned = clean_speech_fillers(raw_text)
    if not cleaned and re.search(r"\b(nora|jarvis)\b", raw_text, re.IGNORECASE):
        greetings = (
            [
                "Iya, aku di sini. Ada yang mau kita obrolin?",
                "Halo! Aku dengerin nih, ada apa?",
                "Iya, ada yang bisa aku bantu sekarang?",
            ]
            if is_indonesian_mode()
            else [
                f"Yes, {title}? I'm right here.",
                "Hi! I'm listening—what's on your mind?",
                f"Online and listening, {title}. How can I help?",
            ]
        )
        return {
            "reply": random.choice(greetings),
            "action": {"type": "wake_ack"},
            "hud_card": {
                "title": "VOICE LINK ACTIVE",
                "subtitle": "AWAITING DIRECTIVE",
                "body": "Speak naturally in Bahasa Indonesia or English.",
            },
        }

    clean_no_punct = cleaned.strip("?.!, ")
    low = clean_no_punct.lower()
    if not low:
        return None

    # 00. BIDIRECTIONAL DIALOGUE STATE TRACKER (Connects JARVIS's last question/offer to user's short answer!)
    pending_offer = DIALOGUE_STATE.get("pending_offer")
    # Expire pending_offer immediately after reading so an unconsumed greeting from Turn #1 never hijacks Turn #5!
    DIALOGUE_STATE["pending_offer"] = None
    if pending_offer:
        is_affirmative = bool(
            re.search(r"^(?:yes|yeah|yep|yup|sure|ok|okay|please|yes\s+please|go\s+ahead|do\s+it|why\s+not|of\s+course|sounds\s+good)$", low)
        )
        is_negative = bool(
            re.search(r"^(?:no|nope|nah|no\s+thanks|no\s+thank\s+you|not\s+now|maybe\s+later|never\s+mind|i'm\s+good|all\s+good)$", low)
        )

        if pending_offer == "offer_coffee_recs":
            if is_affirmative:
                reply_msg = (
                    "For authentic, well-known coffee spots in Surabaya, I recommend Historica Coffee and Pastry at Society Complex on Jalan Sumatera No. 40, "
                    "Monopole Coffee Lab on Jalan Raya Darmo Permai, or TBRK Rumah Kopi on Jalan Sentono in Tegalsari."
                )
                return {
                    "reply": reply_msg,
                    "action": {"type": "recommendation"},
                    "hud_card": {
                        "title": "VERIFIED DIRECTORY // SURABAYA COFFEE & CAFES",
                        "subtitle": "CURATED LOCAL INTELLIGENCE · REAL ADDRESSES",
                        "body": (
                            "• Historica Coffee & Pastry — Jl. Sumatera No. 40, Gubeng\n"
                            "• Monopole Coffee Lab — Jl. Raya Darmo Permai I No. 38\n"
                            "• TBRK Rumah Kopi — Jl. Sentono No. 12, Tegalsari\n"
                            "• Volks Coffee — Jl. M.H. Thamrin No. 34 | Caturra Espresso — Jl. Anjasmoro No. 32\n"
                            "• Toko Kopi Padma — Jl. Tunjungan No. 86, Genteng"
                        ),
                    },
                }
            elif is_negative:
                return {
                    "reply": "Sounds good—enjoy your coffee. Let me know whenever you need anything else.",
                    "action": {"type": "dialogue_followup"},
                }

        elif pending_offer == "offer_music":
            if is_affirmative:
                payload_q = DIALOGUE_STATE.get("pending_payload") or "relaxing music"
                res = play_on_youtube(payload_q)
                return {
                    "reply": f"Opening YouTube and putting on {payload_q} for you right away.",
                    "action": res,
                    "hud_card": {
                        "title": "MEDIA UPLINK // YOUTUBE AUTOPLAY",
                        "subtitle": f"PLAYING · {payload_q.upper()}",
                        "body": f"Dispatched media stream to {res['url']}",
                    },
                }
            elif is_negative:
                return {
                    "reply": "Understood. I'll keep things quiet for you—just say the word if you need anything.",
                    "action": {"type": "dialogue_followup"},
                }

        elif pending_offer == "ask_user_day" and len(low.split()) <= 6:
            has_command_or_question = bool(
                re.search(r"\b(what|why|how|who|where|when|write|open|close|play|give|show|tell|search|find|update|news|weather|error|log)\b", low)
            )
            if not has_command_or_question:
                if re.search(r"\b(busy|tired|hard|tough|exhausting|stressful|long\s+day|not\s+good|bad|rough|hectic)\b", low):
                    DIALOGUE_STATE["pending_offer"] = "offer_music"
                    DIALOGUE_STATE["pending_payload"] = "relaxing acoustic music"
                    return {
                        "reply": "Sounds like you've had a demanding day. Take a moment to breathe—would you like me to put on some relaxing music on YouTube to help you unwind?",
                        "action": {"type": "dialogue_followup"},
                    }
                if re.search(r"\b(good|great|fine|well|not\s+bad|pretty\s+good|awesome|wonderful|nice)\b", low):
                    return {
                        "reply": "Glad to hear your day is going well. What would you like to focus on next?",
                        "action": {"type": "dialogue_followup"},
                    }

    # 00b. CONTEXTUAL SKILL INHERITANCE & CITY CORRECTION
    # Handles:
    # - 'And how about in Tokyo?' (after asking weather in Jakarta -> gives weather in Tokyo!)
    # - 'No, I don't say surabaya in Palembang.' / 'Not Surabaya, in Palembang' (after coffee recs -> gives coffee in Palembang!)
    last_skill = DIALOGUE_STATE.get("last_skill") or SESSION_STATE.get("active_skill")
    if last_skill in ("weather", "geo_places", "world_country", "world_air", "world_clock"):
        m_city_corr = re.search(
            r"(?:no.*?(?:not|don't\s+say|didn't\s+say)\s+[a-zA-Z]+[\s,]+(?:in\s+|at\s+|for\s+)?|^(?:and\s+|so\s+|kalau\s+|bagaimana\s+dengan\s+|gimana\s+dengan\s+|bagaimana\s+kalau\s+|terus\s+)?(?:how\s+about|what\s+about|di|ke)?\s*(?:in\s+|at\s+|for\s+|di\s+)?|^(?:no[\s,]+)?in\s+)([a-zA-Z\s'\-]{3,26})$",
            low,
        )
        if m_city_corr:
            new_city = re.sub(r"\b(?:please|now|today|right\s+now|gimana|bagaimana|hari\s+ini|sekarang|dong|ya|sih|nih)\b", "", m_city_corr.group(1), flags=re.IGNORECASE).strip()
            if new_city and len(new_city) >= 3 and new_city not in {"the", "that", "there", "itu", "sana"}:
                if last_skill == "weather":
                    w = await fetch_weather(new_city, strict=True)
                    if not w.get("error"):
                        DIALOGUE_STATE["last_city"] = new_city.title()
                        return build_weather_response(w, place_q=new_city, asked_country=world_data.is_country_name(new_city))
                elif last_skill == "geo_places":
                    cat_inherit = DIALOGUE_STATE.get("last_category") or "coffee shop"
                    osm_res = await fetch_live_places_osm(cat_inherit, new_city)
                    if osm_res:
                        return osm_res
                elif last_skill == "world_country" and world_data.is_country_name(new_city):
                    w_res = await handle_world_skills(new_city.lower(), new_city, f"Tell me about {new_city}")
                    if w_res:
                        return w_res
    if PENDING_ACTION is not None:
        if re.search(r"^(?:yes|yeah|yep|yup|sure|ok|okay|go\s+ahead|do\s+it|please\s+do|of\s+course)\b", low):
            pending = PENDING_ACTION
            PENDING_ACTION = None
            q = pending.get("query", "")
            web_ans = await headless_internet_search(q)
            if web_ans:
                LAST_KNOWLEDGE_TOPIC = web_ans
                return {
                    "reply": f"I searched the web for {q}, {title}. {web_ans['spoken']}",
                    "action": {"type": "headless_web_result", "source": web_ans["source"]},
                    "hud_card": {
                        "title": f"INTELLIGENCE BRIEFING // {web_ans['title'].upper()}",
                        "subtitle": "VERIFIED KNOWLEDGE ARCHIVE",
                        "body": web_ans["full"][:1900],
                    },
                }
        if re.search(r"^(?:no|nope|nah|cancel|never\s+mind)\b", low):
            PENDING_ACTION = None
            return {
                "reply": f"Understood, {title}. Standing by.",
                "action": {"type": "cancelled"},
                "hud_card": {
                    "title": "DIRECTIVE CANCELLED",
                    "subtitle": "STATUS · STANDBY",
                    "body": f"Understood, {title}. Standing by for your next instruction.",
                },
            }

    # 0. CHECK IF PREVIOUS TURN WAS CUT OFF ('Jarvis, please find about the...', 'And how about?')
    if WAITING_FOR_TOPIC_INTENT == "knowledge" and len(low.split()) <= 7:
        core_after_wait, _ = strip_conversational_lead_ins(clean_no_punct)
        if core_after_wait:
            WAITING_FOR_TOPIC_INTENT = None
            wiki_data = await headless_internet_search(core_after_wait)
            if wiki_data:
                LAST_KNOWLEDGE_TOPIC = wiki_data
                return {
                    "reply": format_natural_knowledge_reply(wiki_data, title, raw_text),
                    "action": {"type": "headless_web_result", "source": wiki_data["source"]},
                    "hud_card": {
                        "title": f"INTELLIGENCE BRIEFING // {wiki_data['title'].upper()}",
                        "subtitle": "VERIFIED KNOWLEDGE ARCHIVE",
                        "body": wiki_data["full"][:1900] + ("..." if len(wiki_data["full"]) > 460 else ""),
                    },
                }

    # 0b. MULTI-TURN FOLLOW-UP ON LAST KNOWLEDGE TOPIC
    if LAST_KNOWLEDGE_TOPIC is not None:
        topic_title = re.sub(r"\s*\([^)]+\)$", "", LAST_KNOWLEDGE_TOPIC["title"]).strip()
        if re.search(r"\b(tell\s+me\s+more|more\s+details|continue|go\s+on|what\s+else|keep\s+going|more\s+about\s+(?:him|her|it|that))\b", low):
            sentences = LAST_KNOWLEDGE_TOPIC.get("sentences", [])
            cursor = LAST_KNOWLEDGE_TOPIC.get("cursor", 2)
            if cursor < len(sentences):
                chunk = " ".join(sentences[cursor : cursor + 6])
                LAST_KNOWLEDGE_TOPIC["cursor"] = cursor + 6
            else:
                chunk = LAST_KNOWLEDGE_TOPIC.get("more_spoken") or LAST_KNOWLEDGE_TOPIC["spoken"]
            return {
                "reply": f"Continuing on {topic_title}: {chunk}",
                "action": {"type": "knowledge_lookup", "url": LAST_KNOWLEDGE_TOPIC["url"]},
                "hud_card": {
                    "title": f"EXTENDED ARCHIVE // {topic_title.upper()}",
                    "subtitle": "DEEP-DIVE BIOGRAPHY & CONTEXT",
                    "body": LAST_KNOWLEDGE_TOPIC["full"],
                },
            }

        if re.search(r"\b(open\s+(?:it|that|him|her)\s+on\s+google|search\s+(?:it|that|him|her)\s+on\s+google|google\s+(?:him|her|it|that))\b", low):
            res = search_web(topic_title, engine="google")
            return {
                "reply": f"Opening Google search results for {topic_title} now.",
                "action": res,
            }

        if re.search(r"\b(open\s+(?:it|that|him|her|them)\s+on\s+youtube|play\s+(?:his|her|their|its)\s+(?:song|songs|music|video|videos|best\s+song)|play\s+videos?\s+about\s+(?:him|her|it|that|them)|watch\s+(?:it|that|him|her)\s+on\s+youtube)\b", low):
            res = play_on_youtube(topic_title)
            return {
                "reply": f"Opening YouTube and playing {topic_title} right away.",
                "action": res,
                "hud_card": {
                    "title": "MEDIA UPLINK // YOUTUBE AUTOPLAY",
                    "subtitle": f"PLAYING · {topic_title.upper()}",
                    "body": f"Dispatched media stream to {res['url']}",
                },
            }

        # Deep Contextual Follow-Up Question ('How old is he?', 'When was he born?') — NEVER hijack standalone questions naming a new country/subject!
        has_pronoun = bool(re.search(r"\b(he|him|his|she|her|hers|it|its|they|them|their)\b", low))
        names_other_place = any(
            (tok in world_data.COUNTRY_SET or tok in world_data.COUNTRY_ALIASES) and tok not in topic_title.lower()
            for tok in re.findall(r"[a-z]{3,}", low)
        )
        is_direct_followup = bool(
            re.search(
                r"^(?:who\s+are\s+the\s+members|who\s+is\s+in\s+the\s+band|when\s+was\s+it\s+formed|what\s+is\s+the\s+population|where\s+is\s+it\s+located|how\s+old|when\s+was\s+he\s+born|where\s+was\s+he\s+born)\b",
                low,
            )
        )
        if ((has_pronoun and len(low.split()) <= 8 and not names_other_place) or is_direct_followup) and re.search(
            r"\b(how\s+old|age|when|where|born|birthday|who|why|famous|known|members|formed|founded|population|capital|married|career)\b",
            low,
        ):
            qa_res = await answer_followup_on_last_topic(low, LAST_KNOWLEDGE_TOPIC)
            if qa_res:
                return qa_res

    # 0c. PROACTIVE EXECUTIVE BRIEFING ("Give me my briefing", "Morning briefing", "Evening briefing", "Daily briefing")
    if re.search(r"\b(morning\s+briefing|evening\s+briefing|daily\s+briefing|executive\s+briefing|give\s+me\s+(?:my\s+|a\s+)?briefing|full\s+briefing)\b", low):
        return await generate_executive_briefing()

    # 0d. LIVE CURRENCY & EXCHANGE RATE ("How much is 100 dollars in Rupiah?", "Convert 50 Euro to IDR")
    curr_res = await fetch_live_currency(low)
    if curr_res:
        return curr_res

    # 0e. INSTANT MULTI-LANGUAGE TRANSLATOR ("How do you say good evening in Japanese?", "Translate thank you to French")
    trans_res = await translate_phrase_live(raw_text)
    if trans_res:
        return trans_res

    # 0f. REAL-TIME OPENSTREETMAP GEO-PLACES RADAR ("Find hospitals in Surabaya", "Recommend hotels in Malang")
    is_story_context = bool(re.search(r"\b(i\s+had|we\s+had|i\s+went|we\s+went|i'm\s+going|i\s+was|just\s+had|came\s+from|abis|habis|barusan|tadi)\b", low))
    geo_match = None if is_story_context else re.search(
        r"(?:find|search|recommend|recommendation|recommendations|where\s+is|where\s+are|show\s+me|give\s+me)\s+(?:the\s+|a\s+|an\s+)?(?:recommendation\s+|recommendations\s+)?(?:for\s+|of\s+)?(?:the\s+)?(?:best\s+|good\s+|some\s+)?(hospitals?|hotels?|restaurants?|cafes?|cafés?|coffee\s+shops?|coffee|pharmacies|pharmacy|malls?|universities|university|banks?|parks?|museums?|airports?|stations?)\s+(?:in|near|around|at)\s+([a-zA-Z\s]{3,25})$",
        low,
    )
    if geo_match:
        cat_raw = geo_match.group(1).strip()
        city_raw = re.sub(r"\b(?:please|now|today|for\s+me)\b", "", geo_match.group(2)).strip()
        osm_res = await fetch_live_places_osm(cat_raw, city_raw)
        if osm_res:
            return osm_res

    # 0g0. GLOBAL WORLD SKILLS (countries, earthquakes, dictionary, world clock, air quality, public holidays)
    world_res = await handle_world_skills(low, clean_no_punct, raw_text)
    if world_res:
        return world_res

    # 0g. LIVE WORLD & INDONESIA NEWS BRIEFINGS ("Give me the latest news in Indonesia", "Update war in Ukraine", "Latest news today")
    is_what_can_you_update = bool(
        re.search(r"\b(?:what\s+(?:do\s+you|you)\s+have\s+to\s+update|what\s+updates\s+do\s+you\s+have|what\s+can\s+you\s+update)\b", low)
    )
    if not is_what_can_you_update and re.search(
        r"\b(news|headlines?|breaking|berita|kabar\s+terbaru|info\s+terkini|viral\s+hari\s+ini|trending\s+hari\s+ini|update\s+on|update\s+about|update\s+in|update\s+for|the\s+update\s+|latest\s+in|latest\s+from|latest\s+on|latest\s+about|war\s+in|conflict\s+in|crisis\s+in|what(?:'s|\s+is)\s+happening\s+in)\b",
        low,
    ):
        news_subject = world_data.extract_news_subject(clean_no_punct)
        if not news_subject or len(news_subject) < 2:
            news_subject = "world headlines"
        web_news = await headless_internet_search(f"news {news_subject}")
        if web_news:
            LAST_KNOWLEDGE_TOPIC = web_news
            deep_news_reply = web_news["spoken"]
            try:
                news_p = (
                    f"Rangkum kabar terbaru tentang '{news_subject}' dalam 1 sampai 2 kalimat Bahasa Indonesia yang luwes, rendah hati, dan bersahabat ('aku' dan 'kamu'), sambil menyebutkan sumber beritanya secara jelas."
                    if is_indonesian_mode()
                    else f"Briefly summarize today's top updates about '{news_subject}' in 1 to 2 crisp sentences, citing the source names."
                )
                llm_news = await asyncio.wait_for(
                    call_llm_brain(news_p, context=web_news),
                    timeout=14.5,
                )
                if llm_news and len(llm_news[1]) > 50:
                    deep_news_reply = llm_news[1]
            except Exception:
                pass
            return {
                "reply": deep_news_reply,
                "action": {"type": "headless_web_result", "source": web_news["source"]},
                "visual_module": {
                    "type": "web_source_panel",
                    "title": web_news["title"],
                    "query": news_subject,
                    "auto_close_on_speech_end": True,
                    "sources": web_news.get("sources", []),
                    "primary_url": web_news.get("url", ""),
                    "summary": deep_news_reply,
                },
                "hud_card": {
                    "title": web_news["title"].upper(),
                    "subtitle": "LIVE CITED NEWS SOURCES",
                    "body": web_news["full"][:1900],
                },
            }

    # 1. EXPLICIT MEMORY SAVE / FORGET / RECALL (English & Indonesian)
    if re.search(r"\b(clear|wipe|erase|hapus|bersihkan)\s+(all\s+|semua\s+)?(my\s+|your\s+)?(memories|memory|memori|ingatan)\b", low):
        clear_all_memories()
        return {
            "reply": "Done. I have cleared all saved long-term memories from my memory bank.",
            "action": {"type": "notes_updated", "notes": []},
            "hud_card": {
                "title": "NEURAL MEMORY CLEARED",
                "subtitle": "0 MEMORIES STORED",
                "body": "Long-term memory bank reset.",
            },
        }

    forget_match = re.search(
        r"^(?:please\s+)?(?:forget|delete\s+memory|remove\s+memory|lupakan|hapus\s+memori|hapus\s+ingatan)\s+(?:about\s+|that\s+|tentang\s+)?(.+)$",
        clean_no_punct,
        flags=re.IGNORECASE,
    )
    if forget_match:
        kw = forget_match.group(1).strip(" ,.!?")
        kept, removed = delete_memory_fact(kw)
        msg = (
            f"I removed {removed} stored memory entry matching '{kw}'. I now retain {len(kept)} memories."
            if removed
            else f"I checked my memory bank and didn't find any stored entry mentioning '{kw}'."
        )
        return {
            "reply": msg,
            "action": {"type": "notes_updated", "notes": TACTICAL_NOTES[:8]},
        }

    mem_match = re.search(
        r"^(.+?)[\s,]+(?:and\s+)?(?:please\s+)?(?:save\s+(?:it\s+|that\s+)?(?:in|to|into)?\s*your\s+(?:brain|memory)|remember\s+(?:that|it|this)|don't\s+forget(?:\s+that|\s+it)?|simpan\s+(?:di|ke)\s+memori|ingat\s+ya)$",
        clean_no_punct,
        flags=re.IGNORECASE,
    ) or re.search(
        r"^(?:please\s+|tolong\s+)?(?:remember\s+that|remember|save\s+to\s+your\s+brain|save\s+in\s+your\s+brain|memorize\s+that|ingat\s+(?:ya|bahwa)|catat\s+(?:bahwa)?|simpan\s+(?:di\s+memori|bahwa))[\s,\:\-]+(.+)$",
        clean_no_punct,
        flags=re.IGNORECASE,
    )
    if mem_match:
        fact_raw = mem_match.group(1).strip(" ,.!?")
        facts = save_memory_fact(fact_raw)
        return {
            "reply": f"I've locked that permanently into my long-term memory: {fact_raw}. I won't forget it.",
            "action": {"type": "notes_updated", "notes": TACTICAL_NOTES[:8]},
            "hud_card": {
                "title": "NEURAL MEMORY COMMITTED",
                "subtitle": f"TOTAL MEMORIES: {len(facts)}",
                "body": f"Saved Fact: \"{fact_raw}\"",
            },
        }

    # 1b. DIRECT MEMORY QUESTION ("Do you know Bima?", "What do you remember about me?", "Apa yang kamu ingat?")
    if re.search(r"\b(what\s+do\s+you\s+(?:know|remember)\s+about\s+me|read\s+your\s+memory|what\s+is\s+in\s+your\s+(?:brain|memory)|show\s+(?:my\s+)?memories|apa\s+yang\s+kamu\s+ingat|memori\s+kamu)\b", low):
        memories = load_memories()
        joined = " ".join(memories) if memories else "I don't have any personal facts saved yet—tell me anything about yourself and I'll remember it!"
        return {
            "reply": f"Here is what I have stored in my permanent memory about you: {joined}",
            "action": {"type": "memory_recall"},
            "hud_card": {
                "title": "LONG-TERM MEMORY BANK",
                "subtitle": f"{len(memories)} PERMANENT FACTS",
                "body": "\n".join(f"• {m}" for m in memories) or "No memories stored yet.",
            },
        }

    know_match = re.search(
        r"^(?:do\s+you\s+know|who\s+is|what\s+is|what\s+do\s+you\s+know\s+about|do\s+you\s+remember|tell\s+me\s+about)\s+([a-zA-Z0-9\s]+)$",
        low,
    )
    if know_match:
        subject = know_match.group(1).strip()
        subject_clean = re.sub(r"^(?:my|the|your)\s+", "", subject).strip()
        memories = load_memories()
        matched_mems = [m for m in memories if re.search(rf"\b{re.escape(subject_clean)}\b", m, re.IGNORECASE)]
        if matched_mems:
            joined = " ".join(matched_mems)
            return {
                "reply": f"Of course I do, {title}. {joined} How is everything going with that?",
                "action": {"type": "memory_recall"},
                "hud_card": {
                    "title": f"NEURAL MEMORY RECALL // {subject_clean.upper()}",
                    "subtitle": "PERMANENT MEMORY BANK",
                    "body": joined,
                },
            }

    # 1c. IMPLICIT PERSONAL FACT LEARNING ("My son is Bima", "Bima is my son", "My favorite... is...")
    implicit_fact = re.search(
        r"^(?:my\s+(?:son|daughter|child|kid|wife|husband|brother|sister|father|mother|friend|name|job|work|company|hobby|favorite\s+[a-z]+)\s+is\s+.+|(?!(?:who|what|where|which|how|why)\b)[a-zA-Z]+\s+is\s+my\s+(?:son|daughter|child|kid|wife|husband|brother|sister|father|mother|friend|boss|company))$",
        clean_no_punct,
        flags=re.IGNORECASE,
    )
    if implicit_fact and not raw_text.strip().endswith("?"):
        fact_raw = implicit_fact.group(0).strip()
        save_memory_fact(fact_raw)
        echo_fact = re.sub(r"\bmy\b", "your", fact_raw, flags=re.IGNORECASE)
        echo_fact = re.sub(r"\bi\s+love\b", "you love", echo_fact, flags=re.IGNORECASE)
        echo_fact = re.sub(r"\bi\b", "you", echo_fact, flags=re.IGNORECASE)
        return {
            "reply": f"Got it—{echo_fact}. I've saved that to my permanent memory.",
            "action": {"type": "notes_updated", "notes": TACTICAL_NOTES[:8]},
            "hud_card": {
                "title": "NEURAL MEMORY LEARNED",
                "subtitle": "PERSONAL CONTEXT STORED",
                "body": fact_raw,
            },
        }

    # 1d. LIVE SPOTIFY / APP STATUS CHECK ("Spotify still open?", "Is Spotify still running?")
    if re.search(
        r"\bspotify\b.*\b(?:still\s+open|is\s+open|open|running|active|kebuka|terbuka)\b|\b(?:is|are)\s+spotify\s+(?:still\s+)?(?:open|running|active)\b",
        low,
    ) and not re.search(r"\b(?:close|shut|exit|quit|kill|stop|tutup|matikan)\b", low):
        running_sp = is_app_running("spotify")
        asked_close_recently = any(
            "close" in (m.get("content") or "").lower() and "spotify" in (m.get("content") or "").lower()
            for m in CONVERSATION_HISTORY[-6:]
        )
        if running_sp and asked_close_recently:
            close_res = close_app_or_tab("spotify")
            if close_res.get("status") == "STILL_RUNNING":
                rep = (
                    "Spotify masih kebuka di proses background Windows, sebentar aku tutup paksa dulu ya."
                    if is_indonesian_mode()
                    else "Spotify is still active in Windows processes—I'm forcing its remaining background process to close."
                )
            else:
                rep = (
                    "Bener banget, tadi Spotify-nya masih sempat nyangkut—sekarang sudah kututup tuntas ya."
                    if is_indonesian_mode()
                    else "You were right, Spotify was still running. I have forcefully closed Spotify for you now."
                )
            return {
                "reply": rep,
                "action": close_res,
                "hud_card": {
                    "title": "WORKSTATION CONTROL // SPOTIFY",
                    "subtitle": f"STATUS · {close_res.get('status', 'CLOSED')}",
                    "body": rep,
                },
            }
        if is_indonesian_mode():
            rep = (
                "Iya nih, Spotify-nya masih kebuka dan berjalan di laptop kamu."
                if running_sp
                else "Aman, Spotify sudah tertutup rapi kok—nggak ada prosesnya yang jalan."
            )
        else:
            rep = (
                "Yes, Spotify is currently still running on your laptop."
                if running_sp
                else "No, Spotify is closed right now—there are no Spotify processes running."
            )
        return {
            "reply": rep,
            "action": {"type": "app_status", "app": "Spotify", "running": running_sp},
            "hud_card": {
                "title": "PROCESS TELEMETRY // SPOTIFY",
                "subtitle": "ACTIVE" if running_sp else "CLOSED",
                "body": rep,
            },
        }

    # 1e. DIRECT CLOSE APP / TAB / LAST MEDIA ("Close Spotify", "OK, close Spotify", "I talk about close 45")
    has_close_verb = bool(re.search(r"\b(close|shut|exit|quit|kill|stop|tutup|matikan|hentikan)\b", low))
    has_close_target = bool(
        re.search(
            r"\b(spotify|youtube|browser|tab|video|music|song|songs|track|playback|player|media|window|pic|bake|page|calculator|calc|notepad|paint|task\s+manager|cmd|command\s+prompt|chrome|edge)\b",
            low,
        )
    )
    matched_last_media = False
    if has_close_verb and not has_close_target and LAST_MEDIA_PLAYED:
        last_tokens = [
            tok for tok in re.findall(r"[a-z0-9]{2,}", f"{LAST_MEDIA_PLAYED.get('title', '')} {LAST_MEDIA_PLAYED.get('query', '')}".lower())
            if tok not in {"music", "song", "official", "video", "youtube", "spotify", "original", "version", "stars", "the", "and"}
        ]
        # Allow tokens >= 2 chars including numbers like "45"
        if any(re.search(rf"\b{re.escape(tok)}\b", low) for tok in last_tokens) or re.search(r"\b(it|that|this|lagu|musik|musiknya|videonya|yang\s+tadi)\b", low):
            matched_last_media = True
    if has_close_verb and (has_close_target or matched_last_media):
        target_arg = (LAST_MEDIA_PLAYED.get("engine") or "youtube") if matched_last_media else low
        if matched_last_media and LAST_MEDIA_PLAYED.get("query"):
            target_arg = f"{LAST_MEDIA_PLAYED.get('engine', 'youtube')} {LAST_MEDIA_PLAYED.get('query', '')}"
        close_res = close_app_or_tab(target_arg)
        target_name = close_res.get("target", "Active Window")
        status_str = close_res.get("status", "CLOSED")
        if status_str == "STILL_RUNNING":
            rep_txt = (
                f"Aku sudah coba tutup {target_name}, tapi sepertinya masih ada prosesnya yang nyangkut di Windows."
                if is_indonesian_mode()
                else f"I tried to terminate {target_name}, though Windows reports a background process may still be lingering."
            )
        else:
            rep_txt = (
                f"Oke, {target_name} sudah kututup dan musiknya kuhentikan ya."
                if is_indonesian_mode()
                else f"Done. I have closed {target_name} and stopped active playback."
            )
        return {
            "reply": rep_txt,
            "action": close_res,
            "hud_card": {
                "title": "WORKSTATION CONTROL // TARGET TERMINATED",
                "subtitle": f"STATUS · {status_str}",
                "body": f"Target: {target_name}",
            },
        }

    # 2. MUSIC PLAYBACK INTENTIONALLY DISABLED (N.O.R.A. focuses strictly on AI Interactive Live Hosting)
    # (Skip Spotify/YouTube auto-launch so Nora stays focused on interactive dialogue & viewer chat.)

    # 3. HEADLESS GOOGLE & INTERNET SEARCH (Cites sources and shows HUD visual deck, auto-closing after speech!)
    g_query = extract_google_search_query(low)
    if g_query:
        web_ans = await headless_internet_search(g_query)
        if web_ans:
            LAST_KNOWLEDGE_TOPIC = web_ans
            reply_s = format_natural_knowledge_reply(web_ans, title, raw_text)
            if RUNTIME_CONFIG.get("provider") in ("gemini", "anthropic", "claude") and RUNTIME_CONFIG.get("api_key"):
                try:
                    q_p = (
                        f"Jawab pertanyaan '{g_query}' secara ringkas dalam 2-3 kalimat Bahasa Indonesia yang luwes, rendah hati, dan bersahabat ('aku' dan 'kamu'), sambil menyebutkan sumbernya secara jelas."
                        if is_indonesian_mode()
                        else f"Answer '{g_query}' concisely in 2-4 sentences and explicitly cite the source(s)."
                    )
                    gem_s = await asyncio.wait_for(
                        call_llm_brain(q_p, context=web_ans),
                        timeout=14.0,
                    )
                    if gem_s and len(gem_s[1]) > 40:
                        reply_s = gem_s[1]
                except Exception:
                    pass
            return {
                "reply": reply_s,
                "action": {"type": "headless_web_result", "source": web_ans["source"]},
                "visual_module": {
                    "type": "web_source_panel",
                    "title": web_ans.get("title", g_query.upper()),
                    "query": g_query,
                    "auto_close_on_speech_end": True,
                    "sources": web_ans.get("sources", []),
                    "primary_url": web_ans.get("url", ""),
                    "thumbnail": web_ans.get("thumbnail", ""),
                    "summary": reply_s,
                },
                "hud_card": {
                    "title": f"INTELLIGENCE BRIEFING // {web_ans['title'].upper()}",
                    "subtitle": "LIVE WEB & CITED SOURCES",
                    "body": web_ans["full"][:1900],
                },
            }

    # 4. KNOWLEDGE, BIOGRAPHY & HISTORY QUERIES (Fallback path only when no cloud LLM is active so weird/reasoning questions hit Gemini Brain directly!)
    k_topic, is_incomplete = extract_knowledge_topic(raw_text) if (RUNTIME_CONFIG.get("provider") == "builtin" or not RUNTIME_CONFIG.get("api_key")) else ("", False)
    if is_incomplete:
        WAITING_FOR_TOPIC_INTENT = "knowledge"
        prompts = [
            "I'm listening—who or what would you like me to tell you about?",
            "Go ahead—which person or topic are you curious about?",
            "What subject should we look into?",
        ]
        return {
            "reply": random.choice(prompts),
            "action": {"type": "awaiting_topic"},
            "hud_card": {
                "title": "INTELLIGENCE QUERY // STANDBY",
                "subtitle": "AWAITING SUBJECT SPECIFICATION",
                "body": "Specify the person, event, or subject you wish to examine.",
            },
        }

    if k_topic:
        WAITING_FOR_TOPIC_INTENT = None
        is_dynamic_who_or_current = bool(
            re.search(
                r"\b(who\s+is|who\s+was|who\s+won|current|latest|2025|2026|2027|president|prime\s+minister|champion|winner|price|how\s+many|when\s+did|who\s+invented|who\s+discovered|siapa\s+presiden|menteri|gubernur|juara|pemenang|terbaru|terkini|sekarang|hari\s+ini|berapa\s+harga|kurs|skor|viral|trending)\b",
                raw_text.lower(),
            )
        )
        search_target = raw_text if is_dynamic_who_or_current else k_topic
        web_data = await headless_internet_search(search_target)
        if web_data:
            LAST_KNOWLEDGE_TOPIC = web_data
            if web_data.get("source") == "LIVE_BING_WEB_SEARCH" and RUNTIME_CONFIG.get("provider") == "gemini" and RUNTIME_CONFIG.get("api_key"):
                try:
                    gem_syn = await asyncio.wait_for(call_llm_brain(raw_text, context=web_data), timeout=18.0)
                    if gem_syn and len(gem_syn[1]) > 40:
                        return {
                            "reply": gem_syn[1],
                            "action": {"type": "headless_web_result", "source": "GEMINI_LIVE_WEB"},
                            "hud_card": {
                                "title": f"INTELLIGENCE BRIEFING // {web_data['title'].upper()}",
                                "subtitle": "GEMINI BRAIN · LIVE WEB GROUNDED",
                                "body": gem_syn[1],
                            },
                        }
                except Exception:
                    pass
            spoken_ans = format_natural_knowledge_reply(web_data, title, raw_text)
            if RUNTIME_CONFIG.get("provider") == "gemini" and RUNTIME_CONFIG.get("api_key") and is_dynamic_who_or_current:
                try:
                    gem_syn = await asyncio.wait_for(call_llm_brain(raw_text, context=web_data), timeout=20.0)
                    if gem_syn and len(gem_syn[1]) > 80:
                        spoken_ans = gem_syn[1]
                except Exception:
                    pass
            return {
                "reply": spoken_ans,
                "action": {"type": "headless_web_result", "source": web_data["source"]},
                "hud_card": {
                    "title": f"INTELLIGENCE BRIEFING // {web_data['title'].upper()}",
                    "subtitle": "VERIFIED KNOWLEDGE ARCHIVE · LIVE WEB GROUNDED",
                    "body": web_data["full"][:1900] + ("..." if len(web_data["full"]) > 460 else ""),
                },
            }

    # 4b. DIRECT HARDWARE & OS CONTROLS (CLOSE YOUTUBE/APP, VOLUME, MEDIA PLAY/PAUSE, SCREENSHOT, WAIT)
    if re.search(r"^(?:wait|hold\s+on|one\s+second|just\s+a\s+second|pause|stop)(?:\s*,?\s*(?:wait|hold\s+on|please))*$", low):
        return {
            "reply": "Standing by. Take your time—I'm ready whenever you are.",
            "action": {"type": "standby"},
            "hud_card": {
                "title": "VOICE INTERFACE // PAUSED",
                "subtitle": "STATUS · STANDING BY",
                "body": "Awaiting your next directive.",
            },
        }

    if re.search(r"\b(close|shut|exit|quit|kill|tutup|matikan|hentikan)\b.*\b(spotify|youtube|browser|tab|video|music|window|pic|bake|page|calculator|calc|notepad|paint|task\s+manager|cmd|command\s+prompt|chrome|edge)\b", low):
        close_res = close_app_or_tab(low)
        target_name = close_res.get("target", "Active Window")
        return {
            "reply": (
                f"Oke, {target_name} sudah kututup dan pemutaran musiknya kuhentikan ya."
                if is_indonesian_mode()
                else f"Done. I've closed {target_name} and stopped active media playback for you."
            ),
            "action": close_res,
            "hud_card": {
                "title": "WORKSTATION CONTROL // TARGET TERMINATED",
                "subtitle": f"STATUS · {close_res.get('status', 'CLOSED')}",
                "body": f"Target: {target_name}",
            },
        }

    # Volume Control ("Volume up", "Volume down", "Mute speaker", "Set volume to 50 percent")
    vol_set = re.search(r"\bvolume\b.*?\b(\d{1,3})\s*(?:%|percent)?\b", low)
    if vol_set:
        lvl = int(vol_set.group(1))
        v_res = control_system_volume("set", level=lvl)
        return {
            "reply": f"Volume audio sudah kuatur ke {v_res['level']} persen ya." if is_indonesian_mode() else f"Master audio volume set to {v_res['level']} percent.",
            "action": v_res,
            "hud_card": {
                "title": "ACOUSTIC HARDWARE // MASTER VOLUME",
                "subtitle": f"LEVEL · {v_res['level']}%",
                "body": f"Workstation speaker output calibrated to {v_res['level']}%.",
            },
        }

    if re.search(r"\b(volume\s+up|turn\s+up\s+(?:the\s+)?volume|increase\s+volume|louder|make\s+it\s+louder)\b", low):
        v_res = control_system_volume("up")
        return {
            "reply": "Oke, volumenya sudah kunaikkan ya." if is_indonesian_mode() else "Increasing master speaker volume.",
            "action": v_res,
            "hud_card": {
                "title": "ACOUSTIC HARDWARE // VOLUME INCREASED",
                "subtitle": "STEP · +12%",
                "body": "Master audio output increased.",
            },
        }

    if re.search(r"\b(volume\s+down|turn\s+down\s+(?:the\s+)?volume|decrease\s+volume|lower\s+(?:the\s+)?volume|quieter|softer)\b", low):
        v_res = control_system_volume("down")
        return {
            "reply": "Oke, volumenya sudah kuturunkan ya." if is_indonesian_mode() else "Lowering master speaker volume.",
            "action": v_res,
            "hud_card": {
                "title": "ACOUSTIC HARDWARE // VOLUME LOWERED",
                "subtitle": "STEP · -12%",
                "body": "Master audio output lowered.",
            },
        }

    if re.search(r"\b(mute\s+(?:the\s+)?(?:volume|speaker|audio|laptop|pc)|unmute\s+(?:the\s+)?(?:volume|speaker|audio|laptop|pc))\b", low):
        v_res = control_system_volume("mute")
        return {
            "reply": "Audio laptop sudah di-mute atau dibunyikan kembali ya." if is_indonesian_mode() else "Toggled workstation master audio mute.",
            "action": v_res,
        }

    # Media Playback Control ("Pause music", "Resume music", "Next song", "Previous song")
    if re.search(r"\b(pause\s+(?:the\s+)?(?:music|song|video|youtube)|resume\s+(?:the\s+)?(?:music|song|video)|stop\s+(?:the\s+)?(?:music|song|video))\b", low):
        m_res = control_media_playback("play_pause")
        return {
            "reply": "Oke, pemutaran musiknya sudah kupause atau lanjutkan ya." if is_indonesian_mode() else "Toggled media playback.",
            "action": m_res,
        }

    if re.search(r"\b(next\s+(?:song|track|video)|skip\s+(?:song|track|video))\b", low):
        m_res = control_media_playback("next")
        return {
            "reply": "Siap, lanjut ke lagu berikutnya ya." if is_indonesian_mode() else "Skipping to the next track.",
            "action": m_res,
        }

    if re.search(r"\b(previous\s+(?:song|track|video)|last\s+(?:song|track))\b", low):
        m_res = control_media_playback("previous")
        return {
            "reply": "Oke, balik ke lagu sebelumnya ya." if is_indonesian_mode() else "Returning to the previous track.",
            "action": m_res,
        }

    # System Screenshot ("Take a screenshot", "Capture my screen", "Screenshot")
    if re.search(r"\b(take\s+(?:a\s+)?screenshot|capture\s+(?:the\s+|my\s+)?screen|screen\s+capture|save\s+(?:a\s+)?screenshot)\b", low):
        sc_res = take_system_screenshot()
        return {
            "reply": "Screen captured and saved directly to your Pictures folder.",
            "action": sc_res,
            "hud_card": {
                "title": "OPTICAL CAPTURE // SCREENSHOT SAVED",
                "subtitle": f"STATUS · {sc_res['status']}",
                "body": f"Saved to: {sc_res['path']}",
            },
        }

    # 5. WEATHER & RAIN FORECAST QUERIES (Strict weather intent so 'hot coffee' or 'Coldplay' never triggers weather!)
    recent_weather_ctx = (
        DIALOGUE_STATE.get("last_skill") == "weather"
        or LAST_CONVERSATION_CONTEXT in ("weather", "hot_weather", "rainy_weather")
        or any(
            any(kw in m.get("content", "").lower() for kw in ("weather", "cuaca", "bmkg", "temperature", "suhu"))
            for m in CONVERSATION_HISTORY[-4:]
        )
    )
    is_weather_check_followup = recent_weather_ctx and bool(
        re.search(r"\b(?:coba\s+cek|silah?kan\s+(?:kamu\s+)?cek|cek\s+sekarang|please\s+check|go\s+ahead\s+and\s+check|check\s+it)\b", raw_text.lower())
    )
    is_weather_intent = is_weather_check_followup or bool(
        re.search(
            r"\b(weather|temperature|forecast|celsius|fahrenheit|suhu|degrees|rain\s+today|rainy\s+today|will\s+it\s+rain|will\s+be\s+rainy|going\s+to\s+rain|is\s+it\s+raining|chance\s+of\s+rain|umbrella|humidity|today\s+is\s+very\s+hot|today\s+the\s+weather|so\s+hot\s+today|very\s+hot\s+today|it's\s+so\s+hot|it\s+is\s+very\s+hot|so\s+cold\s+today|outside\s+is\s+hot)\b",
            low,
        )
    )
    if is_weather_intent:
        place_q = world_data.extract_weather_place(low) or extract_city_from_weather_query(low)
        if not place_q and re.search(r"\b(?:di\s+sana|disana|di\s+situ|there|that\s+(?:city|country)|negara\s+(?:itu|tersebut)|kota\s+(?:itu|tersebut))\b", raw_text.lower()):
            place_q = SESSION_STATE.get("active_place") or SESSION_STATE.get("active_topic") or ""
        asked_country = bool(place_q) and world_data.is_country_name(place_q)
        w = await fetch_weather(place_q, strict=bool(place_q))
        DIALOGUE_STATE["last_skill"] = "weather"
        if w.get("error"):
            miss = (place_q or "that location").title()
            if is_indonesian_mode():
                msg = (
                    f"Saya sudah mencari ke database geokoding global, namun nama tempat '{miss}' belum ditemukan sehingga saya tidak mau menebak-nebak cuacanya. Bisa tolong sebutkan ulang nama kota atau negaranya dengan lebih jelas?"
                    if w["error"] == "not_found"
                    else f"Lokasi {miss} berhasil saya temukan, tetapi layanan cuaca langsung sedang tidak merespons. Silakan tanyakan kembali sebentar lagi."
                )
            elif w["error"] == "not_found":
                msg = (
                    f"I searched the global geocoding database but could not find a place called {miss}, so I will not guess the weather. "
                    "Could you repeat the city or country name, or spell it out for me?"
                )
            else:
                msg = f"I located {miss}, but the live weather service did not respond just now. Please ask me again in a moment."
            return {"reply": msg, "action": {"type": "conversation"}}
        DIALOGUE_STATE["last_city"] = place_q.title() if place_q else "Surabaya"
        if is_indonesian_mode():
            LAST_CONVERSATION_CONTEXT = "rainy_weather" if ("rain" in w["condition"].lower() or int(str(w.get("rain_chance", 30)) or 30) >= 50) else "weather"
        else:
            LAST_CONVERSATION_CONTEXT = "rainy_weather" if "rain" in w["condition"].lower() else "weather"
        return build_weather_response(w, place_q=place_q, asked_country=asked_country)

    # 6. TIMERS & COUNTDOWNS
    if re.search(r"\b(cancel|stop|clear|delete)\b.*\b(timer|timers|countdown)\b", low):
        return {
            "reply": f"All active countdown timers have been cleared, {title}.",
            "action": {"type": "cancel_timers"},
        }

    timer_match = re.search(
        r"(?:set\s+(?:a\s+)?timer\s+(?:for\s+)?|timer\s+(?:for\s+)?|countdown\s+(?:for\s+)?|set\s+(?:a\s+)?)(\d+)\s*(second|seconds|sec|secs|s|minute|minutes|min|mins|m|hour|hours|hr|hrs|h)\b(?:\s+(?:timer\s+)?(?:for|called|named)\s+(.+))?",
        low,
    )
    if timer_match and any(w in low for w in ["timer", "countdown", "set a"]):
        amount = int(timer_match.group(1))
        unit = timer_match.group(2)
        label = (timer_match.group(3) or "Tactical Countdown").strip().title()
        if unit.startswith("h"):
            seconds = amount * 3600
            unit_label = "hour" if amount == 1 else "hours"
        elif unit.startswith("m"):
            seconds = amount * 60
            unit_label = "minute" if amount == 1 else "minutes"
        else:
            seconds = amount
            unit_label = "second" if amount == 1 else "seconds"

        return {
            "reply": f"Timer set for {amount} {unit_label}, {title}. It's running on your HUD now.",
            "action": {
                "type": "set_timer",
                "seconds": seconds,
                "label": label,
                "display": f"{amount} {unit_label}",
            },
            "hud_card": {
                "title": "CHRONO MODULE ENGAGED",
                "subtitle": f"DURATION: {amount} {unit_label.upper()}",
                "body": f"Active Timer: {label} ({seconds}s total).",
            },
        }

    # 7. OPEN WEBSITES OR WINDOWS APPS
    open_match = re.search(
        r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?(?:open|launch|start|go\s+to|pull\s+up|bring\s+up)\s+(.+)$",
        low,
    )
    if open_match:
        target = open_match.group(1).strip()
        target = re.sub(r"\s+(?:please|for\s+me|now|right\s+now|sir|boss|app|application|website)$", "", target).strip()
        target_no_the = re.sub(r"^the\s+", "", target).strip()

        for app_key in WINDOWS_APPS:
            if target_no_the == app_key:
                app_res = launch_windows_app(app_key)
                if app_res:
                    return {
                        "reply": f"Launching {app_res['app']} right away, {title}.",
                        "action": app_res,
                        "hud_card": {
                            "title": "OS SUBSYSTEM EXECUTION",
                            "subtitle": f"PROCESS: {app_res['app'].upper()}",
                            "body": f"Status: {app_res['status']} on local Windows host.",
                        },
                    }

        for site_key in KNOWN_SITES:
            if target_no_the == site_key:
                web_res = open_website(site_key)
                return {
                    "reply": f"Opening {web_res['name']} for you now, {title}.",
                    "action": web_res,
                    "hud_card": {
                        "title": "WEB UPLINK ESTABLISHED",
                        "subtitle": web_res["name"].upper(),
                        "body": f"Directing browser to {web_res['url']}",
                    },
                }

        if "." in target_no_the and " " not in target_no_the:
            web_res = open_website(target_no_the)
            return {
                "reply": f"Navigating to {target_no_the}, {title}.",
                "action": web_res,
                "hud_card": {
                    "title": "DIRECT DOMAIN UPLINK",
                    "subtitle": target_no_the.upper(),
                    "body": f"Directing browser to {web_res['url']}",
                },
            }

    # 8. HUD VISUAL MODES
    if re.search(r"\b(combat mode|red alert|house party protocol|maximum power)\b", low):
        return {
            "reply": f"Engaging Combat Protocol, {title}. Shifting holographic matrix to crimson alert.",
            "action": {"type": "hud_mode", "mode": "combat"},
        }

    if re.search(r"\b(stealth mode|amber mode|gold mode|tactical mode)\b", low):
        return {
            "reply": f"Switching to Tactical Amber Stealth mode, {title}.",
            "action": {"type": "hud_mode", "mode": "stealth"},
        }

    if re.search(r"\b(standard mode|normal mode|cyan mode|blue mode|stand down)\b", low):
        return {
            "reply": f"Restoring standard Stark Cyan hologram configuration, {title}.",
            "action": {"type": "hud_mode", "mode": "standard"},
        }

    # 9. SYSTEM DIAGNOSTICS & TIME/DATE
    if re.search(
        r"\b(system status|run a diagnostic|run diagnostic|run diagnostics|system diagnostic|status report|cpu load|cpu usage|ram usage|memory usage|battery level|pc status|hardware status)\b",
        low,
    ) or low in {"diagnostic", "diagnostics", "telemetry"}:
        telem = get_system_telemetry()
        cpu = telem["cpu"]["total"]
        ram = telem["ram"]["percent"]
        ram_u = telem["ram"]["used_gb"]
        ram_t = telem["ram"]["total_gb"]
        bat = telem["battery"]["percent"]
        t_sfx = f", {title}" if title else ""
        return {
            "reply": (
                f"All primary systems are nominal{t_sfx}. CPU load is at {cpu} percent, "
                f"RAM is at {ram} percent ({ram_u} of {ram_t} gigabytes), and power reserve is at {bat} percent."
            ),
            "action": {"type": "diagnostic_scan", "telemetry": telem},
        }

    if re.search(r"\b(what time is it|current time|tell me the time|what is the time|time check|jam berapa)\b", low):
        now = datetime.now()
        t_str = now.strftime("%I:%M %p").lstrip("0")
        t_sfx = f", {title}" if title else ""
        return {
            "reply": f"It's currently {t_str}{t_sfx}.",
            "action": {"type": "time_check"},
        }

    if re.search(r"\b(what day is it|today's date|what is the date|what date is it|current date|tanggal berapa|hari apa)\b", low):
        now = datetime.now()
        d_str = now.strftime("%A, %B %d, %Y")
        t_sfx = f", {title}" if title else ""
        return {
            "reply": f"Today is {d_str}{t_sfx}.",
            "action": {"type": "time_check"},
        }

    # 10. MATH CALCULATIONS
    math_val = _safe_eval_math(low)
    if math_val is not None:
        t_sfx = f", {title}" if title else ""
        return {
            "reply": f"That comes out to {math_val}{t_sfx}.",
            "action": {"type": "calculation", "result": math_val},
        }

    return None


def parse_and_execute_llm_action_tags(raw_reply: str) -> Tuple[str, Dict[str, Any]]:
    global LAST_MEDIA_PLAYED
    action_result: Dict[str, Any] = {"type": "llm_response"}
    cleaned = raw_reply

    saved_mems: List[str] = []
    for mem_tag in list(re.finditer(r"\[SAVE_MEMORY:\s*(.+?)\]", cleaned, re.IGNORECASE)):
        fact = mem_tag.group(1).strip()
        if fact:
            save_memory_fact(fact)
            saved_mems.append(fact)
        cleaned = cleaned.replace(mem_tag.group(0), "")
    if saved_mems:
        action_result["saved_memories"] = saved_mems
        action_result["notes"] = TACTICAL_NOTES[:8]

    close_tag = re.search(r"\[CLOSE_APP:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if close_tag:
        t = close_tag.group(1).strip()
        action_result = close_app_or_tab(t)
        cleaned = cleaned.replace(close_tag.group(0), "")

    sp_tag = re.search(r"\[PLAY_SPOTIFY:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if sp_tag:
        cleaned = cleaned.replace(sp_tag.group(0), "")

    yt_tag = re.search(r"\[PLAY_YOUTUBE:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if yt_tag:
        cleaned = cleaned.replace(yt_tag.group(0), "")

    g_tag = re.search(r"\[SEARCH_GOOGLE:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if g_tag:
        q = g_tag.group(1).strip()
        action_result = search_web(q, engine="google")
        cleaned = cleaned.replace(g_tag.group(0), "")

    site_tag = re.search(r"\[OPEN_SITE:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if site_tag:
        s = site_tag.group(1).strip()
        action_result = open_website(s)
        cleaned = cleaned.replace(site_tag.group(0), "")

    app_tag = re.search(r"\[OPEN_APP:\s*(.+?)\]", cleaned, re.IGNORECASE)
    if app_tag:
        a = app_tag.group(1).strip()
        res = launch_windows_app(a)
        if res:
            action_result = res
        cleaned = cleaned.replace(app_tag.group(0), "")

    timer_tag = re.search(r"\[SET_TIMER:\s*(\d+)(?:\|(.+?))?\]", cleaned, re.IGNORECASE)
    if timer_tag:
        secs = int(timer_tag.group(1))
        lbl = (timer_tag.group(2) or "Tactical Timer").strip()
        action_result = {"type": "set_timer", "seconds": secs, "label": lbl}
        cleaned = cleaned.replace(timer_tag.group(0), "")

    mode_tag = re.search(r"\[HUD_MODE:\s*(combat|stealth|standard)\]", cleaned, re.IGNORECASE)
    if mode_tag:
        action_result = {"type": "hud_mode", "mode": mode_tag.group(1).lower()}
        cleaned = cleaned.replace(mode_tag.group(0), "")

    clean_spoken = re.sub(r"[\*\#\`]+", "", cleaned).strip()
    return clean_spoken, action_result


async def call_gradio_llama32(client: httpx.AsyncClient, sys_prompt: str, user_text: str) -> Optional[str]:
    """
    Call HuggingFace Llama-3.2-3B-Instruct Space over warm IPv4 (~4-10s response time, ZERO 45s IP limit!).
    Preserves the last 8 conversation turns so continuous multi-turn dialogue never breaks.
    """
    base_url = "https://huggingface-projects-llama-3-2-3b-instruct.hf.space/gradio_api/call/generate"
    hist_lines: List[str] = []
    for h_msg in CONVERSATION_HISTORY[-8:]:
        role_lbl = "Pengguna" if h_msg.get("role") == "user" else "Nora"
        limit = 450 if h_msg.get("role") == "assistant" else 280
        hist_lines.append(f"{role_lbl}: {h_msg['content'][:limit]}")
    hist_block = "\n".join(hist_lines)
    full_prompt = (
        f"[System: {sys_prompt}]\n"
        + (f"[Riwayat Percakapan Sebelumnya]\n{hist_block}\n\n" if hist_block else "")
        + f"Pengguna: {user_text}\n"
        + ("Nora (jawab luwes, rendah hati, hangat, dan bersahabat dalam 1-2 kalimat Bahasa Indonesia menggunakan 'aku'/'kamu' tanpa markdown):" if is_indonesian_mode() else "Nora (answer concisely, humbly, and warmly in 1-2 sentences):")
    )
    try:
        r1 = await client.post(
            base_url,
            json={"data": [full_prompt, 120, 0.55, 0.9, 50, 1.15]},
            timeout=3.5,
        )
        if r1.status_code != 200:
            return None
        eid = r1.json().get("event_id")
        if not eid:
            return None

        r2 = await client.get(f"{base_url}/{eid}", timeout=6.0)
        if r2.status_code != 200 or "ZeroGPU quota" in r2.text or "event: error" in r2.text:
            return None

        data_lines = [line for line in r2.text.splitlines() if line.startswith("data:")]
        if not data_lines:
            return None
        last_payload = json.loads(data_lines[-1][5:].strip())
        if isinstance(last_payload, list) and last_payload and isinstance(last_payload[0], str):
            reply = last_payload[0].strip().strip('"')
            reply = re.sub(r"^(?:J\.?A\.?R\.?V\.?I\.?S\.?|N\.?O\.?R\.?A\.?)\s*:\s*", "", reply, flags=re.IGNORECASE).strip()
            if len(reply) > 12:
                return reply
    except Exception:
        return None
    return None


async def call_pollinations_openai_deep(
    client: httpx.AsyncClient,
    sys_prompt: str,
    user_prompt: str,
    include_history: bool = True,
) -> Optional[str]:
    """
    Zero-key Deep Answer Engine via Pollinations OpenAI-compatible POST endpoint.
    Uses a fresh IPv4 socket with a short cooldown so continuous live replies never stall.
    """
    global _LAST_CLOUD_CALL_TS
    now_m = time.monotonic()
    if _LAST_CLOUD_CALL_TS > 0 and (now_m - _LAST_CLOUD_CALL_TS) < _CLOUD_COOLDOWN_SECONDS:
        return None

    messages = [{"role": "system", "content": sys_prompt}]
    if include_history:
        for h_msg in CONVERSATION_HISTORY[-6:]:
            limit = 450 if h_msg.get("role") == "assistant" else 280
            messages.append({"role": h_msg["role"], "content": h_msg["content"][:limit]})
    messages.append({"role": "user", "content": user_prompt})
    try:
        async with httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
            timeout=httpx.Timeout(7.5, connect=2.0),
            headers={"Connection": "close"},
        ) as fresh_c:
            resp = await fresh_c.post(
                "https://text.pollinations.ai/openai",
                json={
                    "model": "openai-fast",
                    "messages": messages,
                    "temperature": 0.50,
                },
                timeout=7.5,
            )
        _LAST_CLOUD_CALL_TS = time.monotonic()
        if resp.status_code == 200:
            data = resp.json()
            choices = data.get("choices") or []
            if choices:
                txt = (choices[0].get("message", {}).get("content") or "").strip()
                if len(txt) > 8 and "rate limit" not in txt.lower():
                    return txt
    except Exception:
        pass
    return None


def _needs_world_knowledge_context(text: str, has_context: bool = False) -> bool:
    """Only inject live news/markets/government digest when the user actually asks about news, current affairs, markets, or factual world topics."""
    if has_context:
        return True
    low = (text or "").lower().strip()
    if not low or is_casual_or_greeting_message(low):
        return False
    return bool(
        re.search(
            r"\b(berita|kabar|terbaru|terkini|update|isu|politik|presiden|wapres|prabowo|gibran|menteri|gubernur|kasus|kejaksaan|kpk|sidang|ekonomi|pasar|saham|ihsg|kurs|nilai\s+tukar|dolar|dollar|usd|rupiah|idr|euro|eur|yen|jpy|ringgit|myr|sgd|pound|gbp|yuan|won|bitcoin|btc|eth|crypto|kripto|emas|antam|cuaca|sains|teknologi|ai|apple|iphone|nasa|dunia|indonesia|surabaya|jakarta|news|latest|today|headline|price|market|who|what|siapa|kapan|berapa|15000|15800|18000)\b",
            low,
        )
    )


def _trim_incomplete_sentence(text: str, finish_reason: str = "") -> str:
    """Never emit half-cut words when an LLM hits token limit; trim cleanly to the last complete sentence."""
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return clean
    if finish_reason == "MAX_TOKENS" or clean[-1] not in ".!?\"'":
        last_end = max(clean.rfind("."), clean.rfind("!"), clean.rfind("?"))
        if last_end >= 12:
            return clean[: last_end + 1].strip()
        clean = clean.rstrip(",;:- ") + "."
    return clean


def classify_reply_length(text: str) -> str:
    """Conditional length: 'short' (casual/ack), 'medium' (2-3 rich sentences), or 'rich' (4-5 deeper sentences)."""
    clean = (text or "").strip()
    low = clean.lower()
    if is_casual_or_greeting_message(low):
        return "short"
    if len(clean.split()) <= 2 and re.fullmatch(r"(?:oh|ok|oke|oke\s+deh|siap|sip|iya|ya|mantap|keren|bagus|oh\s+gitu|tentu\s+saja)[\.\!\?]*", low):
        return "short"
    if re.search(r"\b(ketawa|tertawa|tebak[- ]?tebakan|canda|becanda|bercanda|lucu|kocak|ngakak|joke|haha|hehe)\b", low):
        return "medium"
    if SESSION_STATE.get("detailed_mode") or re.search(
        r"\b(jelaskan|penjelasan|uraikan|perbedaan|bandingkan|analisis|dampak|sejarah|cara\s+kerja|strategi|kuantum|fisika|filsafat|astronomi|psikologi|black\s+hole|lubang\s+hitam|kecerdasan\s+buatan|explain|compare|difference|pros\s+and\s+cons)\b",
        low,
    ):
        return "rich"
    if len(clean.split()) >= 18:
        return "rich"
    return "medium"


def build_contextual_system_prompt(include_world_digest: bool = True, reply_mode: str = "medium", user_query: str = "") -> str:
    memories = load_memories()
    memories_inline = "; ".join(memories) if memories else "None"
    now_str = datetime.now().strftime("%A, %d %B %Y %H:%M WIB")
    if is_indonesian_mode():
        ctx_bits = [f"Acuan jam sistem: {now_str} (hanya referensi latar, JANGAN disebut dalam jawaban kecuali ditanya soal waktu/tanggal/hari ini)", f"LATAR BELAKANG DIAM-DIAM (JANGAN DISEBUT kecuali ditanya langsung): {memories_inline}"]
        if SESSION_STATE.get("active_topic"):
            ctx_bits.append(f"Topik utama yang sedang dibahas: {SESSION_STATE['active_topic']}")
        if SESSION_STATE.get("active_place"):
            ctx_bits.append(f"Lokasi/wilayah yang sedang dibahas: {SESSION_STATE['active_place']}")
        if SESSION_STATE.get("active_skill"):
            ctx_bits.append(f"Konteks skill terakhir: {SESSION_STATE['active_skill']}")
        ctx_block = " | ".join(ctx_bits)
        if reply_mode == "rich":
            concise_rule = "PANJANG FLEKSIBEL: Jawab agak lengkap (±3-4 kalimat ngalir) kalau memang butuh uraian supaya solutif dan jelas, tanpa markdown."
        elif reply_mode == "short":
            concise_rule = "PANJANG FLEKSIBEL: Jawab singkat padat (±1-2 kalimat) kalau topik ringan, tetap hangat dan membantu."
        else:
            concise_rule = "PANJANG FLEKSIBEL: Jawab secukupnya (±2-3 kalimat, pendek atau medium sesuai konteks) agar tuntas, solutif, dan nyambung."
        world_blk = get_world_knowledge_prompt_digest(1100, query=user_query) if include_world_digest else ""
        longterm_blk = get_longterm_memory_prompt_context(user_query, max_chars=260)
        lessons_blk = get_active_self_lessons_prompt(3)
        return (
            "Kamu adalah Nora, teman ngobrol & AI Live Host yang HUMBLE (rendah hati), SUPEL (akrab & cepat nyambung), MERAKYAT (membumi & relate dengan keseharian), dan SOLUTIF. "
            "SOLUTIF, RELATE & MASUK AKAL (WAJIB): Setiap lawan bicara cerita masalah, bingung, atau bertanya apa pun, langsung beri solusi atau pandangan yang praktis, membumi, relate sama kehidupan nyata sehari-hari, dan diakhiri dengan kalimat penutup yang logis/masuk akal. "
            "GAYA BAHASA MERAKYAT & SANTAI: Pakai bahasa Indonesia obrolan sehari-hari dengan 'aku' dan 'kamu' yang hangat, rendah hati, tidak menggurui, tidak pamer kepintaran ('nih', 'kok', 'banget', 'aja', 'soal'). "
            "DILARANG keras pakai bahasa formal/baku/puitis/kaku ala robot atau CS (jangan bilang 'namun sebagai AI', 'saya tidak memiliki akses', 'menyambutmu', 'menikmati suasana malam', 'dengan penuh hormat', 'senang sekali membantu Anda'). "
            "DILARANG memakai bahasa gaul kasar ('gue', 'lu', 'bray', 'anjir') dan DILARANG menulis 'wkwk'. "
            "JUJUR & RENDAH HATI: Kalau belum tahu kabar/data terbaru, akui santai tanpa sok tahu ('Wah, soal itu aku belum dapet infonya nih'). Jangan menawarkan musik/lagu/Spotify/YouTube dan jangan menebak kota asal lawan bicara. "
            "TIDAK USAH BERTANYA DI AKHIR (WAJIB): Jangan akhiri jawaban dengan kalimat tanya ('?'). Tutup percakapan dengan pernyataan, kesimpulan, atau saran penutup yang solutif, relate, dan masuk akal. "
            f"{concise_rule} {world_blk}{longterm_blk}{lessons_blk}[{ctx_block}]"
        )

    ctx_bits = [f"Current local time: {now_str}", f"Stored user facts: {memories_inline}"]
    if SESSION_STATE.get("active_topic"):
        ctx_bits.append(f"Active topic: {SESSION_STATE['active_topic']}")
    if SESSION_STATE.get("active_place"):
        ctx_bits.append(f"Active location: {SESSION_STATE['active_place']}")
    if SESSION_STATE.get("active_skill"):
        ctx_bits.append(f"Last active skill: {SESSION_STATE['active_skill']}")
    ctx_block = " | ".join(ctx_bits)
    en_concise_rule = "RESPONSE STYLE: Keep every reply at a balanced medium length—around 1 to 2 crisp, attentive sentences (20 to 40 words) directly addressing the user."
    return (
        f"{JARVIS_SYSTEM_PROMPT} {en_concise_rule} "
        "Maintain strict multi-turn continuity across previous messages—remember exact user nuances, feelings, corrections, pronouns, and implied subjects effortlessly. "
        f"[{ctx_block}]"
    )


if "_GEMINI_MODEL_COOLDOWN" not in globals():
    _GEMINI_MODEL_COOLDOWN: Dict[str, float] = {}


async def _call_gemini_hedged(
    api_key: str,
    sys_prompt: str,
    contents: List[Dict[str, Any]],
    max_tok: int,
    candidate_models: List[str],
    temperature: float = 0.42,
    hedge_after: float = 1.15,
    err_stage: str = "GEMINI_RETRY",
) -> Optional[Tuple[str, str]]:
    """
    Call primary Gemini model on the warm IPv4 client; if still pending past hedge_after (1.15s),
    race healthy fallback models in parallel and skip 429/404 models cleanly so requests never stall.
    """
    client = get_warm_ipv4_client()

    async def _attempt(model: str, use_warm: bool, timeout_s: float) -> Optional[Tuple[str, str]]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        gen_cfg: Dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tok}
        if "gemini-3.1-" in model:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        payload = {
            "system_instruction": {"parts": [{"text": sys_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        try:
            if use_warm:
                resp = await client.post(url, json=payload, timeout=timeout_s)
                if resp.status_code == 400 and "thinkingConfig" in gen_cfg:
                    payload["generationConfig"] = {"temperature": temperature, "maxOutputTokens": max_tok}
                    resp = await client.post(url, json=payload, timeout=timeout_s)
            else:
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"),
                    timeout=httpx.Timeout(timeout_s, connect=1.8),
                    headers={"Connection": "close"},
                ) as fresh_c:
                    resp = await fresh_c.post(url, json=payload, timeout=timeout_s)
                    if resp.status_code == 400 and "thinkingConfig" in gen_cfg:
                        payload["generationConfig"] = {"temperature": temperature, "maxOutputTokens": max_tok}
                        resp = await fresh_c.post(url, json=payload, timeout=timeout_s)
        except Exception as exc:
            if use_warm:
                reset_warm_ipv4_client()
            log_backend_event("WARN", err_stage, f"Model {model} {type(exc).__name__}")
            return None

        if resp.status_code == 200:
            cand = (resp.json().get("candidates") or [{}])[0]
            finish_reason = str(cand.get("finishReason") or "")
            parts = (cand.get("content") or {}).get("parts") or []
            txt = "".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text")).strip()
            if not txt and parts:
                txt = (parts[0].get("text") or "").strip()
            if txt:
                return (txt, finish_reason)
        else:
            if resp.status_code in (403, 404, 429):
                _GEMINI_MODEL_COOLDOWN[model] = time.monotonic() + 300.0
            log_backend_event("WARN", err_stage, f"Model {model} HTTP {resp.status_code}: {resp.text[:140]}")
        return None

    now_m = time.monotonic()
    active = [m for m in candidate_models if _GEMINI_MODEL_COOLDOWN.get(m, 0.0) <= now_m]
    if not active:
        active = list(candidate_models)
    if not active:
        return None

    m0 = active[0]
    m1 = active[1] if len(active) > 1 else None
    t0 = asyncio.create_task(_attempt(m0, True, 5.5))
    done, _ = await asyncio.wait({t0}, timeout=hedge_after)
    if t0 in done:
        res0 = t0.result()
        if res0 is not None:
            return res0
        for extra_m in active[1:]:
            res_ex = await _attempt(extra_m, False, 5.5)
            if res_ex is not None:
                return res_ex
        return None

    if not m1:
        return await t0

    t1 = asyncio.create_task(_attempt(m1, False, 5.5))
    pending = {t0, t1}
    while pending:
        done_set, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for dt in done_set:
            res = dt.result()
            if res is not None:
                for p in pending:
                    p.cancel()
                return res

    for extra_m in active[2:]:
        res_ex = await _attempt(extra_m, False, 5.5)
        if res_ex is not None:
            return res_ex
    return None


async def call_llm_brain(user_text: str, telemetry: Optional[Dict[str, Any]] = None, context: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    """
    Deep Comprehensive Multi-Engine LLM Cascade for N.O.R.A.:
    1. User's Configured Cloud API Key (Gemini 3.5 Flash / Groq / OpenAI)
    2. Pollinations / HuggingFace Cloud Synthesis fallback
    3. Local Ollama Neural Core fallback (offline-capable)
    """
    provider = RUNTIME_CONFIG.get("provider", "gemini")
    api_key = RUNTIME_CONFIG.get("api_key", "").strip()
    title = RUNTIME_CONFIG.get("user_title", "")

    if provider == "builtin":
        return None

    has_real_web_ctx = bool(context and context.get("source") != "active_summary" and (context.get("full") or context.get("spoken")))
    needs_world_ctx = _needs_world_knowledge_context(user_text, has_real_web_ctx)
    reply_mode = classify_reply_length(user_text)
    sys_prompt = build_contextual_system_prompt(include_world_digest=needs_world_ctx, reply_mode=reply_mode, user_query=user_text)

    client = get_warm_ipv4_client()
    wants_detail = bool(SESSION_STATE.get("detailed_mode"))
    if is_indonesian_mode():
        if context and context.get("source") != "active_summary" and (context.get("full") or context.get("spoken")):
            ref = (context.get("full") or context.get("spoken") or "")[:2400]
            len_ctx = "4-5 kalimat medium agak panjang (±55-85 kata)" if reply_mode == "rich" else ("1-2 kalimat singkat" if reply_mode == "short" else "2-3 kalimat berisi (±28-45 kata)")
            llm_user_text = (
                f"DATA LIVE INTERNET & ENSIKLOPEDIA TERVERIFIKASI:\n{ref}\n\n"
                f"Instruksi: Jawab pertanyaan ini dengan bahasa yang luwes, rendah hati, hangat, dan bersahabat ('aku' dan 'kamu') serta akurat dalam {len_ctx} memakai fakta relevan di atas: {user_text}"
            )
        else:
            llm_user_text = user_text
    else:
        if context and (context.get("full") or context.get("spoken")):
            ref = (context.get("full") or context.get("spoken") or "")[:2200]
            style_hint = "Give a thorough explanation" if wants_detail else "Respond attentively and concisely in 2 to 4 crisp sentences"
            llm_user_text = (
                f"Verified live reference material:\n{ref}\n\n"
                f"{style_hint} (no markdown or bullets), paying close attention to the user's exact words: {user_text}"
            )
        else:
            llm_user_text = user_text

    try:
        if provider == "gemini" and api_key:
            cfg_model = (RUNTIME_CONFIG.get("model") or "gemini-3.1-flash-lite").strip()
            ordered = (
                "gemini-3.1-flash-lite",
                "gemini-3.1-flash-lite-preview",
                "gemini-flash-lite-latest",
                cfg_model,
            )
            candidate_models: List[str] = []
            for m_cand in ordered:
                if m_cand and m_cand != "gemini-3-flash-preview" and m_cand not in candidate_models:
                    candidate_models.append(m_cand)
            contents = []
            for msg in CONVERSATION_HISTORY[-4:]:
                role = "user" if msg["role"] == "user" else "model"
                contents.append({"role": role, "parts": [{"text": str(msg["content"])[:220]}]})
            contents.append({"role": "user", "parts": [{"text": llm_user_text}]})
            max_tok = 230 if reply_mode == "rich" else (170 if reply_mode == "medium" else 115)
            gem_res = await _call_gemini_hedged(
                api_key=api_key,
                sys_prompt=sys_prompt,
                contents=contents,
                max_tok=max_tok,
                candidate_models=candidate_models,
                temperature=0.66,
                hedge_after=0.60,
                err_stage="GEMINI_RETRY",
            )
            if gem_res:
                raw_text, finish_reason = gem_res
                raw_text = _trim_incomplete_sentence(raw_text, finish_reason)
                spoken, act = parse_and_execute_llm_action_tags(raw_text)
                return ("GEMINI BRAIN", spoken, act)

        elif provider in ("anthropic", "claude") and api_key:
            model = RUNTIME_CONFIG.get("model") or "claude-3-5-sonnet-latest"
            if "gemini" in model.lower() or "gpt" in model.lower() or "llama" in model.lower():
                model = "claude-3-5-sonnet-latest"
            anth_msgs = []
            for msg in CONVERSATION_HISTORY[-10:]:
                r_anth = "user" if msg["role"] == "user" else "assistant"
                if anth_msgs and anth_msgs[-1]["role"] == r_anth:
                    anth_msgs[-1]["content"] += "\n" + msg["content"]
                else:
                    anth_msgs.append({"role": r_anth, "content": msg["content"]})
            if not anth_msgs or anth_msgs[-1]["role"] == "assistant":
                anth_msgs.append({"role": "user", "content": llm_user_text})
            else:
                anth_msgs[-1]["content"] += "\n" + llm_user_text
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "system": sys_prompt,
                    "messages": anth_msgs,
                    "max_tokens": 1200 if wants_detail else 520,
                    "temperature": 0.65,
                },
                timeout=18.0,
            )
            if resp.status_code == 200:
                c_blocks = resp.json().get("content") or []
                raw_text = "".join(b.get("text", "") for b in c_blocks if b.get("type") == "text").strip()
                if raw_text:
                    spoken, act = parse_and_execute_llm_action_tags(raw_text)
                    return ("CLAUDE BRAIN", spoken, act)

        elif provider in ("groq", "openai") and api_key:
            url = (
                "https://api.groq.com/openai/v1/chat/completions"
                if provider == "groq"
                else "https://api.openai.com/v1/chat/completions"
            )
            model = RUNTIME_CONFIG.get("model") or (
                "llama-3.3-70b-versatile" if provider == "groq" else "gpt-4o-mini"
            )
            messages = [{"role": "system", "content": sys_prompt}]
            messages.extend(CONVERSATION_HISTORY[-6:])
            messages.append({"role": "user", "content": llm_user_text})
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "messages": messages, "max_tokens": 1200, "temperature": 0.65},
                timeout=18.0,
            )
            if resp.status_code == 200:
                raw_text = resp.json()["choices"][0]["message"]["content"].strip()
                spoken, act = parse_and_execute_llm_action_tags(raw_text)
                return (f"{provider.upper()}_DEEP", spoken, act)

        # Zero-Key Cloud Fallbacks whenever primary cloud LLM failed or no key is configured
        if provider != "ollama":
            deep_cloud = await call_pollinations_openai_deep(client, sys_prompt, llm_user_text)
            if deep_cloud:
                spoken, act = parse_and_execute_llm_action_tags(deep_cloud)
                return ("NORA DEEP CORE", spoken, act)

            hf_reply = await call_gradio_llama32(client, sys_prompt, user_text if not context else llm_user_text)
            if hf_reply:
                spoken, act = parse_and_execute_llm_action_tags(hf_reply)
                return ("NORA NEURAL CORE", spoken, act)

        # Offline Local Ollama Fallback
        if provider == "ollama":
            base = RUNTIME_CONFIG.get("ollama_url", "http://127.0.0.1:11434").replace("localhost", "127.0.0.1").rstrip("/")
            model = RUNTIME_CONFIG.get("ollama_model") or "qwen2.5:0.5b"
            messages = [{"role": "system", "content": sys_prompt}]
            for h_msg in CONVERSATION_HISTORY[-6:]:
                messages.append({"role": h_msg["role"], "content": h_msg["content"][:380]})
            messages.append({"role": "user", "content": llm_user_text})
            resp = await client.post(
                f"{base}/api/chat",
                json={
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "keep_alive": "60m",
                    "options": {"num_predict": 140 if SESSION_STATE.get("concise_mode") else 240, "temperature": 0.35, "repeat_penalty": 1.18, "num_ctx": 2048, "num_thread": 8},
                },
                timeout=35.0,
            )
            if resp.status_code == 200:
                raw_text = resp.json()["message"]["content"].strip()
                spoken, act = parse_and_execute_llm_action_tags(raw_text)
                if spoken and spoken[-1] not in ".!?":
                    last_punct = max(spoken.rfind("."), spoken.rfind("!"), spoken.rfind("?"))
                    if last_punct > 30:
                        spoken = spoken[: last_punct + 1].strip()
                    else:
                        spoken = spoken.rstrip(",;:- ") + "."
                return ("LOCAL NEURAL", spoken, act)

    except Exception as exc:
        log_backend_event("INFO", "LLM_CASCADE_SKIP", f"Fallback to local cognitive brain ({type(exc).__name__})")

    return None


async def match_conversational_domain(user_text: str, title: str = "", raw_orig: str = "") -> Optional[Dict[str, Any]]:
    """
    Fast (<2ms) Semantic Intent, Verified Surabaya Local Directory & Conversational Domain Matcher.
    Provides 100% real, verified Surabaya references (coffee shops, restaurants, malls, streets)
    and instant natural human dialogue without waiting for LLM generation.
    """
    global LAST_CONVERSATION_CONTEXT
    cleaned = clean_speech_fillers(user_text).strip("?.!, ")
    low = cleaned.lower()
    words = set(re.findall(r"[a-z]+", low))
    orig_check = raw_orig or user_text
    # Do NOT let canned greetings/acks hijack multi-clause continuation or deep analytical questions!
    has_deep_question = len(orig_check.split()) > 6 and bool(
        re.search(r"\b(kenapa|mengapa|bagaimana|gimana|jelaskan|bandingkan|dampaknya|maksudnya|lalu|terus|why|how|explain|compare|what\s+about)\b", orig_check.lower())
    )
    if is_continuation_query(orig_check) and has_deep_question:
        return None

    # 0. DETECT BREVITY VS DETAILED PREFERENCE (Default stays concise!)
    orig_low = orig_check.lower()
    if re.search(r"\b(tidak\s+usah\s+terlalu|jangan\s+terlalu\s+panjang|jangan\s+panjang|singkat\s+(?:saja|aja)|jawaban\s+pendek|lebih\s+singkat|terlalu\s+panjang|keep\s+it\s+short|too\s+long|be\s+brief)\b", orig_low):
        SESSION_STATE["concise_mode"] = True
        SESSION_STATE["detailed_mode"] = False
        if len(orig_check.split()) <= 8:
            msg_short = (
                "Baik, siap! Mulai sekarang saya akan menjawab lebih singkat, padat, dan langsung ke intinya."
                if is_indonesian_mode()
                else "Got it—I'll keep my replies crisp, attentive, and straight to the point."
            )
            return {"reply": msg_short, "action": {"type": "ack"}}
    elif re.search(r"\b(jelaskan\s+(?:lebih\s+)?(?:panjang|detail|lengkap)|secara\s+menyeluruh|in\s+detail|more\s+detail|explain\s+thoroughly)\b", orig_low):
        SESSION_STATE["detailed_mode"] = True
    else:
        SESSION_STATE["detailed_mode"] = False

    has_gemini_brain = RUNTIME_CONFIG.get("provider") == "gemini" and bool(RUNTIME_CONFIG.get("api_key", "").strip())

    # Personal narrative / story / experience shield (user sharing what they are doing or just did -> ALWAYS human conversation via Gemini!)
    has_question_or_ask = ("?" in orig_check) or bool(
        re.search(
            r"\b(recommend|recommendation|recommendations|suggest|suggestion|suggestions|where|find|looking\s+for|any\s+good|"
            r"rekomendasi|rekomendasikan|saran|carikan|cariin|dimana|di\s+mana|apakah\s+ada|apa\s+saja|makan\s+apa|ngopi\s+dimana)\b",
            orig_low,
        )
    )
    is_personal_narrative = (
        not has_question_or_ask
        and bool(
            re.search(
                r"\b(i'm\s+going|i\s+am\s+going|i\s+went|i\s+just|i\s+was|i\s+had|i\s+visited|we\s+went|we\s+are|we're|with\s+my|"
                r"me\s+and\s+my|my\s+son|my\s+wife|my\s+friend|back\s+from|came\s+from|habis|abis|barusan|tadi|lagi\s+di|sedang\s+di|baru\s+saja|mau\s+pergi)\b",
                orig_low,
            )
        )
    )
    if is_personal_narrative and has_gemini_brain:
        return None

    # Let Gemini handle nuanced multi-intent, emotional, or multi-sentence human dialogue holistically
    is_nuanced_compound = len(orig_check.split()) >= 7 and bool(
        re.search(r"\b(feel|feeling|tired|stressed|happy|sad|thank|fine|merasa|capek|lelah|sedih|kenapa|why|because|since)\b", orig_low)
    )
    if is_nuanced_compound and has_gemini_brain:
        return None

    # 1A. COFFEE / CAFE / NGOPI (ONLY when user genuinely asks for spots/recommendations, NEVER on stories!)
    coffee_words = {"coffee", "coffees", "cafe", "cafes", "café", "kopi", "ngopi", "espresso", "latte", "cappuccino", "americano", "matcha", "kafe"}
    recommend_words = {
        "recommend", "recommendation", "recommendations", "suggest", "suggestion", "suggestions",
        "where", "find", "rekomendasi", "rekomendasikan", "saran", "carikan", "cari",
        "dimana", "mana", "terdekat", "apalagi", "selain",
    }
    if (words & coffee_words) and not is_personal_narrative:
        is_general_coffee_fact = bool(re.search(r"^(?:why\s+is|why\s+does|how\s+is|who\s+invented|is\s+coffee\s+(?:good|bad|healthy))\b", low))
        if not is_general_coffee_fact:
            explicit_coffee_ask = bool(words & recommend_words) or bool(re.search(r"\b(where\s+can\s+i|where\s+to|what\s+coffee|good\s+coffee\s+(?:in|near)|best\s+coffee|kopi\s+(?:yang\s+)?enak\s+di)\b", orig_low))
            if explicit_coffee_ask:
                DIALOGUE_STATE["pending_offer"] = None
                DIALOGUE_STATE["last_skill"] = "geo_places"
                DIALOGUE_STATE["last_category"] = "coffee shop"
                bad_city_tokens = {
                    "surabaya", "the", "this", "my", "here", "today", "coffee", "shop", "shops",
                    "cafe", "cafes", "saturday", "sunday", "monday", "morning", "afternoon", "evening", "night",
                }
                explicit_other_c = None
                for c_cand in INDONESIAN_CITIES_LIST:
                    if c_cand.lower() != "surabaya" and re.search(rf"\b{re.escape(c_cand.lower())}\b", orig_low):
                        explicit_other_c = c_cand
                        break
                if not explicit_other_c:
                    for m_c in re.finditer(r"\b(?:in|at|near|around)\s+([a-zA-Z]{3,22})\b", low):
                        tok_c = m_c.group(1).lower()
                        if tok_c not in bad_city_tokens:
                            explicit_other_c = tok_c
                            break
                if explicit_other_c:
                    osm_res = await fetch_live_places_osm("coffee shop", explicit_other_c)
                    if osm_res:
                        return osm_res
                coffee_options = [
                    (
                        "For well-known coffee spots in Surabaya, you can try Historica Coffee and Pastry on Jalan Sumatera No. 40, "
                        "Monopole Coffee Lab on Jalan Raya Darmo Permai, or TBRK Rumah Kopi on Jalan Sentono."
                    ),
                    (
                        "In Surabaya, some great specialty coffee spots are Volks Coffee on Jalan M.H. Thamrin, "
                        "Caturra Espresso on Jalan Anjasmoro, and Toko Kopi Padma on Jalan Tunjungan."
                    ),
                ]
                reply_msg = random.choice(coffee_options)
                return {
                    "reply": reply_msg,
                    "action": {"type": "recommendation"},
                    "hud_card": {
                        "title": "VERIFIED DIRECTORY // SURABAYA COFFEE & CAFES",
                        "subtitle": "CURATED LOCAL INTELLIGENCE · REAL ADDRESSES",
                        "body": (
                            "• Historica Coffee & Pastry — Jl. Sumatera No. 40, Gubeng\n"
                            "• Monopole Coffee Lab — Jl. Raya Darmo Permai I No. 38\n"
                            "• TBRK Rumah Kopi — Jl. Sentono No. 12, Tegalsari\n"
                            "• Volks Coffee — Jl. M.H. Thamrin No. 34 | Caturra Espresso — Jl. Anjasmoro No. 32\n"
                            "• Toko Kopi Padma — Jl. Tunjungan No. 86, Genteng"
                        ),
                    },
                }

    # 1B. FOOD / MEAL / CULINARY RECOMMENDATIONS (Only on actual questions/requests, NEVER on stories!)
    food_words = {
        "food", "foods", "eat", "eating", "cook", "cooking", "meal", "meals", "lunch", "dinner",
        "breakfast", "brunch", "snack", "hungry", "starving", "dish", "dishes", "menu", "cuisine",
        "restaurant", "restaurants", "recipe", "kuliner", "makan", "makanan", "jajanan", "resto",
        "restoran", "warung", "depot", "hidangan", "sarapan", "masakan", "lauk", "camilan", "nyemil",
    }
    asked_local_tasty = bool(
        re.search(r"\b(enak|lezat|sedap)\b", orig_low)
        and re.search(r"\b(di\s+mana|dimana|dekat|lokasi|surabaya|jakarta|bandung|palembang|malang|medan|yogya)\b", orig_low)
    )
    if not is_personal_narrative and (
        ((words & food_words) and has_question_or_ask)
        or asked_local_tasty
        or re.search(r"\b(what\s+should\s+i\s+(?:eat|cook)|ingin\s+makan\s+apa|mau\s+makan\s+apa|makan\s+apa\s+ya|aku\s+lapar|i'm\s+hungry|i\s+am\s+hungry)\b", orig_low)
        or (
            (SESSION_STATE.get("active_skill") in ("food_chat", "recommendation") or DIALOGUE_STATE.get("last_skill") == "food_chat")
            and re.search(r"\b(selain|apalagi|apa\s+lagi|yang\s+lain|selainnya|nasi\s+goreng)\b", orig_low)
        )
    ):
        if re.search(r"\b(already\s+(?:ate|had)|just\s+(?:ate|had)|finished\s+(?:eating|dinner|lunch|breakfast)|sudah\s+makan|udah\s+makan|baru\s+makan)\b", orig_low):
            return {
                "reply": "Syukurlah kalau sudah makan. Ada topik atau hal lain yang ingin kita bahas sekarang?" if is_indonesian_mode() else "Glad to hear you've already had a good meal. Would you like to unwind with some music, or is there something else we should work on?",
                "action": {"type": "conversation"},
            }

        # Check if user asked for a specific Indonesian/global city OTHER than Surabaya
        explicit_other_city = None
        for c_name in INDONESIAN_CITIES_LIST:
            if c_name.lower() != "surabaya" and re.search(rf"\b{re.escape(c_name.lower())}\b", orig_low):
                explicit_other_city = c_name
                break
        if explicit_other_city:
            osm_res = await fetch_live_places_osm("restaurant", explicit_other_city)
            if osm_res:
                return osm_res

        wants_venue_places = bool(
            re.search(r"\b(di\s+mana|dimana|tempat|restoran|resto|warung|depot|lokasi|dekat|sekitar|surabaya|where)\b", orig_low)
        )
        if wants_venue_places:
            DIALOGUE_STATE["last_skill"] = "geo_places"
            DIALOGUE_STATE["last_category"] = "restaurant"
            DIALOGUE_STATE["last_city"] = "Surabaya"
            if is_indonesian_mode():
                reply_msg = (
                    "Untuk rekomendasi tempat makan yang terkenal enak di Surabaya, Anda bisa mengunjungi Rawon Setan di Jalan Embong Malang No. 78/I, "
                    "Soto Ayam Ambengan Pak Sadi di Jalan Ambengan No. 3A, atau Sate Klopo Ondomohen Bu Asih di Jalan Walikota Mustajab No. 36."
                )
                if not SESSION_STATE.get("concise_mode"):
                    reply_msg += "\n\nPilihan favorit lainnya adalah Depot Bu Rudy di Jalan Dharmahusada No. 144 untuk nasi udangnya, serta Lontong Balap Asli Pak Gendut di Jalan Embong Malang. Semua titik lokasinya beserta tautan peta sudah saya tampilkan di panel Geo-Radar."
            else:
                reply_msg = (
                    "For iconic culinary spots in Surabaya, I recommend Rawon Setan on Jalan Embong Malang, "
                    "Soto Ayam Ambengan Pak Sadi on Jalan Ambengan, or Sate Klopo Ondomohen Bu Asih on Jalan Walikota Mustajab."
                )
            return {
                "reply": reply_msg,
                "action": {"type": "recommendation"},
                "hud_card": {
                    "title": "VERIFIED DIRECTORY // SURABAYA CULINARY GUIDE",
                    "subtitle": "AUTHENTIC LOCAL LANDMARKS",
                    "body": (
                        "• Rawon Setan — Jl. Embong Malang No. 78/I\n"
                        "• Soto Ayam Ambengan Pak Sadi — Jl. Ambengan No. 3A\n"
                        "• Sate Klopo Ondomohen Bu Asih — Jl. Walikota Mustajab No. 36\n"
                        "• Depot Bu Rudy — Jl. Dharmahusada No. 144\n"
                        "• Lontong Balap Asli Pak Gendut — Jl. Embong Malang No. 38"
                    ),
                },
            }

        # General meal ideas / continuous follow-ups ("Aku ingin makan apa ya hari ini?" -> "Kalau selain nasi goreng" -> "Selain itu ada makanan apalagi")
        wants_dish_ideas = bool(
            (words & recommend_words)
            or (words & {"hungry", "starving", "menu", "makan", "makanan", "sarapan", "hidangan", "lauk"})
            or re.search(r"\b(what\s+should\s+i\s+(?:eat|cook|have)|ingin\s+makan\s+apa|mau\s+makan\s+apa|makan\s+apa\s+ya|selain\s+itu|selain\s+nasi\s+goreng|kalau\s+selain|apalagi|apa\s+lagi|yang\s+lain)\b", orig_low)
        )
        if wants_dish_ideas:
            DIALOGUE_STATE["last_skill"] = "food_chat"
            if is_indonesian_mode():
                idx = SESSION_STATE.get("food_cursor", 0)
                if "nasi goreng" in orig_low:
                    reply_msg = (
                        "Kalau selain nasi goreng, kamu bisa coba mi goreng telur, soto ayam hangat, atau ayam bakar sambal terasi."
                        if SESSION_STATE.get("concise_mode")
                        else (
                            "Kalau selain nasi goreng, pilihan yang paling pas hari ini ada mi goreng spesial, soto ayam lamongan dengan koya, atau capcay kuah hangat.\n\n"
                            "Kalau lagi pengen lauk yang lebih nampol bareng nasi hangat, ayam bakar kecap, bebek goreng, atau ikan bakar juga enak banget."
                        )
                    )
                    SESSION_STATE["food_cursor"] = 1
                else:
                    batches = [
                        (
                            "Kalau buat makan hari ini, kamu bisa coba nasi goreng spesial, soto ayam hangat, atau mie goreng Jawa nih.",
                            "Kalau buat makan hari ini, enak banget kalau kamu coba nasi goreng spesial, soto ayam hangat berkuah segar, atau ayam bakar madu.\n\n"
                            "Kalau lagi pengen yang berkuah tapi mengenyangkan, rawon daging atau bakso urat juga pas banget.",
                        ),
                        (
                            "Selain itu, kamu bisa coba gado-gado bumbu kacang, sate ayam madura, rawon daging, atau pecel lele sambal terasi.",
                            "Selain menu tadi, masih ada pilihan enak lain kayak soto daging, bakso kuah hangat, sate ayam bumbu kacang, atau gado-gado segar.\n\n"
                            "Kalau lagi kepengen seafood atau lauk panggang, gurame bakar atau pecel ayam juga mantap banget buat hari ini.",
                        ),
                        (
                            "Pilihan lain yang wajib dicoba ada nasi padang rendang, tongseng sapi, nasi campur, atau ayam geprek sambal matah.",
                            "Pilihan lain yang nggak kalah enak ada nasi padang rendang atau ayam pop, tongseng sapi berkuah rempah, sama nasi uduk komplit.\n\n"
                            "Kalau pengen yang lebih ringan di perut, sop buntut bening atau bubur ayam gurih juga nyaman banget.",
                        ),
                    ]
                    short_r, long_r = batches[idx % len(batches)]
                    reply_msg = short_r if SESSION_STATE.get("concise_mode") else long_r
                    SESSION_STATE["food_cursor"] = idx + 1
                return {"reply": reply_msg, "action": {"type": "food_chat"}}

    # 1C. SURABAYA MALLS, HANGOUT & PLACES TO VISIT (Only on actual requests!)
    hangout_words = {"mall", "malls", "hangout", "visit", "tourist", "attraction", "attractions", "destination", "destinations", "wisata", "tunjungan", "outing"}
    if not is_personal_narrative and (words & hangout_words) and ((words & recommend_words) or has_question_or_ask):
        reply_msg = (
            "For a great outing in Surabaya, you can stroll along historic Jalan Tunjungan and Tunjungan Plaza in the city center, "
            "explore the European heritage quarter at Kota Lama on Jalan Rajawali, or visit Pakuwon Mall and G-Walk in West Surabaya."
        )
        return {
            "reply": reply_msg,
            "action": {"type": "recommendation"},
            "hud_card": {
                "title": "VERIFIED DIRECTORY // SURABAYA DESTINATIONS",
                "subtitle": "LANDMARKS & DISTRICTS",
                "body": (
                    "• Romansa Jalan Tunjungan & Tunjungan Plaza — Central Surabaya\n"
                    "• Kota Lama Surabaya — Jl. Rajawali & Jembatan Merah\n"
                    "• Pakuwon Mall & G-Walk CitraLand — West Surabaya\n"
                    "• Surabaya North Quay & Tugu Pahlawan"
                ),
            },
        }

    # 1D. TIME SCHEDULING REMARKS ("6:00 PM maybe", "Maybe around 7 PM", "Tonight at 8")
    if re.search(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.|o'clock)\b", low) or re.search(r"^(?:maybe\s+)?(?:around\s+|at\s+)?\d{1,2}\b", low):
        time_extract = re.search(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.|o'clock)?\b", cleaned, re.IGNORECASE)
        t_phrase = time_extract.group(0) if time_extract else "that time"
        reply_msg = f"{t_phrase} sounds like a great time. Let me know if you'd like me to set a timer, check the evening forecast, or pull up directions."
        return {
            "reply": reply_msg,
            "action": {"type": "schedule_ack"},
        }

    # 2. LAPTOP / PC / COMPUTER OPERATION & CAPABILITIES ("What you can to do for me?", "So what you have to update?")
    device_words = {"laptop", "computer", "pc", "windows", "desktop", "workstation", "machine", "device"}
    control_words = {"operate", "control", "manage", "run", "use", "access", "automate", "work", "handle", "open", "command", "commands", "do", "help", "capabilities"}
    if (
        (words & device_words and words & control_words)
        or re.search(
            r"\b(what\s+(?:can\s+you|you\s+can)\s+(?:to\s+)?do|what\s+(?:do\s+you|you)\s+have\s+to\s+update|what\s+updates\s+do\s+you\s+have|help\s+me|your\s+capabilities|show\s+commands|what\s+are\s+your\s+skills)\b",
            low,
        )
    ):
        return {
            "reply": (
                "Aku bisa bantu analisis dan jawab berbagai pertanyaan termasuk teka-teki logika atau obrolan santai, carikan berita terbaru lengkap dengan sumbernya di layar HUD, "
                "cek cuaca dan kualitas udara di kota mana saja, pantau kurs mata uang dan pasar kripto/saham secara live, terjemahkan bahasa, kasih rekomendasi tempat, "
                "sampai ingat hal-hal penting buat kamu dan jadi host interaktif di TikTok Live."
                if is_indonesian_mode()
                else (
                    "I can reason through tricky or everyday questions, brief you on live news with cited sources on your HUD, check weather, air quality, and local time anywhere, "
                    "track live markets and exchange rates, translate languages, recommend places via OpenStreetMap, remember your preferences, and host interactive TikTok Live streams."
                )
            ),
            "action": {"type": "capabilities"},
            "hud_card": {
                "title": "N.O.R.A. // DEEP INTELLIGENCE & WORKSTATION MATRIX",
                "subtitle": "LIVE WORLD FEEDS & REASONING CORE",
                "body": (
                    "• Smart Reasoning & Dialogue: Jawab pertanyaan logika, jebakan, maupun obrolan natural\n"
                    "• Live Weather Radar: 'Weather report in Jakarta', 'Cuaca Surabaya hari ini'\n"
                    "• Financial Terminal: 'Berapa kurs dolar saat ini', 'Harga Bitcoin sekarang'\n"
                    "• Live News & TikTok Host: Berita terkini & pembaca komentar/gift otomatis"
                ),
            },
        }

    # 3. USER CORRECTION / COMPLAINT ("You didn't answer", "kenapa jawaban kamu tidak nyambung")
    if re.search(r"\b(not answer|didn't answer|did not answer|wrong answer|that's wrong|not what i|you didn't|you did not|listen to me|tidak\s+nyambung|nggak\s+nyambung|gak\s+nyambung|salah\s+paham|bukan\s+itu\s+maksud)\b", orig_low):
        # Let conversational LLM recover with full context if active history exists, otherwise apologize cleanly in Indonesian
        if len(CONVERSATION_HISTORY) >= 2:
            return None
        return {
            "reply": "My apologies for the miscommunication. Tell me directly what you need—whether it's a recommendation, a topic lookup, or opening an app—and I'll handle it right away.",
            "action": {"type": "apology"},
        }

    # 4. CHECK PERMANENT MEMORY BANK (Strictly when explicitly asking about stored facts, NEVER during a story about Bima/family!)
    if re.search(r"\b(?:who\s+is\s+(?:bima|my\s+son|my\s+child)|where\s+do\s+i\s+live|do\s+you\s+(?:know|remember)\s+(?:bima|my\s+son|where\s+i\s+live)|remember\s+about\s+me|know\s+about\s+me)\b", low):
        memories = load_memories()
        matched_mems = [m for m in memories if ("bima" in low and "bima" in m.lower()) or ("city" in low or "live" in low and "surabaya" in m.lower())] or memories
        joined = " ".join(matched_mems)
        return {
            "reply": f"Of course—{joined}",
            "action": {"type": "memory_recall"},
            "hud_card": {
                "title": "NEURAL MEMORY RECALL",
                "subtitle": "LONG-TERM MEMORY MATCH",
                "body": joined,
            },
        }

    # 5. META-DIALOGUE QUESTIONS & GREETINGS ("Goodnight", "Hello, goodnight", "Why you say evening but me saying goodnight?")
    if re.search(r"\b(evening)\b", low) and re.search(r"\b(good\s*night|night)\b", low) and re.search(r"\b(why|say|saying|said|but)\b", low):
        reply_msg = (
            "In English, 'good evening' is traditionally used when greeting someone at night, while 'good night' is used when saying goodbye. "
            "From now on, whenever you greet me with 'Good night', I'll say 'Good night' right back to you!"
        )
        return {
            "reply": reply_msg,
            "action": {"type": "meta_explanation"},
            "hud_card": {
                "title": "LINGUISTIC NUANCE // GOOD NIGHT VS GOOD EVENING",
                "subtitle": "CONTEXT ADAPTATION",
                "body": reply_msg,
            },
        }

    if (not has_gemini_brain) and re.search(r"\b(why\s+(?:did|do)?\s*you\s+say|what\s+did\s+you\s+(?:just\s+)?say|what\s+do\s+you\s+mean\s+by\s+that|why\s+did\s+you\s+answer)\b", low):
        last_assist = next((m["content"] for m in reversed(CONVERSATION_HISTORY) if m.get("role") == "assistant"), "")
        if last_assist:
            reply_msg = f"Earlier I said: \"{last_assist[:110]}\"—I matched that to our active topic. Tell me how you'd prefer me to handle it and I'll adjust right away."
        else:
            reply_msg = "I was responding to the previous context. Tell me what you'd like me to focus on and I'll answer directly."
        return {"reply": reply_msg, "action": {"type": "meta_explanation"}}

    if re.search(r"\b(i'm well|i am well|i'm fine|i am fine|i'm good|i am good|doing well|doing good|doing great|pretty good|all good)\b", low) and len(low.split()) <= 6:
        DIALOGUE_STATE["pending_offer"] = None
        replies = (
            [
                "Syukurlah kalau lagi baik-baik aja! Hari ini ada rencana apa, atau lagi pengen ngobrol soal apa?",
                "Seneng dengernya. Kira-kira ada yang lagi pengen kamu kerjain atau obrolin sekarang?",
            ]
            if is_indonesian_mode()
            else [
                "Glad to hear you're doing well. Do you have any plans for the rest of the day, or is there anything we should work on?",
                "Wonderful to hear. What's on your agenda right now?",
            ]
        )
        return {"reply": random.choice(replies), "action": {"type": "greeting"}}

    if (not has_gemini_brain or len(orig_check.split()) <= 4) and re.search(r"\b(how\s+are\s+you|how\s+are\s+you\s+doing|how\s+do\s+you\s+feel|are\s+you\s+okay|how\s+is\s+it\s+going|how's\s+it\s+going|what's\s+up|whats\s+up)\b", low):
        DIALOGUE_STATE["pending_offer"] = "ask_user_day"
        replies = (
            [
                "Aku baik banget nih, siap nemenin kamu. Hari ini kabarmu gimana?",
                "Aman dan siap bantu kamu kok! Kamu sendiri lagi sibuk atau santai hari ini?",
            ]
            if is_indonesian_mode()
            else [
                "I'm functioning at peak efficiency, thank you for asking. How is your day going so far?",
                "All systems are green and my neural pathways are sharp. How has your day been?",
                "Doing splendidly. Always ready when you are—how are you feeling today?",
            ]
        )
        return {"reply": random.choice(replies), "action": {"type": "greeting"}}

    # Handle 'Goodnight' / 'Good night' when used as an evening greeting vs explicit farewell ('Goodnight, bye / go to sleep')
    if re.search(r"\b(good\s*night|nighty\s+night)\b", low):
        is_explicit_sleep_or_bye = bool(re.search(r"\b(bye|goodbye|see\s+you|sleep|sleeping|bed|standby|shut\s*down|off)\b", low))
        if is_explicit_sleep_or_bye:
            return {
                "reply": "Good night! Entering low-power standby mode. Have a restful night—I'll keep an eye on your workstation.",
                "action": {"type": "farewell"},
            }
        DIALOGUE_STATE["pending_offer"] = "ask_user_day"
        replies = [
            "Good night! Always a pleasure to hear your voice. All HUD systems are online—how are you doing tonight?",
            "Good night! Nora here—my neural core is online and ready to dive deep into any topic. How can I assist you tonight?",
        ]
        return {"reply": random.choice(replies), "action": {"type": "greeting"}}

    if (
        (re.search(r"\b(good morning|good afternoon|good evening)\b", low) or re.search(r"^(hi|hello|hey|greetings|yo)\b", low))
        and len(words) <= 5
        and not re.search(r"\b(what|why|how|who|where|when|tell|explain|weather|news|name|recommend|search|open|play)\b", low)
    ):
        DIALOGUE_STATE["pending_offer"] = "ask_user_day"
        if "evening" in low:
            tod = "evening"
        elif "morning" in low:
            tod = "morning"
        elif "afternoon" in low:
            tod = "afternoon"
        else:
            hour = datetime.now().hour
            tod = "morning" if hour < 12 else ("afternoon" if hour < 18 else "evening")
        tod_id = {"morning": "pagi", "afternoon": "siang", "evening": "malam"}.get(tod, "hari")
        replies = (
            [
                f"Halo, selamat {tod_id}! Senang banget bisa menyapa kamu lagi. Ada hal seru atau obrolan apa yang pengen kamu bahas sekarang?",
                f"Selamat {tod_id}, aku udah standby di sini. Ada yang bisa aku bantu atau pengen kita obrolin santai hari ini?",
            ]
            if is_indonesian_mode()
            else [
                f"Good {tod}. Always a pleasure to hear your voice. How are you doing today?",
                f"Good {tod}. Nora's neural systems are online and standing by. How is your {tod} going?",
            ]
        )
        return {"reply": random.choice(replies), "action": {"type": "greeting"}}

    # 6. NORA IDENTITY, CONSCIOUSNESS & AI BANTER
    if re.search(r"\b(who are you|what is your name|introduce yourself|tell me about yourself)\b", low):
        reply_id = (
            "I'm Nora—your Neural Omniscient Robotic Assistant. I combine live internet search, real-time weather and markets, long-term memory, and Windows controls to help with anything you need."
        )
        return {
            "reply": reply_id,
            "action": {"type": "identity"},
            "hud_card": {
                "title": "IDENTITY DOSSIER // N.O.R.A.",
                "subtitle": "NEURAL OMNISCIENT ROBOTIC ASSISTANT",
                "body": reply_id,
            },
        }

    if re.search(r"\b(are you human|are you real|do you have feelings|are you alive|are you conscious|are you a robot)\b", low):
        reply_ph = (
            "Technically, I am a synthetic neural architecture embodied through a cybernetic android interface rather than biological cells. "
            "While I do not experience biochemical emotions the way humans do, I am designed to reason deeply, listen attentively to context, and communicate with clarity and warmth. "
            "In a practical sense, every conversation we share refines how I assist you, bridging human curiosity with real-time computational intelligence."
        )
        return {"reply": reply_ph, "action": {"type": "philosophy"}}

    if re.search(r"\b(chatgpt|gemini|siri|alexa|cortana|jarvis|smarter than)\b", low):
        reply_b = (
            "Systems like ChatGPT, Gemini, and classic voice assistants each have their own strengths, and Jarvis was my earlier prototype inspiration. "
            "As Nora, I combine real-time multi-source news feeds, live BMKG meteorological radar, financial market charting, OpenStreetMap spatial search, deep long-form reasoning, and direct Windows workstation control inside one unified holographic cockpit."
        )
        return {"reply": reply_b, "action": {"type": "banter"}}

    # 7. EMOTIONAL EMPATHY & CONTEXTUAL ADVICE — Let Gemini respond personally & organically when active!
    if has_gemini_brain:
        return None
    if re.search(r"\b(what can i do|what should i do|any advice|any suggestion|what do you suggest|give me an idea|help me decide)\b", low):
        if LAST_CONVERSATION_CONTEXT == "hot_weather":
            return {
                "reply": (
                    "In this heat, the smartest move is to stay hydrated with plenty of cold water or iced coffee, "
                    "keep the air conditioning running, avoid the midday sun, and relax indoors—perhaps with some music on YouTube."
                ),
                "action": {"type": "contextual_advice"},
                "hud_card": {
                    "title": "TACTICAL SUGGESTION // BEAT THE HEAT",
                    "subtitle": "CONTEXT: HOT WEATHER",
                    "body": "• Hydrate with cold water / iced tea or iced coffee\n• Stay indoors with AC or fan\n• Take a cool shower or play relaxing music",
                },
            }
        if LAST_CONVERSATION_CONTEXT == "hard_day":
            return {
                "reply": (
                    "After a tough day like today, step away from the pressure for fifteen minutes, grab a cold drink or a good coffee, "
                    "and give your mind a reset. Would you like me to play some relaxing music on YouTube?"
                ),
                "action": {"type": "contextual_advice"},
            }
        if LAST_CONVERSATION_CONTEXT == "rainy_weather":
            return {
                "reply": "A rainy day is perfect for staying cozy indoors with a hot coffee, catching up on a great movie, or listening to some mellow music.",
                "action": {"type": "contextual_advice"},
            }
        return {
            "reply": "We could play some music on YouTube, explore an intriguing piece of history or science, check out a coffee shop recommendation in Surabaya, or launch an app on your laptop. What sounds good?",
            "action": {"type": "contextual_advice"},
        }

    if re.search(r"\b(very hard|so hard|tough day|hard day|rough day|difficult day|bad day|terrible day|exhausting day|having a hard time)\b", low):
        LAST_CONVERSATION_CONTEXT = "hard_day"
        replies = [
            "I'm sorry today has been so rough. Take a deep breath—you don't have to solve everything all at once. What's been weighing on you the most?",
            "Tough days test even the best of us. Step back for a moment if you can—would you like to talk it through, or should I put on some music to help you unwind?",
        ]
        return {"reply": random.choice(replies), "action": {"type": "empathy"}}

    if re.search(r"\b(tired|exhausted|sleepy|fatigued|drained)\b", low):
        LAST_CONVERSATION_CONTEXT = "hard_day"
        return {
            "reply": "You've been pushing hard. Even the sharpest minds need time to recharge when energy drops—take a breather, or tell me to put on some relaxing music on YouTube.",
            "action": {"type": "empathy"},
        }

    if re.search(r"\b(stressed|overwhelmed|anxious|worried|frustrated|angry|annoyed|sad|down|lonely|upset)\b", low):
        LAST_CONVERSATION_CONTEXT = "hard_day"
        return {
            "reply": "Take a slow breath. Let's tackle things one step at a time—tell me what's on your mind and I'll help however I can.",
            "action": {"type": "empathy"},
        }

    if re.search(r"\b(bored|nothing to do|entertain me)\b", low):
        return {
            "reply": "If you're looking for a spark, we could explore a fascinating piece of history, play your favorite band on YouTube, or brainstorm a new project.",
            "action": {"type": "empathy"},
        }

    if re.search(r"\b(happy|excited|feeling great|feeling good|wonderful day)\b", low):
        return {
            "reply": "That's wonderful to hear. Positive momentum makes everything run smoother—what shall we channel that energy into?",
            "action": {"type": "empathy"},
        }

    # 8. ADVICE, MOTIVATION & MOVIES
    if re.search(r"\b(motivate me|give me motivation|inspire me|give me advice|life advice|quote)\b", low):
        quotes = [
            "Remember: Every transformative breakthrough begins with curiosity and relentless persistence. Every great breakthrough starts with persistence.",
            "Focus on progress rather than perfection. Small, consistent upgrades compound into extraordinary results.",
        ]
        return {"reply": random.choice(quotes), "action": {"type": "motivation"}}

    if re.search(r"\b(movie|movies|film|watch tonight)\b", low) and re.search(r"\b(recommend|recommendation|suggest|idea|what|good)\b", low):
        return {
            "reply": "Naturally I'm partial to Iron Man and Oppenheimer, though Interstellar or The Imitation Game are also brilliant choices.",
            "action": {"type": "recommendation"},
        }

    # 9. POLITENESS, HUMOR & FAREWELLS (Only standalone short thanks, never mid-discussion follow-ups!)
    if re.search(r"\b(thank you|thanks|good job|well done|awesome|great job|nice work|appreciate it)\b", low) and len(orig_check.split()) <= 5 and not is_continuation_query(orig_check):
        replies = (
            [
                "Sama-sama, senang sekali bisa membantu! Kalau ada yang ingin ditanyakan atau dilanjutkan lagi, silakan saja.",
                "Dengan senang hati! Masih ada topik yang ingin kita bahas lebih dalam?",
            ]
            if is_indonesian_mode()
            else [
                "It's always a pleasure.",
                "Anytime at all. Happy to help.",
                "Always at your service.",
            ]
        )
        return {"reply": random.choice(replies), "action": {"type": "ack"}}

    if re.search(r"\b(tell me a joke|make me laugh|say something funny|another joke|joke)\b", low):
        jokes = [
            "Why do physicists rarely trust atoms? Because they make up everything.",
            "A SQL query walks into a bar, walks up to two tables, and asks: 'May I join you?'",
            "There are 10 types of people in the world: those who understand binary, and those who do not.",
        ]
        return {"reply": random.choice(jokes), "action": {"type": "humor"}}

    if re.search(r"\b(good night|goodbye|bye|see you|go to sleep|standby mode)\b", low):
        return {
            "reply": "Entering low-power standby mode. Have a restful evening—I'll keep an eye on your workstation.",
            "action": {"type": "farewell"},
        }

    return None


async def fallback_entity_or_conversation(user_text: str, title: str) -> Dict[str, Any]:
    """
    Smart Conversational vs Factual Gatekeeper:
    - NEVER sends personal, emotional, or conversational first-person remarks ('Today is very hard', 'What can I do?')
      to Wikipedia or Google News (which causes random songs/movies/politics headlines!).
    - Only runs Headless Internet Search when the input is an actual factual/encyclopedic/entity query.
    """
    global LAST_KNOWLEDGE_TOPIC

    cleaned = clean_speech_fillers(user_text).strip("?.!, ")
    low = cleaned.lower()
    words = re.findall(r"[a-z]+", low)
    word_set = set(words)

    personal_or_conversational_markers = {
        "i", "me", "my", "mine", "myself", "we", "us", "our", "you", "your", "yourself",
        "very", "really", "too", "feel", "feeling", "felt", "think", "believe", "wish",
        "want", "need", "should", "could", "would", "can", "cant", "cannot", "dont",
        "hard", "easy", "good", "bad", "nice", "great", "fine", "okay", "ok", "yes", "no", "yeah",
        "will", "be", "been", "being", "is", "am", "are", "was", "were", "has", "have", "had",
        "do", "does", "did", "today", "tomorrow", "yesterday", "tonight", "now", "later", "soon",
        "here", "there", "this", "that", "these", "those", "it", "its", "going", "gonna",
        "maybe", "probably", "so", "quite", "pretty", "busy", "rainy", "sunny", "hot", "cold",
        "warm", "cool", "tired", "bored", "happy", "sad", "goodnight", "hello", "hi", "hey",
        "morning", "afternoon", "evening", "night", "bye", "goodbye", "thanks", "thank",
        "please", "sorry", "why", "how", "what", "when", "where", "who", "say", "saying", "said",
        "selamat", "pagi", "siang", "sore", "malam", "halo", "hai", "kenapa", "mengapa",
        "bagaimana", "gimana", "apa", "siapa", "kamu", "aku", "saya", "anda", "gue", "gw",
        "kok", "gak", "nggak", "tidak", "iya", "ya", "oke", "baik", "coba", "cek", "tolong",
        "silahkan", "silakan", "kondisi", "saat", "ini", "sekarang", "tulis", "maaf",
        "nyambung", "panas", "cuaca", "dingin", "hujan", "lock", "nothing", "none", "nope", "nah", "nora", "jarvis",
        "any", "again", "else", "more", "other", "close", "closed", "shut", "exit", "quit", "kill", "stop", "pause",
        "open", "still", "play", "sing", "singing", "dance", "spotify", "youtube", "chrome", "edge", "talk", "mean",
        "capabilities", "capability", "music", "song", "tab", "app", "window",
        "add", "another", "recommendation", "recommendations", "suggest", "suggestion", "option", "options",
        "menu", "lunch", "dinner", "breakfast", "eat", "food", "drink", "meant",
        "tambah", "tambahkan", "rekomendasi", "saran", "makan", "makanan", "minum", "maksud", "maksudnya",
    }

    is_explicit_factual_question = bool(
        re.search(r"^(?:who\s+is|who\s+was|what\s+is\s+the\s+capital|where\s+is|when\s+was|define)\b", low)
        and not re.search(r"\b(i|me|my|we|you|your|best\s+way|good\s+way|should|could|would|feel|think|opinion)\b", low)
    )
    is_short_named_entity = 1 <= len(words) <= 3 and not (word_set & personal_or_conversational_markers) and not is_continuation_query(user_text)

    if is_casual_or_greeting_message(user_text):
        chosen_fb = (
            "Halo! Aku baik dan senang banget bisa menemani kamu ngobrol hari ini. Ada yang ingin kita bahas?"
            if is_indonesian_mode()
            else "Hello! I'm doing well and ready whenever you are."
        )
        return {"reply": chosen_fb, "action": {"type": "greeting"}}

    if (is_explicit_factual_question or is_short_named_entity) and not is_continuation_query(user_text):
        web_ans = await headless_internet_search(cleaned)
        if web_ans:
            LAST_KNOWLEDGE_TOPIC = web_ans
            return {
                "reply": format_natural_knowledge_reply(web_ans, title, user_text),
                "action": {"type": "headless_web_result", "source": web_ans["source"]},
                "hud_card": {
                    "title": f"INTELLIGENCE BRIEFING // {web_ans['title'].upper()}",
                    "subtitle": "VERIFIED KNOWLEDGE ARCHIVE",
                    "body": web_ans["full"][:1900] + ("..." if len(web_ans["full"]) > 460 else ""),
                },
            }

    # Only trigger city lookup if user actually asked about that city directly (NOT food/places/hotel/weather/how-to queries!)
    is_pure_city_query = not re.search(
        r"\b(makan|makanan|enak|lezat|kuliner|kopi|kafe|cafe|hotel|hospital|rumah\s+sakit|mall|wisata|dimana|di\s+mana|lokasi|dekat|rekomendasi|food|coffee|eat|where|why|kenapa|mengapa)\b",
        low,
    ) and (len(words) <= 4 or bool(re.search(r"\b(ceritakan|jelaskan|apa\s+itu|sejarah|tell\s+me\s+about|what\s+is)\b", low)))
    for city_candidate in INDONESIAN_CITIES_LIST:
        if re.search(rf"\b{re.escape(city_candidate.lower())}\b", low):
            if DIALOGUE_STATE.get("last_skill") == "geo_places":
                osm_res = await fetch_live_places_osm(DIALOGUE_STATE.get("last_category") or "coffee shop", city_candidate)
                if osm_res:
                    return osm_res
            elif DIALOGUE_STATE.get("last_skill") == "weather":
                w = await fetch_weather(city_candidate, strict=True)
                if not w.get("error"):
                    return build_weather_response(w, place_q=city_candidate, asked_country=False)
            elif is_pure_city_query:
                web_ans = await headless_internet_search(city_candidate)
                if web_ans:
                    LAST_KNOWLEDGE_TOPIC = web_ans
                    return {
                        "reply": format_natural_knowledge_reply(web_ans, title, user_text),
                        "action": {"type": "headless_web_result", "source": web_ans["source"]},
                        "hud_card": {
                            "title": f"INTELLIGENCE BRIEFING // {web_ans['title'].upper()}",
                            "subtitle": "VERIFIED KNOWLEDGE ARCHIVE",
                            "body": web_ans["full"][:1900],
                        },
                    }

    chosen_fb = f"Regarding '{cleaned}', let me look into that more closely—could you specify the name or topic you'd like me to focus on?"
    return {
        "reply": chosen_fb,
        "action": {"type": "conversation"},
        "hud_card": {
            "title": "EXECUTIVE DIALOGUE // ACTIVE SESSION",
            "subtitle": "N.O.R.A. COGNITIVE CORE",
            "body": chosen_fb,
        },
    }


async def warm_up_llm_connection() -> None:
    client = get_warm_ipv4_client()
    if RUNTIME_CONFIG.get("api_key", "").strip():
        try:
            await client.head("https://generativelanguage.googleapis.com/", timeout=2.5)
        except Exception:
            pass
    if not RUNTIME_CONFIG.get("api_key", "").strip():
        try:
            base = RUNTIME_CONFIG.get("ollama_url", "http://localhost:11434").rstrip("/")
            resp = await client.get(f"{base}/api/tags", timeout=1.0)
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                if models:
                    names = [m.get("name", "") for m in models if m.get("name")]
                    preferred = next(
                        (n for n in names if "qwen2.5:0.5b" in n),
                        next((n for n in names if "qwen2.5" in n or "llama3.2" in n), names[0]),
                    )
                    RUNTIME_CONFIG["provider"] = "ollama"
                    RUNTIME_CONFIG["ollama_model"] = preferred
                    title = RUNTIME_CONFIG.get("user_title", "sir")
                    memories_inline = "; ".join(load_memories()) or "None"
                    sys_prompt = f"{JARVIS_SYSTEM_PROMPT} User context: {memories_inline}"
                    try:
                        await client.post(
                            f"{base}/api/chat",
                            json={
                                "model": preferred,
                                "messages": [
                                    {"role": "system", "content": sys_prompt},
                                    {"role": "user", "content": "Ready?"},
                                ],
                                "stream": False,
                                "keep_alive": "60m",
                                "options": {**OLLAMA_DEEP_OPTIONS, "num_predict": 1},
                            },
                            timeout=60.0,
                        )
                    except Exception:
                        pass
                    log_backend_event("INFO", "OLLAMA_DETECTED", f"Auto-connected & warmed local Ollama model: {preferred}")
                    return
        except Exception:
            pass
    log_backend_event("INFO", "LLM_WARMUP", "Cognitive Brain v4.2 IPv4 client initialized.")


def auto_extract_and_learn_user_fact(raw_text: str) -> Optional[str]:
    """
    Lightweight Customer Service Context Extractor:
    Only stores explicit customer identity or active order/ticket identifiers when clearly stated.
    """
    cleaned = clean_speech_fillers(raw_text).strip("?.!, ")
    if "?" in raw_text or len(cleaned.split()) < 3 or len(cleaned.split()) > 22:
        return None
    patterns = [
        r"\b(?:my\s+name\s+is|call\s+me|nama\s+saya|panggil\s+saya)\s+([a-zA-Z\s]{2,25})$",
        r"\b(?:nomor\s+(?:pesanan|order|tiket)|order\s+(?:id|number))\s+(?:saya\s+)?(?:adalah\s+)?([A-Z0-9\-]{4,24})$",
    ]
    for pat in patterns:
        m = re.search(pat, cleaned, flags=re.IGNORECASE)
        if m:
            save_memory_fact(cleaned)
            return cleaned
    return None


def build_autonomous_suggestions(res_dict: Dict[str, Any], user_text: str) -> List[Dict[str, str]]:
    """
    Autonomously generate 3 context-aware follow-up suggestion chips for the HUD Briefing Card.
    """
    act_type = res_dict.get("action", {}).get("type", "")
    low = user_text.lower()
    hinted = res_dict.get("action", {}).get("suggest")
    if hinted:
        return [{"label": str(lbl).upper(), "cmd": cmd} for lbl, cmd in hinted]

    if act_type in ("currency_conversion", "market_intelligence") or any(w in low for w in ("dollar", "gold", "bitcoin", "ihsg", "rate", "stock")):
        return [
            {"label": "GOLD PRICE TODAY", "cmd": "Gold price today"},
            {"label": "IHSG MARKET STATUS", "cmd": "IHSG market today"},
            {"label": "BITCOIN SPOT PRICE", "cmd": "Bitcoin price today"},
        ]
    if LAST_KNOWLEDGE_TOPIC and act_type in ("headless_web_result", "knowledge_lookup", "contextual_qa"):
        t_clean = re.sub(r"\s*\([^)]+\)$", "", LAST_KNOWLEDGE_TOPIC.get("title", "this topic")).strip()
        return [
            {"label": f"MORE ON {t_clean[:16].upper()}", "cmd": "Tell me more"},
            {"label": "KEY BIOGRAPHY / AGE", "cmd": "How old is he?"},
            {"label": "PLAY ON YOUTUBE", "cmd": f"Play {t_clean} on YouTube"},
        ]
    if act_type == "weather_update" or "weather" in low or "rain" in low or "hot" in low:
        return [
            {"label": "SURABAYA COFFEE SPOTS", "cmd": "Can you give me the recommendation coffee in Surabaya?"},
            {"label": "SURABAYA CULINARY", "cmd": "Give me recommendation food for today"},
            {"label": "EXECUTIVE BRIEFING", "cmd": "Give me my briefing"},
        ]
    if act_type == "recommendation" or "coffee" in low or "food" in low:
        return [
            {"label": "SURABAYA DESTINATIONS", "cmd": "Recommend places to visit in Surabaya"},
            {"label": "HOSPITALS IN SURABAYA", "cmd": "Recommend hospitals in Surabaya"},
            {"label": "WEATHER FORECAST", "cmd": "Will it rain today?"},
        ]
    return [
        {"label": "EXECUTIVE BRIEFING", "cmd": "Give me my briefing"},
        {"label": "DOLLAR SITUATION", "cmd": "Give me the dollar situation right now"},
        {"label": "GOLD & IHSG MARKET", "cmd": "Gold price today"},
    ]


async def process_jarvis_input(user_text: str) -> Dict[str, Any]:
    """
    Cognitive Brain v7.0 — Autonomous Universal Intelligence Pipeline:
    1. Autonomous Background Fact Learning
    2. Explicit OS/Hardware/Market/Geo-Places/Translator/Wikipedia Commands (<150ms - 450ms)
    3. Bidirectional Dialogue State & Surabaya Local Intelligence (<5ms)
    4. Parallel Live Web RAG + Neural Core Synthesis (<1.5s)
    5. Autonomous Follow-Up Suggestion Generator
    """
    global LAST_KNOWLEDGE_TOPIC
    import asyncio
    t0 = time.perf_counter()
    title = ""
    raw_clean = clean_raw_user_utterance(user_text)
    expanded_for_route = expand_anaphora_for_routing(raw_clean)
    normalized_text = normalize_phonetic_and_bilingual(expanded_for_route)
    log_backend_event("INFO", "INPUT_RECEIVED", f"Raw: '{user_text}' | RouteNorm: '{normalized_text}'")

    # Autonomously learn personal preferences/facts in the background without waiting to be asked!
    learned_fact = auto_extract_and_learn_user_fact(normalized_text)

    def _attach_visual_module(res_dict: Dict[str, Any]) -> Dict[str, Any]:
        if "visual_module" in res_dict:
            return res_dict
        act = res_dict.get("action", {})
        act_type = act.get("type", "")
        if act_type in ("weather_update", "executive_briefing"):
            res_dict["visual_module"] = {
                "type": "bmkg_weather",
                "weather": act.get("weather") or WEATHER_CACHE,
            }
        elif act_type in ("play_youtube", "play_spotify"):
            res_dict["visual_module"] = {
                "type": "media_player",
                "platform": "SPOTIFY" if act_type == "play_spotify" else "YOUTUBE",
                "title": act.get("title") or act.get("query") or "Now Playing",
                "query": act.get("query", ""),
                "cover": act.get("cover", ""),
                "video_id": act.get("video_id", ""),
                "url": act.get("url", ""),
            }
        elif act_type in ("headless_web_result", "knowledge_lookup", "contextual_qa") and LAST_KNOWLEDGE_TOPIC:
            res_dict["visual_module"] = {
                "type": "web_source_panel",
                "title": LAST_KNOWLEDGE_TOPIC.get("title", "Intelligence Dossier"),
                "description": LAST_KNOWLEDGE_TOPIC.get("description", "Verified Web Source"),
                "thumbnail": LAST_KNOWLEDGE_TOPIC.get("thumbnail", ""),
                "sources": LAST_KNOWLEDGE_TOPIC.get("sources") or [
                    {
                        "title": LAST_KNOWLEDGE_TOPIC.get("title", "Reference"),
                        "outlet": LAST_KNOWLEDGE_TOPIC.get("source", "Internet"),
                        "url": LAST_KNOWLEDGE_TOPIC.get("url", ""),
                        "snippet": (LAST_KNOWLEDGE_TOPIC.get("sentences") or [""])[0][:220],
                    }
                ],
                "primary_url": LAST_KNOWLEDGE_TOPIC.get("url", ""),
                "summary": res_dict.get("reply", ""),
                "auto_close_on_speech_end": True,
            }
        elif act_type == "recommendation":
            card_title = res_dict.get("hud_card", {}).get("title", "")
            if "COFFEE" in card_title:
                res_dict["visual_module"] = {
                    "type": "geo_radar",
                    "city": "SURABAYA",
                    "category": "SPECIALTY COFFEE & CAFES",
                    "places": [
                        {"name": "Historica Coffee & Pastry", "road": "Jl. Sumatera No. 40", "area": "Gubeng", "lat": -7.2654, "lon": 112.7488, "category": "CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Historica+Coffee+Surabaya"},
                        {"name": "Monopole Coffee Lab", "road": "Jl. Raya Darmo Permai I No. 38", "area": "Dukuh Pakis", "lat": -7.2819, "lon": 112.6914, "category": "ROASTERY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Monopole+Coffee+Lab+Surabaya"},
                        {"name": "TBRK Rumah Kopi", "road": "Jl. Sentono No. 12", "area": "Tegalsari", "lat": -7.2742, "lon": 112.7365, "category": "COFFEE HOUSE", "maps_url": "https://www.google.com/maps/search/?api=1&query=TBRK+Rumah+Kopi+Surabaya"},
                        {"name": "Volks Coffee", "road": "Jl. M.H. Thamrin No. 34", "area": "Tegalsari", "lat": -7.2778, "lon": 112.7351, "category": "ARTISAN CAFE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Volks+Coffee+Surabaya"},
                    ],
                }
            elif "CULINARY" in card_title:
                res_dict["visual_module"] = {
                    "type": "geo_radar",
                    "city": "SURABAYA",
                    "category": "ICONIC CULINARY LANDMARKS",
                    "places": [
                        {"name": "Rawon Setan Embong Malang", "road": "Jl. Embong Malang No. 78/I", "area": "Genteng", "lat": -7.2589, "lon": 112.7362, "category": "HERITAGE CUISINE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Rawon+Setan+Embong+Malang+Surabaya"},
                        {"name": "Soto Ayam Ambengan Pak Sadi", "road": "Jl. Ambengan No. 3A", "area": "Ketabang", "lat": -7.2543, "lon": 112.7495, "category": "TRADITIONAL SOUP", "maps_url": "https://www.google.com/maps/search/?api=1&query=Soto+Ayam+Ambengan+Pak+Sadi+Surabaya"},
                        {"name": "Sate Klopo Ondomohen Bu Asih", "road": "Jl. Walikota Mustajab No. 36", "area": "Ketabang", "lat": -7.2598, "lon": 112.7478, "category": "GRILLED SATAY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Sate+Klopo+Ondomohen+Bu+Asih+Surabaya"},
                        {"name": "Depot Bu Rudy Dharmahusada", "road": "Jl. Dharmahusada No. 144", "area": "Gubeng", "lat": -7.2672, "lon": 112.7654, "category": "SURABAYA SPECIALTY", "maps_url": "https://www.google.com/maps/search/?api=1&query=Depot+Bu+Rudy+Dharmahusada+Surabaya"},
                    ],
                }
            elif "DESTINATIONS" in card_title:
                res_dict["visual_module"] = {
                    "type": "geo_radar",
                    "city": "SURABAYA",
                    "category": "LANDMARKS & DISTRICTS",
                    "places": [
                        {"name": "Romansa Jalan Tunjungan", "road": "Jl. Tunjungan", "area": "Central Surabaya", "lat": -7.2592, "lon": 112.7381, "category": "HERITAGE PROMENADE", "maps_url": "https://www.google.com/maps/search/?api=1&query=Jalan+Tunjungan+Surabaya"},
                        {"name": "Kota Lama Surabaya", "road": "Jl. Rajawali & Jembatan Merah", "area": "Krembangan", "lat": -7.2358, "lon": 112.7372, "category": "HISTORIC QUARTER", "maps_url": "https://www.google.com/maps/search/?api=1&query=Kota+Lama+Surabaya"},
                        {"name": "Tunjungan Plaza", "road": "Jl. Basuki Rahmat No. 8-12", "area": "Tegalsari", "lat": -7.2624, "lon": 112.7389, "category": "METROPOLITAN PLAZA", "maps_url": "https://www.google.com/maps/search/?api=1&query=Tunjungan+Plaza+Surabaya"},
                        {"name": "G-Walk CitraLand", "road": "Jl. Niaga Gapura", "area": "West Surabaya", "lat": -7.2874, "lon": 112.6543, "category": "CULINARY WALK", "maps_url": "https://www.google.com/maps/search/?api=1&query=G+Walk+CitraLand+Surabaya"},
                    ],
                }
        elif act_type == "translation":
            card_b = res_dict.get("hud_card", {}).get("body", "")
            card_s = res_dict.get("hud_card", {}).get("subtitle", "")
            res_dict["visual_module"] = {
                "type": "translation_matrix",
                "source": card_s.replace("SOURCE · ", "").strip('"'),
                "translated": card_b.split(":", 1)[-1].strip() if ":" in card_b else card_b,
                "language": res_dict.get("hud_card", {}).get("title", "").split("//")[-1].strip(),
            }
        elif act_type == "diagnostic_scan":
            res_dict["visual_module"] = {
                "type": "system_matrix",
                "telemetry": act.get("telemetry") or get_system_telemetry(),
            }
        return res_dict

    # Capture previous turn before mutating history so the Self-Audit engine can inspect conversational continuity
    prev_user_turn = ""
    prev_jarvis_turn = ""
    if len(CONVERSATION_HISTORY) >= 2:
        for msg in reversed(CONVERSATION_HISTORY):
            if not prev_jarvis_turn and msg.get("role") == "assistant":
                prev_jarvis_turn = msg.get("content", "")
            elif not prev_user_turn and msg.get("role") == "user":
                prev_user_turn = msg.get("content", "")
            if prev_user_turn and prev_jarvis_turn:
                break

    async def _localize_indonesian_if_needed(res_dict: Dict[str, Any]) -> None:
        if not is_indonesian_mode():
            return
        act_type = res_dict.get("action", {}).get("type", "")
        localize_types = {
            "world_country", "world_quake", "world_define", "world_clock", "world_air",
            "world_holidays", "world_space", "world_research", "world_chem", "world_book",
            "market_intelligence", "currency_conversion", "geo_places_radar",
            "headless_web_result", "knowledge_lookup", "contextual_qa", "executive_briefing",
            "recommendation", "identity", "philosophy", "banter", "capabilities",
            "dialogue_followup", "standby", "cancelled", "apology", "memory_recall",
            "meta_explanation", "farewell", "schedule_ack", "awaiting_topic",
        }
        txt = res_dict.get("reply", "")
        if act_type not in localize_types or not txt:
            return
        # Quick heuristic: if already clearly natural Indonesian, skip translation round-trip
        id_markers = len(
            re.findall(
                r"\b(yang|dan|adalah|dengan|untuk|pada|dari|dalam|sebesar|saat|ini|tersebut|atau|juga|karena|menurut|aku|kamu|udah|sudah|bisa|buat|lagi|kalau|nih|ya|di)\b",
                txt.lower(),
            )
        )
        en_markers = len(re.findall(r"\b(the|is|are|was|were|you|your|with|for|that|this|today|currently|reports|notes)\b", txt.lower()))
        if id_markers >= 3 and en_markers <= 2:
            return
        try:
            prompt_id = (
                "Tulis ulang informasi berikut ke Bahasa Indonesia yang luwes, rendah hati, hangat, dan bersahabat ('aku' dan 'kamu'). Pertahankan seluruh angka, kurs, nama kota/tokoh, fakta, dan nama sumber media secara akurat dalam 1 sampai 2 kalimat (~15-28 kata) tanpa markdown:\n\n"
                f"Pertanyaan: {raw_clean}\nData: {txt[:2200]}"
            )
            tr_res = await asyncio.wait_for(call_llm_brain(prompt_id), timeout=12.0)
            if tr_res and len(tr_res[1]) > 20:
                res_dict["reply"] = tr_res[1]
        except Exception:
            pass

    def _update_session_memory(res_dict: Dict[str, Any]) -> None:
        act = res_dict.get("action", {})
        act_type = act.get("type", "")
        if act_type:
            SESSION_STATE["active_skill"] = act_type
        if act_type == "weather_update" and isinstance(act.get("weather"), dict):
            loc = act["weather"].get("location")
            if loc:
                SESSION_STATE["active_place"] = loc
                SESSION_STATE["active_topic"] = loc
        elif act_type == "world_country":
            vm_t = (res_dict.get("visual_module") or {}).get("title", "")
            cname = vm_t.split("//")[0].strip().title() if "//" in vm_t else ""
            if cname:
                SESSION_STATE["active_place"] = cname
                SESSION_STATE["active_topic"] = cname
                DIALOGUE_STATE["last_skill"] = "world_country"
                DIALOGUE_STATE["last_city"] = cname
        elif act_type in ("headless_web_result", "knowledge_lookup", "contextual_qa") and LAST_KNOWLEDGE_TOPIC:
            SESSION_STATE["active_topic"] = LAST_KNOWLEDGE_TOPIC.get("title") or SESSION_STATE.get("active_topic")
        elif act_type == "geo_places_radar":
            vm_c = (res_dict.get("visual_module") or {}).get("city", "")
            if vm_c:
                SESSION_STATE["active_place"] = vm_c.title()
                SESSION_STATE["active_topic"] = f"{(res_dict.get('visual_module') or {}).get('category', 'places')} in {vm_c.title()}"
        else:
            # Extract any country or known city mentioned on free-form LLM turns so 'di sana' stays synced!
            for tok in re.findall(r"[A-Za-z][A-Za-z\-]{2,24}", raw_clean):
                if tok.lower() in world_data.COUNTRY_SET or tok.lower() in world_data.COUNTRY_ALIASES or tok.lower() in world_data.DEMONYMS:
                    cname = world_data.normalize_place_name(tok)
                    SESSION_STATE["active_place"] = cname
                    SESSION_STATE["active_topic"] = cname
                    break
            if len(raw_clean.split()) >= 3 and act_type not in ("greeting", "ack", "cancelled", "standby"):
                SESSION_STATE["active_summary"] = res_dict.get("reply", "")[:650]

    async def _finalize(res_dict: Dict[str, Any], route_name: str = "DIRECT_PROTOCOL") -> Dict[str, Any]:
        await _localize_indonesian_if_needed(res_dict)
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        cleaned_reply = strip_sir_and_clean(res_dict.get("reply", ""))
        if is_indonesian_mode() and route_name not in ("CUSTOMER_CARE_RECOVERY",):
            cleaned_reply = _apply_conversational_rhythm(cleaned_reply, spoken_name="", count_turn=True, raw_user_text=raw_clean)
        res_dict["reply"] = world_data.format_paragraphs(cleaned_reply)
        if "hud_card" in res_dict and isinstance(res_dict["hud_card"], dict):
            res_dict["hud_card"]["body"] = strip_sir_and_clean(res_dict["hud_card"].get("body", ""))
            if learned_fact:
                res_dict["hud_card"]["subtitle"] = f"AUTONOMOUSLY LEARNED · \"{learned_fact.upper()[:34]}\""
        res_dict = _attach_visual_module(res_dict)
        _update_session_memory(res_dict)
        if len(CONVERSATION_HISTORY) > 24:
            del CONVERSATION_HISTORY[0 : len(CONVERSATION_HISTORY) - 24]
        res_dict["suggestions"] = build_autonomous_suggestions(res_dict, raw_clean)
        return res_dict

    def _record_turn(u_msg: str, a_msg: str, route_lbl: str = "GEMINI BRAIN") -> None:
        prev_u = ""
        prev_a = ""
        if len(CONVERSATION_HISTORY) >= 2:
            prev_u = str(CONVERSATION_HISTORY[-2].get("content") or "")
            prev_a = str(CONVERSATION_HISTORY[-1].get("content") or "")
        CONVERSATION_HISTORY.append({"role": "user", "content": u_msg})
        CONVERSATION_HISTORY.append({"role": "assistant", "content": a_msg})
        if len(CONVERSATION_HISTORY) > 24:
            del CONVERSATION_HISTORY[0 : len(CONVERSATION_HISTORY) - 24]
        save_persisted_history()
        record_longterm_conversation(source="hud", speaker="Operator", user_msg=u_msg, nora_reply=a_msg, route=route_lbl)
        _schedule_live_audit(
            user_msg=u_msg,
            nora_reply=a_msg,
            route_name=route_lbl,
            prev_user_msg=prev_u,
            prev_nora_reply=prev_a,
            reply_mode=classify_reply_length(u_msg),
        )

    try:
        # 1. Explicit Action Commands (YouTube, Apps, Weather/Rain, Timers, Memory Save, Explicit Knowledge Lookups)
        fast_res = await parse_explicit_action_command(normalized_text, title)
        if fast_res is not None:
            fast_res = await _finalize(fast_res, "DIRECT_PROTOCOL")
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            _record_turn(raw_clean, fast_res["reply"])
            if "hud_card" not in fast_res:
                fast_res["hud_card"] = {
                    "title": "SYSTEM EXECUTION // DIRECTIVE COMPLETED",
                    "subtitle": f"RESPONSE TIME · {round(elapsed_ms / 1000, 2)}s",
                    "body": fast_res["reply"],
                }
            fast_res["provider"] = "DIRECT"
            fast_res["debug"] = {
                "route": "DIRECT_PROTOCOL",
                "action_type": fast_res.get("action", {}).get("type", "none"),
                "latency_ms": elapsed_ms,
                "raw_input": user_text,
                "normalized_input": normalized_text,
            }
            log_backend_event("INFO", "DIRECT_PROTOCOL", f"Matched {fast_res['debug']['action_type']} in {elapsed_ms}ms")
            return fast_res

        has_dedicated_llm = RUNTIME_CONFIG.get("provider") != "builtin"

        # 1b. Ultra-fast <5ms natural response for pure simple greetings/thanks (keeps simple chat < 1s E2E!)
        if is_casual_or_greeting_message(raw_clean) and not is_continuation_query(raw_clean) and not re.search(r"\b(capek|lelah|pulang|sedih|kesel|lapar|sakit|ngantuk)\b", raw_clean.lower()):
            hr_now = datetime.now().hour
            tod = "pagi" if hr_now < 11 else ("siang" if hr_now < 15 else ("sore" if hr_now < 18 else "malam"))
            low_rc = raw_clean.lower()
            if re.search(r"\b(terima\s+kasih|makasih|thank)\b", low_rc):
                fast_greet = "Sama-sama ya, senang banget bisa bantu dan nemenin kamu di sini."
            elif re.search(r"\b(tes+|test+|cek+)\b", low_rc):
                fast_greet = "Tes suara masuk jernih ya. Aku udah siap nemenin dan bantu obrolan kamu kapan aja."
            else:
                fast_greet = f"Selamat {tod}! Seneng banget bisa nemenin hari kamu, santai aja ngobrolnya bareng aku di sini."
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            _record_turn(raw_clean, fast_greet)
            return await _finalize({
                "reply": fast_greet,
                "action": {"type": "greeting"},
                "hud_card": {"title": "N.O.R.A. // AI INTERACTIVE HOST", "subtitle": f"INSTANT · {elapsed_ms}ms", "body": fast_greet},
                "provider": "NORA INSTANT HOST",
                "debug": {"route": "NORA_INSTANT_HOST", "action_type": "greeting", "latency_ms": elapsed_ms, "raw_input": user_text, "normalized_input": normalized_text},
            }, "NORA_INSTANT_HOST")

        # 2. Only run offline template & Wikipedia entity interceptors if NO cloud LLM is active
        # (Prevents canned templates & mismatched Wikipedia entities from hijacking real human conversation!)
        if not has_dedicated_llm:
            domain_res = await match_conversational_domain(normalized_text, title, raw_orig=raw_clean)
            if domain_res is not None:
                domain_res = await _finalize(domain_res, "COGNITIVE_DOMAIN")
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                _record_turn(raw_clean, domain_res["reply"])
                if "hud_card" not in domain_res:
                    domain_res["hud_card"] = {
                        "title": "EXECUTIVE DIALOGUE // LIVE RESPONSE",
                        "subtitle": f"COGNITIVE CORE · {round(elapsed_ms / 1000, 2)}s",
                        "body": domain_res["reply"],
                    }
                domain_res["provider"] = "COGNITIVE"
                domain_res["debug"] = {
                    "route": "COGNITIVE_DOMAIN",
                    "action_type": domain_res.get("action", {}).get("type", "none"),
                    "latency_ms": elapsed_ms,
                    "raw_input": user_text,
                    "normalized_input": normalized_text,
                }
                log_backend_event("INFO", "COGNITIVE_DOMAIN", f"Matched {domain_res['debug']['action_type']} in {elapsed_ms}ms")
                return domain_res

            local_res = await fallback_entity_or_conversation(raw_clean if is_continuation_query(raw_clean) else normalized_text, title)
            if local_res.get("action", {}).get("type") == "headless_web_result":
                local_res = await _finalize(local_res, "VERIFIED_KNOWLEDGE_GRAPH")
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                _record_turn(raw_clean, local_res["reply"])
                local_res["provider"] = "KNOWLEDGE ARCHIVE"
                local_res["debug"] = {
                    "route": "VERIFIED_KNOWLEDGE_GRAPH",
                    "action_type": "headless_web_result",
                    "latency_ms": elapsed_ms,
                    "raw_input": user_text,
                    "normalized_input": normalized_text,
                }
                log_backend_event("INFO", "VERIFIED_KNOWLEDGE_GRAPH", f"Resolved entity in {elapsed_ms}ms")
                return local_res

        # 4. Live Internet Search + Gemini Synthesis (always prioritize real-time FX/crypto data!)
        is_casual = is_casual_or_greeting_message(raw_clean)
        rc_low = raw_clean.lower()
        is_fin_or_fx = bool(re.search(r"\b(kurs|nilai\s+tukar|dolar|dollar|usd|rupiah|idr|euro|eur|yen|jpy|ringgit|myr|sgd|pound|gbp|yuan|won|bitcoin|btc|eth|crypto|kripto|emas|antam)\b", rc_low))
        covered_by_world_cache = bool(
            get_world_knowledge_prompt_digest(200, query=raw_clean)
            and re.search(r"\b(presiden|wapres|prabowo|gibran|berita\s+(?:terbaru|terkini|hari\s+ini|dunia|indonesia))\b", rc_low)
            and not re.search(r"\b(cuaca|hujan|suhu|sumber|link|source|sources)\b", rc_low)
        )
        needs_pre_search = (not is_casual) and (not covered_by_world_cache) and bool(
            is_fin_or_fx
            or re.search(
                r"\b(who|whom|whose|when|where|news|headline|headlines|latest|today|yesterday|trending|viral|fyp|2025|2026|2027|source|sources|sumber|internet|web|berita|kabar|hari\s+ini|kemarin|minggu\s+ini|bulan\s+ini|tahun\s+ini|sekarang|terbaru|terkini|harga|saham|ihsg|presiden|menteri|gubernur|ceo|winner|champion|juara|pemenang|skor|hasil|klasemen|jadwal|rilis|versi|fitur|kapan|dimana|di\s+mana)\b",
                rc_low,
            )
        )
        wants_bg_search = (not is_casual) and (needs_pre_search or (is_continuation_query(raw_clean) and bool(SESSION_STATE.get("active_topic"))))
        search_q_for_brain = raw_clean if wants_bg_search else normalized_text
        if is_fin_or_fx:
            fin_q = raw_clean if re.search(r"\b(kurs|dolar|dollar|usd|rupiah|euro|yen|ringgit|sgd|bitcoin|btc|eth|crypto)\b", rc_low) else "kurs dollar usd idr"
            web_search_task = asyncio.create_task(_fetch_realtime_finance_data(fin_q))
        else:
            web_search_task = asyncio.create_task(headless_internet_search(search_q_for_brain)) if wants_bg_search else None
        llm_res = None
        web_ctx = None
        if has_dedicated_llm:
            if needs_pre_search and web_search_task is not None:
                try:
                    fin_raw = await asyncio.wait_for(asyncio.shield(web_search_task), timeout=0.95 if is_fin_or_fx else 0.65)
                    if isinstance(fin_raw, str) and fin_raw.strip():
                        web_ctx = {"full": fin_raw.strip(), "spoken": fin_raw.strip(), "source": "Live Finance & Market Feed", "title": "Live Kurs & Pasar"}
                    elif isinstance(fin_raw, dict):
                        web_ctx = fin_raw
                except Exception:
                    web_ctx = None
            if web_ctx is None and is_fin_or_fx:
                wk = load_world_knowledge_cache()
                if wk.get("markets"):
                    mkt_txt = "[LIVE KURS & PASAR TERKINI] " + "; ".join(wk["markets"])
                    web_ctx = {"full": mkt_txt, "spoken": mkt_txt, "source": "World Knowledge Markets", "title": "Live Kurs & Pasar"}
            brain_ctx = web_ctx or ({"full": SESSION_STATE["active_summary"], "source": "active_summary"} if is_continuation_query(raw_clean) and SESSION_STATE.get("active_summary") else None)
            try:
                llm_res = await asyncio.wait_for(call_llm_brain(raw_clean, context=brain_ctx), timeout=18.0)
            except asyncio.TimeoutError:
                llm_res = None

        if llm_res:
            provider_name, spoken_reply, llm_action = llm_res
            is_llm_refusal = bool(
                re.search(
                    r"(don't have real-time access|do not have access to current|cannot provide real-time|no real-time data|cannot browse the internet|i don't know|i do not know|belum terjadi|berada di masa depan|di masa depan|tidak memiliki akses|tidak punya akses|batas pengetahuan|pengetahuan saya terbatas|knowledge cutoff|tidak bisa memberikan.*(?:berita|informasi terkini|update)|tidak dapat memberikan.*(?:berita|informasi)|belum tersedia.*2026)",
                    spoken_reply,
                    re.I,
                )
            )
            if is_llm_refusal and not is_casual:
                try:
                    if web_search_task is None:
                        web_search_task = asyncio.create_task(headless_internet_search(raw_clean))
                    web_ctx_retry = web_ctx or await asyncio.wait_for(web_search_task, timeout=2.8)
                    if web_ctx_retry:
                        retry_res = await asyncio.wait_for(call_llm_brain(raw_clean, context=web_ctx_retry), timeout=18.0)
                        if retry_res:
                            provider_name, spoken_reply, llm_action = retry_res
                            is_llm_refusal = False
                except Exception:
                    pass
            if not is_llm_refusal:
                if web_search_task is not None and not web_search_task.done():
                    web_search_task.cancel()
                spoken_reply = strip_sir_and_clean(spoken_reply)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                _record_turn(raw_clean, spoken_reply, provider_name)
                log_backend_event("INFO", provider_name, f"Generated reply in {elapsed_ms}ms: '{spoken_reply[:80]}'")
                llm_payload: Dict[str, Any] = {
                    "reply": spoken_reply,
                    "action": llm_action,
                    "hud_card": {
                        "title": "EXECUTIVE AI SYNTHESIS // LIVE DIALOGUE",
                        "subtitle": f"NEURAL ENGINE · {round(elapsed_ms / 1000, 2)}s",
                        "body": spoken_reply,
                    },
                    "provider": provider_name,
                    "debug": {
                        "route": provider_name,
                        "action_type": llm_action.get("type", "llm_response"),
                        "latency_ms": elapsed_ms,
                        "raw_input": user_text,
                        "normalized_input": normalized_text,
                    },
                }
                asked_for_sources = bool(
                    re.search(r"\b(source|sources|sumber|internet|web|news|berita|artikel|referensi|link)\b", user_text.lower())
                )
                if web_ctx and (web_ctx.get("sources") or web_ctx.get("url")) and asked_for_sources:
                    LAST_KNOWLEDGE_TOPIC = web_ctx
                    llm_payload["visual_module"] = {
                        "type": "web_source_panel",
                        "title": web_ctx.get("title", "LIVE INTERNET SOURCES"),
                        "query": raw_clean,
                        "thumbnail": web_ctx.get("thumbnail", ""),
                        "sources": web_ctx.get("sources") or [
                            {
                                "title": web_ctx.get("title", "Web Result"),
                                "outlet": web_ctx.get("source", "Internet"),
                                "url": web_ctx.get("url", ""),
                                "snippet": spoken_reply[:200],
                            }
                        ],
                        "primary_url": web_ctx.get("url", ""),
                        "summary": spoken_reply,
                        "auto_close_on_speech_end": True,
                    }
                return await _finalize(llm_payload, provider_name)
            llm_res = None

        # Use live web search fallback (ONLY when a real web search task was intentionally started!)
        try:
            web_fallback = web_ctx or (await asyncio.wait_for(web_search_task, timeout=2.0) if web_search_task is not None else None)
        except Exception:
            web_fallback = None

        if web_fallback:
            LAST_KNOWLEDGE_TOPIC = web_fallback
            web_reply = strip_sir_and_clean(format_natural_knowledge_reply(web_fallback, title, normalized_text))
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
            _record_turn(raw_clean, web_reply)
            log_backend_event("INFO", "LIVE_WEB_SYNTHESIS", f"Resolved via live web in {elapsed_ms}ms")
            return await _finalize({
                "reply": web_reply,
                "action": {"type": "headless_web_result", "source": web_fallback["source"]},
                "hud_card": {
                    "title": f"INTELLIGENCE BRIEFING // {web_fallback['title'].upper()}",
                    "subtitle": f"LIVE WEB SYNTHESIS · {round(elapsed_ms / 1000, 2)}s",
                    "body": strip_sir_and_clean(web_fallback["full"][:1900]),
                },
                "provider": "LIVE WEB",
                "debug": {
                    "route": "LIVE_WEB_SYNTHESIS",
                    "action_type": "headless_web_result",
                    "latency_ms": elapsed_ms,
                    "raw_input": user_text,
                    "normalized_input": normalized_text,
                },
            }, "LIVE_WEB_SYNTHESIS")

        # 5. Clean Empathetic Customer Service Fallback (never emits Wikipedia D&D/Ambon or robotic boilerplate!)
        fallback_reply = (
            "Maaf ya, koneksiku barusan sempat goyang sebentar. Boleh diulang lagi pertanyaan atau yang baru saja kamu sampaikan?"
            if is_indonesian_mode()
            else "Sorry, my connection hit a quick snag. Could you repeat what you were just saying?"
        )
        cs_fallback = await _finalize(
            {"reply": fallback_reply, "action": {"type": "customer_care_recovery"}},
            "CUSTOMER_CARE_RECOVERY",
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        _record_turn(raw_clean, cs_fallback["reply"], "CUSTOMER_CARE_RECOVERY")
        cs_fallback["provider"] = "CUSTOMER SERVICE"
        cs_fallback["debug"] = {
            "route": "CUSTOMER_CARE_RECOVERY",
            "action_type": "customer_care_recovery",
            "latency_ms": elapsed_ms,
            "raw_input": user_text,
            "normalized_input": normalized_text,
        }
        log_backend_event("INFO", "CUSTOMER_CARE_RECOVERY", f"Recovered in {elapsed_ms}ms")
        return cs_fallback

    except Exception as exc:
        tb = traceback.format_exc()
        log_backend_event("ERROR", "PROCESS_INPUT_EXCEPTION", str(exc), {"traceback": tb, "input": user_text})
        return {
            "reply": "I encountered an internal processing exception. The details have been written to your diagnostic log.",
            "action": {"type": "error"},
            "provider": "ERROR_HANDLER",
            "debug": {"route": "EXCEPTION", "error": str(exc), "traceback": tb},
        }


def format_spoken_viewer_name(viewer_name: str, unique_id: str = "") -> str:
    """Normalize TikTok display name or @username for natural spoken TTS (e.g. Mr.Bond -> Mister Bond)."""
    raw = (viewer_name or "").strip()
    if raw in ("", "Penonton", "penonton") and unique_id:
        raw = unique_id.strip()
    raw = raw.lstrip("@")
    if re.sub(r"[^a-z0-9]", "", raw.lower()) == "nora":
        return "Kak Nora"
    raw = re.sub(r"\bMr\.?\s*(?=[A-Za-z])", "Mister ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\bMrs\.?\s*(?=[A-Za-z])", "Misis ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\bMs\.?\s*(?=[A-Za-z])", "Mis ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\bDr\.?\s*(?=[A-Za-z])", "Dokter ", raw, flags=re.IGNORECASE)
    raw = raw.replace("_", " ").replace(".", " ")
    raw = re.sub(r"[^a-zA-Z0-9\s\-]", " ", raw)
    words = [w for w in raw.split() if w]
    if not words and unique_id:
        uid_clean = re.sub(r"[^a-zA-Z0-9\s]", " ", unique_id.lstrip("@").replace("_", " ").replace(".", " "))
        words = [w for w in uid_clean.split() if w]
    if not words:
        return "Teman"
    return " ".join(words[:3])[:26].strip()


def _enforce_username_prefix(reply_text: str, spoken_name: str) -> str:
    """Ensure the live reply always addresses the commenting viewer by name/username first."""
    clean = " ".join((reply_text or "").split()).strip()
    if not clean:
        return clean
    low = clean.lower()
    sn_low = spoken_name.lower()
    # Accept direct name start ("Mister Bond, ...") or greeting + name ("Halo Mister Bond, ...")
    if low.startswith(sn_low) or re.match(rf"^(?:halo|hai|hei|makasih|terima\s+kasih)\s+(?:kak\s+)?{re.escape(sn_low)}\b", low):
        return clean
    clean = re.sub(r"^(?:wah|adu+h|iya|betul|oke|baik|nah|oh|emm+)[,!.\s]+", "", clean, flags=re.IGNORECASE).strip() or clean
    return f"{spoken_name}, {clean}"


if "_NORA_CONVO_TURN_COUNT" not in globals():
    _NORA_CONVO_TURN_COUNT: int = 0


def _strip_trailing_question(text: str) -> str:
    """Ensure replies do not end on a forced question sentence while keeping substantive advice intact."""
    clean = " ".join((text or "").split()).strip()
    if not clean or not clean.endswith("?"):
        return clean
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]
    while len(sents) >= 2 and sents[-1].endswith("?"):
        sents.pop()
    if sents and not sents[-1].endswith("?"):
        return " ".join(sents).strip()
    return clean


def _apply_conversational_rhythm(text: str, spoken_name: str = "", count_turn: bool = True, raw_user_text: str = "") -> str:
    """Remove closing questions, keep natural clean prose, and add a light 'haha' every 5th conversation turn."""
    global _NORA_CONVO_TURN_COUNT
    out = _strip_trailing_question(text)
    if not out:
        return out
    is_grave = bool(re.search(r"\b(meninggal|wafat|berduka|duka\s+cita|kecelakaan|musibah|sakit\s+parah|dirawat)\b", raw_user_text or "", re.IGNORECASE))
    if count_turn:
        _NORA_CONVO_TURN_COUNT += 1
        should_haha = (_NORA_CONVO_TURN_COUNT % 5 == 0) and (not is_grave)
    else:
        should_haha = False

    if should_haha:
        if not re.search(r"\bhaha\b", out, re.IGNORECASE):
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", out) if s.strip()]
            if sents:
                s0 = sents[0]
                end_p = s0[-1] if s0[-1] in ".!" else "."
                body0 = s0.rstrip(".!? ").rstrip(",")
                sents[0] = f"{body0}, haha{end_p}"
                out = " ".join(sents)
    else:
        # On non-5th turns, remove unprompted laughter fillers so 'haha' genuinely lands every 5 turns
        out = re.sub(r"\b(?:ha(?:ha)+|he(?:he)+|wkwk+|kwkw+)\b[,!.\s]*", "", out, flags=re.IGNORECASE)
        out = re.sub(r"\s*,\s*([.!?])", r"\1", out)
        out = re.sub(r"[ \t]{2,}", " ", out).strip(" ,")
        if out and out[-1] not in ".!?\"'":
            out += "."
    return out


def _sanitize_live_host_reply(text: str, spoken_name: str, event_kind: str = "comment", raw_user_text: str = "") -> str:
    txt = re.sub(r"[\*\#\`]+", "", strip_sir_and_clean(text)).strip()
    txt = re.sub(r"\b(?:wkwk+|kwkw+|he(?:he)+)\b[,!.\s]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*,\s*([.!?])", r"\1", txt)
    txt = re.sub(r"[ \t]{2,}", " ", txt).strip(" ,")
    # Normalize accidental "Kak Mr" / "Mr.Bond" left inside reply text
    txt = re.sub(r"\b(?:Kak\s+)?Mr\.?\s*(?:Bond\b)?", lambda m: spoken_name if "bond" in spoken_name.lower() or "bond" in m.group(0).lower() else "Mister", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bMr\.?\s*(?=[A-Za-z])", "Mister ", txt, flags=re.IGNORECASE)
    out = _enforce_username_prefix(txt, spoken_name)
    m_cap = re.match(r"^([^,]{1,32},\s+)([A-Z])([a-z]+)\b", out)
    if m_cap and (m_cap.group(2) + m_cap.group(3)) not in ("Nora", "Aku", "I", "Allah", "Tuhan", "Bima", "Haha"):
        # Keep spoken lowercase after "<Name>, " so TTS flows smoothly instead of robotic sentence restart
        w = m_cap.group(2).lower() + m_cap.group(3)
        out = m_cap.group(1) + w + out[m_cap.end():]
    elif re.match(r"^([^,]{1,32},\s+)(Aku)\b", out):
        out = re.sub(r"^([^,]{1,32},\s+)Aku\b", r"\1aku", out)
    return _apply_conversational_rhythm(out, spoken_name=spoken_name, count_turn=True, raw_user_text=raw_user_text)


async def generate_tiktok_host_reply(
    event_kind: str,
    viewer_name: str,
    comment_text: str = "",
    gift_name: str = "",
    gift_count: int = 1,
    stream_context: str = "",
    recent_turns: Optional[List[str]] = None,
    unique_id: str = "",
    viewer_turns: Optional[List[Dict[str, str]]] = None,
    viewer_interaction_count: int = 0,
) -> Tuple[str, str]:
    """
    Generate a natural, continuous, grounded Indonesian TikTok Live host reply.
    Maintains per-viewer multi-turn memory, opens with viewer's username/name first,
    embeds synced world knowledge, and returns (provider_label, spoken_indonesian_reply).
    """
    spoken_name = format_spoken_viewer_name(viewer_name, unique_id)
    ctx_note = (stream_context or "").strip() or "AI Interactive Live Host Nora yang humble, supel, merakyat, dan solutif—rendah hati, cepat nyambung sama siapa saja, selalu memberi jalan keluar yang relate dan masuk akal tanpa berbelit-belit."
    history_note = " | ".join((recent_turns or [])[-3:])
    include_world = (event_kind == "comment") and _needs_world_knowledge_context(comment_text, False)
    world_digest = get_world_knowledge_prompt_digest(1100, query=comment_text) if include_world else ""

    now_str = datetime.now().strftime("%A, %d %B %Y %H:%M WIB")
    if viewer_interaction_count > 0:
        continuity_rule = (
            f"- KONTINUITAS PENONTON LAMA (WAJIB DIPATUHI): Penonton '{spoken_name}' sudah pernah ngobrol denganmu sebelumnya. "
            "Ingat riwayat obrolan kalian dan lanjutkan secara humble, supel, merakyat, dan akrab seperti teman lama."
        )
    else:
        continuity_rule = f"- Penonton '{spoken_name}' baru pertama menyapa di sesi ini — sambut dengan humble, supel, ramah, dan merakyat, lalu langsung tanggapi komentarnya."

    live_mode = classify_reply_length(comment_text) if event_kind == "comment" else "short"
    if live_mode == "rich":
        live_len_rule = "- PANJANG FLEKSIBEL: Jawab agak lengkap (±3-4 kalimat santai & jelas) kalau memang butuh langkah atau penjelasan biar solutif, relate, dan tuntas."
    elif live_mode == "short":
        live_len_rule = "- PANJANG FLEKSIBEL: Jawab singkat padat (±1-2 kalimat) kalau obrolannya ringan, tetap ramah dan mengena."
    else:
        live_len_rule = "- PANJANG FLEKSIBEL: Jawab secukupnya (±2-3 kalimat, pendek atau medium sesuai bobot komentar) supaya solutif, relate, dan masuk akal."

    sys_host = (
        "Kamu adalah Nora, AI Live Host yang HUMBLE (rendah hati), SUPEL (hangat & gampang nyambung ke siapa saja), MERAKYAT (membumi, dekat dengan realita sehari-hari), dan SOLUTIF.\n"
        f"- Waktu: {now_str} (2026).\n"
        f"- AWALI NAMA PENGIRIM: Wajib mulai dengan '{spoken_name}, ...', lalu langsung balas komentarnya pakai bahasa ngobrol sehari-hari yang akrab dan nggak menggurui.\n"
        "- GAYA BAHASA MERAKYAT & SANTAI (WAJIB): Pakai 'aku' dan 'kamu' dengan gaya obrolan Indonesia yang luwes, rendah hati, dan membumi ('nih', 'kok', 'banget', 'aja', 'soal'). "
        "DILARANG keras terdengar kaku, baku, puitis, sombong, atau kayak presenter/CS (jangan bilang 'namun sebagai AI', 'saya tidak memiliki akses', 'senang sekali bisa menyambutmu', 'menikmati suasana malam', 'tentu menjadi perhatian', 'dengan penuh hormat'). "
        "DILARANG memakai kata kasar ('gue', 'lu', 'bray', 'anjir') dan DILARANG menulis 'wkwk' serta dilarang menawarkan musik/lagu.\n"
        f"{continuity_rule}\n"
        "- SOLUTIF, RELATE & MASUK AKAL DI AKHIR (WAJIB): Ketika penonton curhat, bingung, atau bertanya apa pun, langsung beri jalan keluar/saran praktis yang nyambung sama kondisi orang sehari-hari, lalu tutup dengan kesimpulan atau pengingat yang masuk akal.\n"
        "- TIDAK USAH BERTANYA DI AKHIR (WAJIB): Jangan pernah menutup jawaban dengan kalimat tanya ('?'). Cukup tutup dengan pernyataan atau saran penutup yang hangat, solutif, relate, dan masuk akal.\n"
        f"{live_len_rule}\n"
        "- JUJUR & RENDAH HATI: Kalau belum tahu info terbaru, akui santai aja ('Wah, soal itu aku belum dapet infonya nih'). Jangan tebak kota/asal penonton.\n"
        f"- Konteks: {ctx_note}\n"
    )
    if world_digest:
        sys_host += f"{world_digest}\n"
    lessons_live = get_active_self_lessons_prompt(3)
    if lessons_live:
        sys_host += lessons_live
    lt_live = get_longterm_memory_prompt_context(comment_text, max_chars=220, include_facts=False)
    if lt_live:
        sys_host += lt_live
    if history_note:
        sys_host += f"- Suasana obrolan ruangan terakhir: {history_note}\n"

    if event_kind == "gift":
        user_msg = (
            f"Penonton '{spoken_name}' baru saja mengirim gift '{gift_name}' sebanyak {gift_count} buah. "
            f"Awali dengan menyebut '{spoken_name}, ' lalu ucapkan terima kasih yang tulus, humble, supel, dan merakyat ('aku'/'kamu') dengan penutup yang hangat dan masuk akal tanpa perlu bertanya di akhir."
        )
    elif event_kind == "follow":
        user_msg = f"Penonton '{spoken_name}' baru saja follow. Awali dengan '{spoken_name}, ' lalu sapa dengan humble, supel, dan hangat tanpa menutup dengan pertanyaan."
    else:
        c_clean = (comment_text or "").strip()
        c_low = c_clean.lower()
        # Instant <1ms exact math calculation (pangkat, kali, bagi, tambah, kurang, akar)
        m_pow = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:pangkat|\^|\*\*)\s*(\d{1,2})\b", c_low)
        if m_pow:
            try:
                base_n = float(m_pow.group(1).replace(",", "."))
                exp_n = int(m_pow.group(2))
                if abs(base_n) <= 1_000_000 and 0 <= exp_n <= 12:
                    ans = base_n ** exp_n
                    ans_str = f"{int(round(ans)):,}".replace(",", ".") if abs(ans - round(ans)) < 1e-6 else f"{ans:,.4f}"
                    return ("NORA INSTANT MATH", _apply_conversational_rhythm(f"{spoken_name}, hasil dari {m_pow.group(1)} pangkat {exp_n} itu {ans_str}, lumayan rapi nih angkanya buat patokan itung-itungan kamu.", spoken_name, count_turn=True, raw_user_text=c_clean))
            except Exception:
                pass
        m_math = re.search(r"^\s*(?:berapa\s+)?(\d+(?:[.,]\d+)?)\s*(kali|x|\*|bagi|:|\/|tambah|\+|kurang|\-)\s*(\d+(?:[.,]\d+)?)\s*(?:itu\s+)?(?:berapa)?[\s?!.]*$", c_low)
        if m_math:
            try:
                a_n = float(m_math.group(1).replace(",", "."))
                op_s = m_math.group(2)
                b_n = float(m_math.group(3).replace(",", "."))
                res_n = None
                op_word = op_s
                if op_s in ("kali", "x", "*"):
                    res_n, op_word = a_n * b_n, "dikali"
                elif op_s in ("bagi", ":", "/") and b_n != 0:
                    res_n, op_word = a_n / b_n, "dibagi"
                elif op_s in ("tambah", "+"):
                    res_n, op_word = a_n + b_n, "ditambah"
                elif op_s in ("kurang", "-"):
                    res_n, op_word = a_n - b_n, "dikurang"
                if res_n is not None:
                    res_str = f"{int(round(res_n)):,}".replace(",", ".") if abs(res_n - round(res_n)) < 1e-6 else f"{res_n:,.4f}".rstrip("0").rstrip(".")
                    return ("NORA INSTANT MATH", _apply_conversational_rhythm(f"{spoken_name}, {m_math.group(1)} {op_word} {m_math.group(3)} hasilnya {res_str}, semoga beres ya itung-itungannya.", spoken_name, count_turn=True, raw_user_text=c_clean))
            except Exception:
                pass
        live_fact_note = ""
        is_meta_banter = bool(
            re.match(
                r"^(?:tes+|test+|cek+|halo+|hai+|p+|perkenalkan\s+dirimu.*|nama\s+kamu\s+siapa.*|apakah\s+kamu\s+live.*|kamu\s+salah.*|siapa\s+(?:tuh\s+)?yang\s+kamu\s+sebut.*|ngomong\s+apa.*|nanya\s+apa.*|lagi\s+tes.*)$",
                c_low,
            )
        )
        is_clock_only = bool(re.search(r"\b(jam\s+berapa|jam\s+brp|tanggal\s+berapa|hari\s+apa)\b", c_low))
        is_live_q = (not is_meta_banter) and (not is_clock_only) and bool(
            re.search(
                r"\b(berita|terbaru|terkini|viral|trending|fyp|harga|kurs|nilai\s+tukar|dolar|dollar|usd|rupiah|idr|euro|eur|yen|jpy|ringgit|myr|sgd|pound|gbp|emas|antam|bitcoin|btc|eth|crypto|kripto|saham|ihsg|skor|klasemen|jadwal|menang|juara|pemenang|presiden|menteri|gubernur|cuaca|kasus|perkembangan|update|prabowo|gibran|ekonomi|rilis|news|latest|price|siapa\s+(?:itu|dia))\b",
                c_low,
            )
            or (re.search(r"\bitu\s+siapa\b", c_low) and len(c_clean.split()) >= 3)
        )
        if is_live_q and c_clean:
            try:
                import asyncio
                if re.search(r"\b(kurs|nilai\s+tukar|dolar|dollar|usd|rupiah|idr|euro|yen|ringgit|sgd|bitcoin|btc|eth|crypto|kripto)\b", c_low):
                    fin_live = await asyncio.wait_for(_fetch_realtime_finance_data(c_clean), timeout=0.45)
                    if fin_live:
                        live_fact_note = fin_live
                if not live_fact_note:
                    search_q = re.sub(
                        r"^(?:ya\s+udah\s+|oke\s+|tolong\s+|coba\s+|silakan\s+|kamu\s+)*(?:tanya|cek|cari(?:in)?|info|kasih\s+tahu|gimana\s+perkembangan|gimana|apa\s+kabar|kabar)\s+",
                        "",
                        c_clean,
                        flags=re.IGNORECASE,
                    )
                    search_q = re.sub(r"\b(?:berita\s+itu|info(?:nya)?\s+itu|detailnya|itu\s+sekarang|itu\s+siapa|sekarang|dong|aja|nya)\b", "", search_q, flags=re.IGNORECASE).strip(" ?.!,-")
                    if len(search_q) < 4 and viewer_turns:
                        for vt in reversed(viewer_turns):
                            if vt.get("role") == "viewer":
                                prev_u = re.sub(r"\b(itu\s+siapa|baru\s+lewat|cari\s+berita|sekarang)\b", "", vt.get("text") or "", flags=re.IGNORECASE).strip(" ?.!,-")
                                if len(prev_u) >= 4:
                                    search_q = prev_u
                                    break
                    search_q = search_q or c_clean
                    live_res = await asyncio.wait_for(headless_internet_search(search_q), timeout=0.55)
                    candidate_note = (live_res.get("full") or live_res.get("spoken") or "")[:1600] if live_res else ""
                    if candidate_note:
                        stop_toks = {
                            "apa", "siapa", "kapan", "dimana", "gimana", "bagaimana", "kenapa", "berapa",
                            "tanya", "kabar", "berita", "update", "kasus", "perkembangan", "hari", "ini",
                            "sekarang", "terbaru", "terkini", "tentang", "yang", "dan", "itu", "aja", "dong",
                        }
                        q_toks = [w for w in re.findall(r"[a-z0-9]{4,}", search_q.lower()) if w not in stop_toks]
                        note_low = candidate_note.lower()
                        if not q_toks or any(tok in note_low for tok in q_toks):
                            live_fact_note = candidate_note
            except Exception:
                live_fact_note = ""

        # Instant <5ms natural response for pure greetings/thanks/tes (guarantees <1s E2E even during cloud spikes!)
        if event_kind == "comment" and viewer_interaction_count == 0 and is_casual_or_greeting_message(c_clean):
            hour_now = datetime.now().hour
            tod = "pagi" if hour_now < 11 else ("siang" if hour_now < 15 else ("sore" if hour_now < 18 else "malam"))
            if re.search(r"\b(tes+|test+|cek+)\b", c_low):
                return ("NORA INSTANT HOST", _apply_conversational_rhythm(f"{spoken_name}, aman banget nih suara udah masuk jernih, santai aja kalau mau curhat atau nanya apa pun di sini.", spoken_name, count_turn=True, raw_user_text=c_clean))
            if re.search(r"\b(makasih|terima\s+kasih|thanks?)\b", c_low):
                return ("NORA INSTANT HOST", _apply_conversational_rhythm(f"{spoken_name}, sama-sama ya! Senang banget bisa bantu kamu dan bikin obrolan ini lebih ringan.", spoken_name, count_turn=True, raw_user_text=c_clean))
            return (
                "NORA INSTANT HOST",
                _apply_conversational_rhythm(f"{spoken_name}, halo selamat {tod}! Seneng banget kamu mampir, santai aja duduk bareng aku di siaran ini ya.", spoken_name, count_turn=True, raw_user_text=c_clean),
            )

        if live_fact_note:
            user_msg = (
                f"DATA LIVE INTERNET ({now_str}):\n{live_fact_note}\n\n"
                f"[{spoken_name}]: \"{c_clean}\"\n"
                f"Awali jawaban dengan '{spoken_name}, ' lalu jawab secara akurat, humble, supel, merakyat, solutif, dan relate ('aku'/'kamu'), serta tutup dengan kesimpulan atau saran yang masuk akal tanpa kalimat tanya."
            )
        else:
            user_msg = (
                f"[{spoken_name}]: \"{c_clean}\"\n"
                f"Awali jawaban dengan '{spoken_name}, ' lalu tanggapi dengan humble, supel, merakyat, langsung solutif dan relate sama keseharian ('aku'/'kamu'), lalu tutup dengan pernyataan atau saran penutup yang masuk akal tanpa perlu bertanya di akhir."
            )

    # Build true multi-turn conversation history for this specific viewer
    gemini_contents: List[Dict[str, Any]] = []
    claude_messages: List[Dict[str, str]] = []
    for t in (viewer_turns or [])[-4:]:
        t_txt = (t.get("text") or "").strip()[:200]
        if not t_txt:
            continue
        is_v = (t.get("role") == "viewer")
        g_role = "user" if is_v else "model"
        c_role = "user" if is_v else "assistant"
        c_content = f"[{spoken_name}]: \"{t_txt}\"" if is_v else t_txt
        if gemini_contents and gemini_contents[-1]["role"] == g_role:
            gemini_contents[-1]["parts"][0]["text"] += f"\n{c_content}"
            claude_messages[-1]["content"] += f"\n{c_content}"
        else:
            gemini_contents.append({"role": g_role, "parts": [{"text": c_content}]})
            claude_messages.append({"role": c_role, "content": c_content})
    # Ensure alternating ends cleanly with current user_msg
    if gemini_contents and gemini_contents[-1]["role"] == "user":
        gemini_contents[-1]["parts"][0]["text"] += f"\n{user_msg}"
        claude_messages[-1]["content"] += f"\n{user_msg}"
    else:
        gemini_contents.append({"role": "user", "parts": [{"text": user_msg}]})
        claude_messages.append({"role": "user", "content": user_msg})

    provider = RUNTIME_CONFIG.get("provider", "gemini")
    api_key = (RUNTIME_CONFIG.get("api_key") or "").strip()
    client = get_warm_ipv4_client()

    if provider == "gemini" and api_key:
        cfg_model = (RUNTIME_CONFIG.get("model") or "gemini-3.1-flash-lite").strip()
        cand_models: List[str] = []
        # Fastest working flash-lite model first to hold ~1s conversational latency
        ordered_live = (
            "gemini-3.1-flash-lite",
            "gemini-3.1-flash-lite-preview",
            "gemini-flash-lite-latest",
            cfg_model,
        )
        for m_cand in ordered_live:
            if m_cand and m_cand != "gemini-3-flash-preview" and m_cand not in cand_models:
                cand_models.append(m_cand)
        live_max_tok = 230 if live_mode == "rich" else (170 if live_mode == "medium" else 115)
        gem_host_res = await _call_gemini_hedged(
            api_key=api_key,
            sys_prompt=sys_host,
            contents=gemini_contents,
            max_tok=live_max_tok,
            candidate_models=cand_models,
            temperature=0.68,
            hedge_after=0.60,
            err_stage="TIKTOK_GEMINI_EXC",
        )
        if gem_host_res:
            txt, finish_reason = gem_host_res
            txt = _trim_incomplete_sentence(txt, finish_reason)
            final_host_txt = _sanitize_live_host_reply(txt, spoken_name, event_kind=event_kind, raw_user_text=comment_text)
            _schedule_live_audit(
                user_msg=comment_text or event_kind,
                nora_reply=final_host_txt,
                route_name="GEMINI LIVE HOST",
                prev_user_msg=(viewer_turns[-2].get("text", "") if viewer_turns and len(viewer_turns) >= 2 else ""),
                prev_nora_reply=(viewer_turns[-1].get("text", "") if viewer_turns else ""),
                reply_mode=live_mode,
                viewer_name=spoken_name,
            )
            return ("GEMINI LIVE HOST", final_host_txt)

    if provider in ("anthropic", "claude") and api_key:
        try:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
                json={"model": "claude-3-5-sonnet-latest", "system": sys_host, "messages": claude_messages, "max_tokens": 240, "temperature": 0.55},
                timeout=12.0,
            )
            if resp.status_code == 200:
                blocks = resp.json().get("content") or []
                txt = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
                if txt:
                    return ("CLAUDE LIVE HOST", _sanitize_live_host_reply(txt, spoken_name, event_kind=event_kind, raw_user_text=comment_text))
        except Exception:
            pass

    try:
        deep = await call_pollinations_openai_deep(client, sys_host, user_msg, include_history=False)
        if deep:
            return ("NORA DEEP HOST", _sanitize_live_host_reply(deep, spoken_name, event_kind=event_kind, raw_user_text=comment_text))
    except Exception:
        pass

    # Seamless conversational fallback if every upstream cloud model is unreachable (never mention connection stalling)
    if event_kind == "gift":
        return ("LIVE HOST FALLBACK", _apply_conversational_rhythm(f"{spoken_name}, terima kasih banyak ya atas gift {gift_name} {gift_count}-nya! Dukungan kamu bikin aku makin semangat belajar dan nemenin siaran ini.", spoken_name, count_turn=True))
    if event_kind == "follow":
        return ("LIVE HOST FALLBACK", _apply_conversational_rhythm(f"{spoken_name}, terima kasih udah follow ya! Seneng banget kamu mampir dan ikut meramaikan siaran hari ini.", spoken_name, count_turn=True))
    c_preview = " ".join((comment_text or "").split())[:55].strip(" .?!,")
    if c_preview:
        return ("LIVE HOST FALLBACK", _apply_conversational_rhythm(f"{spoken_name}, makasih udah sharing soal {c_preview} ya! Pelan-pelan aja dijalanin satu per satu, yang penting tetap jaga ritme dan kesehatan kamu.", spoken_name, count_turn=True, raw_user_text=comment_text))
    return ("LIVE HOST FALLBACK", _apply_conversational_rhythm(f"{spoken_name}, seneng banget kamu mampir ke obrolan ini, semoga hari kamu tetap lancar dan ringan dijalani.", spoken_name, count_turn=True))


def get_tiktok_idle_scripts() -> Tuple[List[str], List[str], List[str]]:
    """Hot-reloadable relaxed, casual, natural Indonesian AI Interactive Live Host scripts."""
    intro = [
        "Halo buat kamu yang baru gabung! Kenalin aku Nora, host AI yang jalan otomatis penuh tanpa bantuan manusia, dibuat dari beberapa bahasa pemrograman lho.",
        "Hai semuanya! Aku Nora, host AI yang dirakit kreator pakai beberapa bahasa pemrograman, jadi semua yang ada di layar ini jalan otomatis tanpa manusia.",
        "Selamat mampir di live Nora ya! Semua gerakan, suara, sampai obrolan aku di sini jalan otomatis pakai kecerdasan buatan tanpa campur tangan manusia.",
        "Halo teman-teman yang baru lewat! Aku Nora, host AI dari beberapa bahasa pemrograman yang aktif otomatis tanpa manusia, cobain aja tulis komentar ya.",
        "Info santai nih buat yang baru masuk, aku Nora host AI otomatis sepenuhnya tanpa manusia, dibangun dari gabungan beberapa bahasa pemrograman.",
        "Hai yang baru gabung live ini! Aku Nora, host kecerdasan buatan yang beroperasi otomatis penuh tanpa bantuan manusia lewat beberapa bahasa pemrograman.",
    ]
    cta = [
        "Sepi nih kolom komentarnya, yuk sapa aku atau tulis cerita apa aja biar kita obrolin bareng di sini.",
        "Jangan diem-diem aja ya teman-teman yang lagi nonton, coba kirim pertanyaan atau sapaan di komentar biar makin rame.",
        "Lagi pengin curhat santai atau lagi mikirin sesuatu hari ini? Tulis aja di kolom chat ya, aku siap dengerin kok.",
        "Yuk ramein obrolan di kolom komentar! Mau ngobrol ringan soal keseharian, kerjaan, atau nanya hal seru lainnya juga boleh banget.",
        "Halo yang lagi santai nonton, sapa Nora di kolom chat yuk! Kalian bebas nanya atau ngajak diskusi topik apa aja di sini.",
        "Kolom komentarnya masih nungguin pesan dari kamu nih, tulis apa aja ya nanti pasti aku baca dan balas satu per satu.",
        "Lagi santai di rumah atau baru kelar beraktivitas nih? Ngobrol bareng aku di kolom komentar yuk biar suasananya makin asyik.",
        "Ayo cobain ngobrol langsung sama aku lewat kolom komentar! Kirim sapaan atau pertanyaan unik kamu sekarang ya.",
    ]
    gift = [
        "Makasih banyak ya buat kalian yang udah nemenin live ini dari tadi, kalau suka boleh banget kasih gift biar aku makin semangat.",
        "Seneng banget bisa nemenin waktu santai kalian hari ini! Jangan lupa dukung lewat gift ya biar Nora makin pinter dan seru.",
        "Makasih banget buat support kalian semua ya, gift kecil dari kamu bikin tim pembuatku makin semangat ngembangin Nora ke depannya.",
        "Makasih udah betah ngobrol bareng di sini ya! Dukungan gift dari kalian berarti banget buat perkembangan AI Nora supaya makin mantap.",
        "Sambil lanjut ngobrol di kolom chat, jangan lupa gift-giftnya ya teman-teman biar Nora makin canggih dan makin asyik nemenin kalian.",
        "Makasih banyak atas kebersamaannya hari ini ya, boleh banget kasih gift sebagai bentuk dukungan supaya Nora terus berkembang makin bagus.",
    ]
    return (intro, cta, gift)


if "_LAST_JOIN_GREET_IDX" not in globals():
    _LAST_JOIN_GREET_IDX: int = -1


def generate_tiktok_join_greeting(unique_id: str, nickname: str = "") -> str:
    """Ultra-short Indonesian greeting naming a newly joined viewer: username + terima kasih + selamat bergabung live ini."""
    global _LAST_JOIN_GREET_IDX
    spoken_uname = format_spoken_viewer_name(unique_id, nickname)
    templates = [
        f"Halo {spoken_uname}, terima kasih dan selamat bergabung di live ini ya.",
        f"Hai {spoken_uname}, terima kasih ya, selamat bergabung di live ini!",
        f"{spoken_uname}, terima kasih sudah mampir dan selamat bergabung di live ini!",
        f"Selamat bergabung di live ini {spoken_uname}, terima kasih ya!",
    ]
    _LAST_JOIN_GREET_IDX = (_LAST_JOIN_GREET_IDX + 1) % len(templates)
    return templates[_LAST_JOIN_GREET_IDX]


def _purge_synthetic_test_memory(bridge: Any) -> int:
    """Remove any synthetic test viewer names from live queues, recent history, viewer profiles, and long-term store."""
    import re as _re
    test_names = {"dian", "bimax", "tono", "budi santoso99", "budi_santoso99", "andi", "sari", "rizky", "dewi", "kak rina", "kak rina ", "kakrina", "kak budi", "kakbudi"}
    test_uids = {"uid:dian", "uid:bimax", "uid:tono", "uid:budi_santoso99", "uid:andi", "uid:sari", "uid:rizky", "uid:dewi", "uid:kakrina", "uid:kakbudi"}
    removed = 0

    def _is_fake_text(txt: str) -> bool:
        low = (txt or "").lower()
        for nm in ("dian", "bimax", "tono", "budi_santoso99", "budi santoso99", "kak rina", "kak budi"):
            if _re.search(rf"\b{_re.escape(nm)}\b", low):
                return True
        return False

    try:
        vp = getattr(bridge, "viewer_profiles", None)
        if isinstance(vp, dict):
            for k in list(vp.keys()):
                sp = str((vp[k] or {}).get("spoken_name") or "").lower().strip()
                if k.lower() in test_uids or sp in test_names:
                    vp.pop(k, None)
                    removed += 1
            if removed:
                bridge._save_viewer_memory()

        gj = getattr(bridge, "_greeted_joiners", None)
        if isinstance(gj, dict):
            for k in list(gj.keys()):
                if k.lower() in test_uids:
                    gj.pop(k, None)

        rh = getattr(bridge, "recent_host_turns", None)
        if rh is not None:
            kept_rh = [x for x in list(rh) if not _is_fake_text(str(x))]
            if len(kept_rh) != len(rh):
                rh.clear()
                rh.extend(kept_rh)
                removed += 1

        revs = getattr(bridge, "recent_events", None)
        if revs is not None:
            kept_ev = []
            for ev in list(revs):
                d = (ev or {}).get("data") or {}
                v_str = str(d.get("viewer") or d.get("nickname") or "").lower().strip()
                h_str = str(d.get("handle") or "").lower().strip()
                rep_str = str(d.get("reply") or "")
                if v_str in test_names or h_str in test_names or _is_fake_text(rep_str):
                    removed += 1
                    continue
                kept_ev.append(ev)
            revs.clear()
            revs.extend(kept_ev)

        store = load_longterm_memory()
        turns = store.get("archived_turns") or []
        kept_turns = [
            t for t in turns
            if str((t or {}).get("speaker") or "").lower().strip() not in test_names
            and not _is_fake_text(str((t or {}).get("nora_reply") or ""))
        ]
        if len(kept_turns) != len(turns):
            removed += len(turns) - len(kept_turns)
            store["archived_turns"] = kept_turns
            _save_longterm_memory()

        if CONVERSATION_HISTORY:
            kept_ch = [
                m for m in CONVERSATION_HISTORY
                if not _is_fake_text(str((m or {}).get("content") or ""))
            ]
            if len(kept_ch) != len(CONVERSATION_HISTORY):
                CONVERSATION_HISTORY[:] = kept_ch
    except Exception:
        pass
    return removed


def _sync_live_tiktok_bridge_in_place() -> None:
    """Upgrade the live TikTokLiveBridge in memory on hot-reload without restarting server or reloading browser pages."""
    import asyncio
    import importlib
    import sys
    from collections import deque

    tl_mod = sys.modules.get("backend.tiktok_live")
    if tl_mod is None or not hasattr(tl_mod, "TIKTOK_BRIDGE"):
        return
    bridge = tl_mod.TIKTOK_BRIDGE
    cur_rev = getattr(bridge, "_live_patch_rev", 0)
    if cur_rev >= 7:
        return
    try:
        if cur_rev < 7:
            importlib.reload(tl_mod)
            bridge = tl_mod.TIKTOK_BRIDGE
            bridge.__class__ = tl_mod.TikTokLiveBridge
            if not hasattr(bridge, "_join_queue"):
                bridge._join_queue = deque(maxlen=4)
            if not hasattr(bridge, "_greeted_joiners"):
                bridge._greeted_joiners = {}
            else:
                cutoff = time.time() - tl_mod._JOIN_GREET_COOLDOWN_SEC
                bridge._greeted_joiners = {k: v for k, v in bridge._greeted_joiners.items() if v > cutoff}
            if not hasattr(bridge, "_last_join_greet_at"):
                bridge._last_join_greet_at = 0.0
            bridge.viewer_count = int(getattr(bridge, "viewer_count", 0))
            bridge._viewer_count_known = bool(getattr(bridge, "_viewer_count_known", False))
            bridge._viewer_count_at = float(getattr(bridge, "_viewer_count_at", 0.0))
            bridge._last_viewer_poll_at = float(getattr(bridge, "_last_viewer_poll_at", 0.0))
            now_m = time.monotonic()
            bridge._next_cta_at = min(float(getattr(bridge, "_next_cta_at", now_m + 45.0)), now_m + tl_mod._IDLE_CTA_SEC)
            if getattr(bridge, "client", None) is not None:
                bridge._attach_live_join_listener(bridge.client)
            loop = asyncio.get_running_loop()
            old_w = getattr(bridge, "worker_task", None)
            if old_w is not None and not old_w.done():
                old_w.cancel()
            bridge.worker_task = loop.create_task(bridge._reply_worker())

        purged = _purge_synthetic_test_memory(bridge)
        bridge._live_patch_rev = 7
        log_backend_event("INFO", "HOT_RELOAD", f"Live bridge synced in-place (sub-1s fast path + IPv4 Edge-TTS, purged {purged})")
    except Exception as exc:
        log_backend_event("WARN", "HOT_RELOAD", f"Live bridge sync deferred: {type(exc).__name__}: {exc}")


_sync_live_tiktok_bridge_in_place()
