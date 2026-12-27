"""
N.O.R.A. World Data Fusion (v12)
Free, key-less global data sources unified behind one module:
  - REST Countries      -> country dossiers (capital, population, languages, currencies, borders, flag ...)
  - World Bank          -> GDP, GDP per capita, growth, inflation, life expectancy, internet users
  - Open-Meteo          -> global geocoding, local time, air quality
  - USGS                -> live earthquakes
  - dictionaryapi.dev   -> word definitions
  - Nager.Date          -> public holidays for 100+ countries
Also contains text helpers (paragraph formatter, news subject / weather place extractors).
"""
from __future__ import annotations

import asyncio
import re
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# COUNTRY NAME / ALIAS / DEMONYM TABLES
# ---------------------------------------------------------------------------
_COUNTRY_NAMES = (
    "Afghanistan, Albania, Algeria, Andorra, Angola, Antigua and Barbuda, Argentina, Armenia, Australia, Austria, "
    "Azerbaijan, Bahamas, Bahrain, Bangladesh, Barbados, Belarus, Belgium, Belize, Benin, Bhutan, Bolivia, "
    "Bosnia and Herzegovina, Botswana, Brazil, Brunei, Bulgaria, Burkina Faso, Burundi, Cambodia, Cameroon, Canada, "
    "Cape Verde, Central African Republic, Chad, Chile, China, Colombia, Comoros, Costa Rica, Croatia, Cuba, Cyprus, "
    "Czechia, Denmark, Djibouti, Dominica, Dominican Republic, DR Congo, Ecuador, Egypt, El Salvador, "
    "Equatorial Guinea, Eritrea, Estonia, Eswatini, Ethiopia, Fiji, Finland, France, Gabon, Gambia, Georgia, Germany, "
    "Ghana, Greece, Grenada, Guatemala, Guinea, Guinea-Bissau, Guyana, Haiti, Honduras, Hungary, Iceland, India, "
    "Indonesia, Iran, Iraq, Ireland, Israel, Italy, Ivory Coast, Jamaica, Japan, Jordan, Kazakhstan, Kenya, Kiribati, "
    "Kosovo, Kuwait, Kyrgyzstan, Laos, Latvia, Lebanon, Lesotho, Liberia, Libya, Liechtenstein, Lithuania, Luxembourg, "
    "Madagascar, Malawi, Malaysia, Maldives, Mali, Malta, Marshall Islands, Mauritania, Mauritius, Mexico, "
    "Micronesia, Moldova, Monaco, Mongolia, Montenegro, Morocco, Mozambique, Myanmar, Namibia, Nauru, Nepal, "
    "Netherlands, New Zealand, Nicaragua, Niger, Nigeria, North Korea, North Macedonia, Norway, Oman, Pakistan, "
    "Palau, Palestine, Panama, Papua New Guinea, Paraguay, Peru, Philippines, Poland, Portugal, Qatar, "
    "Republic of the Congo, Romania, Russia, Rwanda, Saint Lucia, Samoa, San Marino, Saudi Arabia, Senegal, Serbia, "
    "Seychelles, Sierra Leone, Singapore, Slovakia, Slovenia, Solomon Islands, Somalia, South Africa, South Korea, "
    "South Sudan, Spain, Sri Lanka, Sudan, Suriname, Sweden, Switzerland, Syria, Taiwan, Tajikistan, Tanzania, "
    "Thailand, Timor-Leste, Togo, Tonga, Trinidad and Tobago, Tunisia, Turkey, Turkmenistan, Tuvalu, Uganda, Ukraine, "
    "United Arab Emirates, United Kingdom, United States, Uruguay, Uzbekistan, Vanuatu, Vatican City, Venezuela, "
    "Vietnam, Yemen, Zambia, Zimbabwe"
)
COUNTRY_CANON: Dict[str, str] = {n.strip().lower(): n.strip() for n in _COUNTRY_NAMES.split(",")}

_ISO2_PAIRS = (
    "Afghanistan:AF, Albania:AL, Algeria:DZ, Andorra:AD, Angola:AO, Antigua and Barbuda:AG, Argentina:AR, Armenia:AM, "
    "Australia:AU, Austria:AT, Azerbaijan:AZ, Bahamas:BS, Bahrain:BH, Bangladesh:BD, Barbados:BB, Belarus:BY, Belgium:BE, "
    "Belize:BZ, Benin:BJ, Bhutan:BT, Bolivia:BO, Bosnia and Herzegovina:BA, Botswana:BW, Brazil:BR, Brunei:BN, Bulgaria:BG, "
    "Burkina Faso:BF, Burundi:BI, Cambodia:KH, Cameroon:CM, Canada:CA, Cape Verde:CV, Central African Republic:CF, Chad:TD, "
    "Chile:CL, China:CN, Colombia:CO, Comoros:KM, Costa Rica:CR, Croatia:HR, Cuba:CU, Cyprus:CY, Czechia:CZ, Denmark:DK, "
    "Djibouti:DJ, Dominica:DM, Dominican Republic:DO, DR Congo:CD, Ecuador:EC, Egypt:EG, El Salvador:SV, Equatorial Guinea:GQ, "
    "Eritrea:ER, Estonia:EE, Eswatini:SZ, Ethiopia:ET, Fiji:FJ, Finland:FI, France:FR, Gabon:GA, Gambia:GM, Georgia:GE, "
    "Germany:DE, Ghana:GH, Greece:GR, Grenada:GD, Guatemala:GT, Guinea:GN, Guinea-Bissau:GW, Guyana:GY, Haiti:HT, Honduras:HN, "
    "Hungary:HU, Iceland:IS, India:IN, Indonesia:ID, Iran:IR, Iraq:IQ, Ireland:IE, Israel:IL, Italy:IT, Ivory Coast:CI, "
    "Jamaica:JM, Japan:JP, Jordan:JO, Kazakhstan:KZ, Kenya:KE, Kiribati:KI, Kosovo:XK, Kuwait:KW, Kyrgyzstan:KG, Laos:LA, "
    "Latvia:LV, Lebanon:LB, Lesotho:LS, Liberia:LR, Libya:LY, Liechtenstein:LI, Lithuania:LT, Luxembourg:LU, Madagascar:MG, "
    "Malawi:MW, Malaysia:MY, Maldives:MV, Mali:ML, Malta:MT, Marshall Islands:MH, Mauritania:MR, Mauritius:MU, Mexico:MX, "
    "Micronesia:FM, Moldova:MD, Monaco:MC, Mongolia:MN, Montenegro:ME, Morocco:MA, Mozambique:MZ, Myanmar:MM, Namibia:NA, "
    "Nauru:NR, Nepal:NP, Netherlands:NL, New Zealand:NZ, Nicaragua:NI, Niger:NE, Nigeria:NG, North Korea:KP, "
    "North Macedonia:MK, Norway:NO, Oman:OM, Pakistan:PK, Palau:PW, Palestine:PS, Panama:PA, Papua New Guinea:PG, "
    "Paraguay:PY, Peru:PE, Philippines:PH, Poland:PL, Portugal:PT, Qatar:QA, Republic of the Congo:CG, Romania:RO, "
    "Russia:RU, Rwanda:RW, Saint Lucia:LC, Samoa:WS, San Marino:SM, Saudi Arabia:SA, Senegal:SN, Serbia:RS, Seychelles:SC, "
    "Sierra Leone:SL, Singapore:SG, Slovakia:SK, Slovenia:SI, Solomon Islands:SB, Somalia:SO, South Africa:ZA, "
    "South Korea:KR, South Sudan:SS, Spain:ES, Sri Lanka:LK, Sudan:SD, Suriname:SR, Sweden:SE, Switzerland:CH, Syria:SY, "
    "Taiwan:TW, Tajikistan:TJ, Tanzania:TZ, Thailand:TH, Timor-Leste:TL, Togo:TG, Tonga:TO, Trinidad and Tobago:TT, "
    "Tunisia:TN, Turkey:TR, Turkmenistan:TM, Tuvalu:TV, Uganda:UG, Ukraine:UA, United Arab Emirates:AE, "
    "United Kingdom:GB, United States:US, Uruguay:UY, Uzbekistan:UZ, Vanuatu:VU, Vatican City:VA, Venezuela:VE, "
    "Vietnam:VN, Yemen:YE, Zambia:ZM, Zimbabwe:ZW"
)
COUNTRY_ISO2: Dict[str, str] = {
    pair.rsplit(":", 1)[0].strip().lower(): pair.rsplit(":", 1)[1].strip() for pair in _ISO2_PAIRS.split(",")
}

COUNTRY_ALIASES: Dict[str, str] = {
    "usa": "united states", "us": "united states", "u.s.": "united states", "u.s.a.": "united states",
    "america": "united states", "the states": "united states", "united states of america": "united states",
    "uk": "united kingdom", "u.k.": "united kingdom", "britain": "united kingdom", "great britain": "united kingdom",
    "england": "united kingdom", "scotland": "united kingdom", "wales": "united kingdom",
    "uae": "united arab emirates", "emirates": "united arab emirates",
    "korea": "south korea", "republic of korea": "south korea",
    "czech republic": "czechia", "holland": "netherlands", "the netherlands": "netherlands",
    "burma": "myanmar", "turkiye": "turkey", "türkiye": "turkey", "swiss": "switzerland",
    "cote d'ivoire": "ivory coast", "côte d'ivoire": "ivory coast", "east timor": "timor-leste",
    "congo": "dr congo", "democratic republic of the congo": "dr congo", "swaziland": "eswatini",
    "russian federation": "russia", "persia": "iran", "vatican": "vatican city", "palestinian territories": "palestine",
    "kampuchea": "cambodia", "siam": "thailand", "macedonia": "north macedonia", "cabo verde": "cape verde",
    # Indonesian country names & common global exonyms
    "norwegia": "norway", "swedia": "sweden", "finlandia": "finland", "islandia": "iceland",
    "jepang": "japan", "jerman": "germany", "prancis": "france", "perancis": "france", "italia": "italy",
    "spanyol": "spain", "belanda": "netherlands", "inggris": "united kingdom", "britania raya": "united kingdom",
    "amerika": "united states", "amerika serikat": "united states", "kanada": "canada", "meksiko": "mexico",
    "brasil": "brazil", "chili": "chile", "kolombia": "colombia", "peru": "peru", "kuba": "cuba",
    "rusia": "russia", "ukraina": "ukraine", "polandia": "poland", "swiss": "switzerland", "belgia": "belgium",
    "yunani": "greece", "turki": "turkey", "mesir": "egypt", "maroko": "morocco", "aljazair": "algeria",
    "afrika selatan": "south africa", "tiongkok": "china", "cina": "china", "korea selatan": "south korea",
    "korea utara": "north korea", "filipina": "philippines", "singapura": "singapore", "kamboja": "cambodia",
    "arab saudi": "saudi arabia", "uni emirat arab": "united arab emirates", "palestina": "palestine",
    "yordania": "jordan", "irak": "iraq", "suriah": "syria", "yaman": "yemen", "maladewa": "maldives",
    "selandia baru": "new zealand", "irlandia": "ireland", "ceko": "czechia", "hongaria": "hungary",
    "rumania": "romania", "kroasia": "croatia", "serbia": "serbia", "timor leste": "timor-leste",
}

DEMONYMS: Dict[str, str] = {
    "norwegian": "norway", "swedish": "sweden", "danish": "denmark", "finnish": "finland", "icelandic": "iceland",
    "indonesian": "indonesia", "malaysian": "malaysia", "singaporean": "singapore", "thai": "thailand",
    "vietnamese": "vietnam", "filipino": "philippines", "philippine": "philippines", "cambodian": "cambodia",
    "burmese": "myanmar", "laotian": "laos", "bruneian": "brunei", "japanese": "japan", "chinese": "china",
    "korean": "south korea", "south korean": "south korea", "north korean": "north korea", "taiwanese": "taiwan",
    "mongolian": "mongolia", "indian": "india", "pakistani": "pakistan", "bangladeshi": "bangladesh",
    "nepali": "nepal", "nepalese": "nepal", "sri lankan": "sri lanka", "afghan": "afghanistan",
    "iranian": "iran", "iraqi": "iraq", "israeli": "israel", "saudi": "saudi arabia", "emirati": "united arab emirates",
    "qatari": "qatar", "kuwaiti": "kuwait", "omani": "oman", "yemeni": "yemen", "syrian": "syria", "lebanese": "lebanon",
    "jordanian": "jordan", "turkish": "turkey", "egyptian": "egypt", "libyan": "libya", "tunisian": "tunisia",
    "algerian": "algeria", "moroccan": "morocco", "sudanese": "sudan", "ethiopian": "ethiopia", "kenyan": "kenya",
    "tanzanian": "tanzania", "ugandan": "uganda", "nigerian": "nigeria", "ghanaian": "ghana", "senegalese": "senegal",
    "south african": "south africa", "zimbabwean": "zimbabwe", "zambian": "zambia", "angolan": "angola",
    "russian": "russia", "ukrainian": "ukraine", "belarusian": "belarus", "polish": "poland", "czech": "czechia",
    "slovak": "slovakia", "hungarian": "hungary", "romanian": "romania", "bulgarian": "bulgaria", "serbian": "serbia",
    "croatian": "croatia", "slovenian": "slovenia", "bosnian": "bosnia and herzegovina", "albanian": "albania",
    "greek": "greece", "italian": "italy", "spanish": "spain", "portuguese": "portugal", "french": "france",
    "german": "germany", "austrian": "austria", "swiss": "switzerland", "dutch": "netherlands", "belgian": "belgium",
    "luxembourgish": "luxembourg", "irish": "ireland", "british": "united kingdom", "scottish": "united kingdom",
    "english": "united kingdom", "welsh": "united kingdom", "estonian": "estonia", "latvian": "latvia",
    "lithuanian": "lithuania", "american": "united states", "canadian": "canada", "mexican": "mexico",
    "cuban": "cuba", "brazilian": "brazil", "argentine": "argentina", "argentinian": "argentina", "chilean": "chile",
    "peruvian": "peru", "colombian": "colombia", "venezuelan": "venezuela", "bolivian": "bolivia",
    "ecuadorian": "ecuador", "uruguayan": "uruguay", "paraguayan": "paraguay", "australian": "australia",
    "new zealand": "new zealand", "kiwi": "new zealand", "fijian": "fiji", "papuan": "papua new guinea",
    "kazakh": "kazakhstan", "uzbek": "uzbekistan", "georgian": "georgia", "armenian": "armenia",
    "azerbaijani": "azerbaijan", "maltese": "malta", "cypriot": "cyprus",
}

COUNTRY_SET = set(COUNTRY_CANON) | set(COUNTRY_ALIASES)

_PLACE_STOP = {
    "the", "a", "an", "please", "tell", "me", "now", "today", "tonight", "tomorrow", "right", "currently", "current",
    "there", "here", "like", "weather", "temperature", "forecast", "condition", "conditions", "report", "update",
    "about", "is", "what", "whats", "how", "do", "you", "know", "can", "give", "check", "outside", "for", "in", "at",
    "of", "near", "around", "country", "afternoon", "morning", "evening", "night", "weekend", "week", "day", "days",
    "hour", "hours", "summer", "winter", "this", "that", "it", "be", "will", "going", "to", "and", "or", "s",
    "celsius", "fahrenheit", "degrees", "degree", "much",
    "hari", "ini", "saat", "sekarang", "terkini", "sana", "situ", "tadi", "besok", "malam", "siang", "pagi", "sore", "cuaca",
    "kondisi", "gimana", "bagaimana", "wilayah", "kota", "negara", "daerah", "tersebut", "itu", "ya", "dong",
    "coba", "cek", "tolong", "nih", "deh",
}


def _clean_place(raw: str) -> str:
    toks = [t for t in re.split(r"\s+", (raw or "").strip(" ,.?!'\"-")) if t]
    while toks and toks[0].lower() in _PLACE_STOP:
        toks.pop(0)
    while toks and toks[-1].lower() in _PLACE_STOP:
        toks.pop()
    return " ".join(toks)


def normalize_place_name(raw: str) -> str:
    """'norwegian' / 'norwegia' -> 'Norway', 'the uk' -> 'United Kingdom', 'roma' -> 'Rome'."""
    s = re.sub(r"[^A-Za-z\u00C0-\u024F\s'\-\.]", " ", raw or "")
    s = re.sub(r"\s+", " ", s).strip(" .-'")
    low = re.sub(r"^(?:the|city of|country of|negara|kota|wilayah)\s+", "", s.lower()).strip()
    if not low:
        return ""
    id_city_map = {
        "roma": "rome", "vena": "vienna", "atena": "athens", "jenewa": "geneva", "kairo": "cairo",
        "yerusalem": "jerusalem", "mekah": "mecca", "madinah": "medina", "moskow": "moscow",
        "warsawa": "warsaw", "praha": "prague", "bukares": "bucharest", "kopenhagen": "copenhagen",
        "brussel": "brussels", "lisabon": "lisbon", "venezia": "venice", "milan": "milan",
    }
    if low in id_city_map:
        low = id_city_map[low]
    if low in DEMONYMS:
        low = DEMONYMS[low]
    if low in COUNTRY_ALIASES:
        low = COUNTRY_ALIASES[low]
    if low in COUNTRY_CANON:
        return COUNTRY_CANON[low]
    return low.title()


def is_country_name(name: str) -> bool:
    return normalize_place_name(name).lower() in COUNTRY_CANON


def extract_weather_place(low: str) -> str:
    """Pull ANY place (city / country / demonym) out of a weather-type sentence."""
    pats = [
        r"\b(?:weather|temperature|forecast|climate|raining|rain|humidity|conditions?|cuaca)\b[^?.!,]*?\b(?:in|at|for|of|near|around|di|untuk)\s+(?:the\s+)?([a-z][a-z\s'\-]{1,40})",
        r"\b(?:in|at|for|di)\s+(?:the\s+)?([a-z][a-z\s'\-]{1,40}?)\s+(?:weather|temperature|forecast|climate|cuaca)\b",
        r"^(?:the\s+)?([a-z][a-z\s'\-]{2,30}?)\s+(?:weather|temperature|forecast|cuaca)$",
    ]
    for p in pats:
        m = re.search(p, low)
        if m:
            c = _clean_place(m.group(1))
            if c:
                return c
    return ""


def extract_place_after_preposition(low: str) -> str:
    m = re.search(r"\b(?:in|at|for|of|near|around)\s+(?:the\s+)?([a-z][a-z\s'\-]{1,40})", low)
    return _clean_place(m.group(1)) if m else ""


_NEWS_LEAD = {
    "please", "can", "could", "would", "you", "give", "me", "tell", "show", "what", "what's", "whats", "is", "are",
    "the", "an", "a", "some", "latest", "current", "live", "breaking", "recent", "today's", "todays", "update",
    "updates", "news", "headlines", "headline", "situation", "stories", "story", "about", "on", "in", "from", "for",
    "of", "regarding", "concerning", "happening", "going", "with", "any", "all", "more", "new", "report", "reports",
    "berita", "kabar", "terbaru", "terkini", "info", "tolong", "kasih", "berikan", "carikan", "apa", "apaan",
    "tentang", "mengenai", "seputar", "di", "hari", "ini", "sekarang", "yang",
}
_NEWS_TAIL = {
    "right", "now", "today", "please", "currently", "at", "the", "moment", "tonight", "this", "week",
    "hari", "ini", "sekarang", "apa", "apaan", "dong", "ya", "sih", "nih", "terbaru", "terkini",
}


def extract_news_subject(text: str) -> str:
    """'Give me the NEWS UPDATE about in Russia and Ukraine' -> 'Russia and Ukraine'."""
    toks = [t for t in re.split(r"\s+", (text or "").strip(" ?.!,")) if t]
    while toks and toks[0].lower().strip(",.") in _NEWS_LEAD:
        toks.pop(0)
    while toks and toks[-1].lower().strip(",.") in _NEWS_TAIL:
        toks.pop()
    return " ".join(toks).strip(" ,.?!")


# ---------------------------------------------------------------------------
# TEXT FORMATTING
# ---------------------------------------------------------------------------
_SENT_SPLIT = re.compile(
    r"(?<!\b[A-Z]\.)(?<!\bMr\.)(?<!\bMrs\.)(?<!\bDr\.)(?<!\bSt\.)(?<!\bvs\.)(?<!\bNo\.)(?<!\bMs\.)(?<!\bJr\.)"
    r"(?<=[.!?])\s+(?=[A-Z0-9\"“(‘'])"
)


def format_paragraphs(text: str, min_len: int = 340) -> str:
    """Turn long run-on text into tidy readable paragraphs (3-4 sentences each)."""
    t = (text or "").replace("\r", "").strip()
    if not t:
        return t
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    if "\n\n" in t or len(t) < min_len:
        return t
    sents = [s.strip() for s in _SENT_SPLIT.split(t.replace("\n", " ")) if s.strip()]
    paras: List[str] = []
    cur: List[str] = []
    cur_len = 0
    for s in sents:
        cur.append(s)
        cur_len += len(s) + 1
        if (len(cur) >= 3 and cur_len >= 230) or len(cur) >= 4 or cur_len >= 430:
            paras.append(" ".join(cur))
            cur, cur_len = [], 0
    if cur:
        tail = " ".join(cur)
        if paras and len(tail) < 110:
            paras[-1] += " " + tail
        else:
            paras.append(tail)
    return "\n\n".join(paras)


def human_number(n: Any, lang: str = "en") -> str:
    try:
        v = float(n)
    except Exception:
        return str(n)
    a = abs(v)
    units = (
        ((1e12, "triliun"), (1e9, "miliar"), (1e6, "juta"), (1e3, "ribu"))
        if lang == "id"
        else ((1e12, "trillion"), (1e9, "billion"), (1e6, "million"), (1e3, "thousand"))
    )
    for div, suf in units:
        if a >= div:
            return (f"{v / div:.2f}".rstrip("0").rstrip(".")) + f" {suf}"
    return f"{v:,.0f}"


def _join_and(items: List[str], lang: str = "en") -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    conj = " dan " if lang == "id" else " and "
    return ", ".join(items[:-1]) + conj + items[-1]


# ---------------------------------------------------------------------------
# COUNTRIES (REST Countries) + WORLD BANK
# ---------------------------------------------------------------------------
_COUNTRY_CACHE: Dict[str, Dict[str, Any]] = {}
_WB_CACHE: Dict[str, Dict[str, Tuple[float, str]]] = {}
_PLACE_CACHE: Dict[str, Optional[Dict[str, Any]]] = {}


_SPARQL = """
SELECT ?kind ?val WHERE {
  ?c wdt:P297 "%ISO%".
  { ?c wdt:P37 ?x. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("lang" AS ?kind) }
  UNION { ?c wdt:P38 ?x. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("cur" AS ?kind) }
  UNION { ?c wdt:P47 ?x. ?x wdt:P297 ?iso. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("border" AS ?kind) }
  UNION { ?c wdt:P474 ?val. BIND("phone" AS ?kind) }
  UNION { ?c wdt:P1622 ?x. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("drive" AS ?kind) }
  UNION { ?c wdt:P1549 ?val. FILTER(LANG(?val)="en") BIND("demonym" AS ?kind) }
  UNION { ?c wdt:P35 ?x. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("head_state" AS ?kind) }
  UNION { ?c wdt:P6 ?x. ?x rdfs:label ?val. FILTER(LANG(?val)="en") BIND("head_gov" AS ?kind) }
}
"""


def _flag_emoji(iso2: str) -> str:
    try:
        return "".join(chr(0x1F1E6 + ord(ch) - 65) for ch in iso2.upper())
    except Exception:
        return ""


async def _wb_latest(client, iso2: str, code: str) -> Optional[float]:
    try:
        r = await client.get(
            f"https://api.worldbank.org/v2/country/{iso2}/indicator/{code}",
            params={"format": "json", "mrv": 5},
            timeout=4.0,
        )
        if r.status_code == 200:
            js = r.json()
            if isinstance(js, list) and len(js) > 1 and js[1]:
                for row in js[1]:
                    if row.get("value") is not None:
                        return float(row["value"])
    except Exception:
        pass
    return None


async def _wikidata_country_facts(client, iso2: str) -> Dict[str, List[str]]:
    facts: Dict[str, List[str]] = {}
    try:
        r = await client.get(
            "https://query.wikidata.org/sparql",
            params={"query": _SPARQL.replace("%ISO%", iso2), "format": "json"},
            headers={
                "Accept": "application/sparql-results+json",
                "User-Agent": "NoraHUD/12.0 (https://github.com/nora-hud/nora; nora.hud@example.com) python-httpx",
            },
            timeout=7.0,
        )
        if r.status_code == 200:
            for b in r.json().get("results", {}).get("bindings", []):
                kind = b["kind"]["value"]
                val = b["val"]["value"]
                if val not in facts.setdefault(kind, []):
                    facts[kind].append(val)
    except Exception:
        pass
    return facts


async def fetch_country(client, name: str) -> Optional[Dict[str, Any]]:
    """Country dossier from World Bank (+ Wikidata for languages, currency, borders, leaders)."""
    canon = normalize_place_name(name)
    key = canon.lower()
    iso2 = COUNTRY_ISO2.get(key)
    if not iso2:
        return None
    if key in _COUNTRY_CACHE:
        return _COUNTRY_CACHE[key]

    async def wb_meta():
        try:
            r = await client.get(f"https://api.worldbank.org/v2/country/{iso2}", params={"format": "json"}, timeout=4.0)
            if r.status_code == 200:
                js = r.json()
                if isinstance(js, list) and len(js) > 1 and js[1]:
                    return js[1][0]
        except Exception:
            pass
        return None

    meta, pop, area, facts = await asyncio.gather(
        wb_meta(),
        _wb_latest(client, iso2, "SP.POP.TOTL"),
        _wb_latest(client, iso2, "AG.SRF.TOTL.K2"),
        _wikidata_country_facts(client, iso2),
    )
    if not meta or not meta.get("capitalCity"):
        return None
    try:
        lat, lon = float(meta.get("latitude") or 0), float(meta.get("longitude") or 0)
    except Exception:
        lat = lon = 0.0
    data = {
        "name": canon,
        "official": "",
        "cca2": iso2,
        "capital": meta.get("capitalCity", ""),
        "capital_lat": lat,
        "capital_lon": lon,
        "population": pop or 0,
        "area": area or 0,
        "region": (meta.get("region") or {}).get("value", ""),
        "subregion": (meta.get("region") or {}).get("value", ""),
        "income": (meta.get("incomeLevel") or {}).get("value", ""),
        "languages": facts.get("lang", []),
        "currencies": facts.get("cur", []),
        "timezones": [],
        "borders": [],
        "border_names": facts.get("border", []),
        "flag_png": f"https://flagcdn.com/w320/{iso2.lower()}.png",
        "flag_emoji": _flag_emoji(iso2),
        "calling_code": ("+" + facts["phone"][0].lstrip("+")) if facts.get("phone") else "",
        "landlocked": False,
        "demonym": (facts.get("demonym") or [""])[0],
        "driving_side": (facts.get("drive") or [""])[0].replace("-hand traffic", "").replace(" traffic", ""),
        "facts_ok": bool(facts),
        "head_state": facts.get("head_state", [])[:1],
        "head_gov": facts.get("head_gov", [])[:1],
    }
    _COUNTRY_CACHE[key] = data
    return data


_WB_INDICATORS = {
    "gdp": "NY.GDP.MKTP.CD",
    "gdp_pc": "NY.GDP.PCAP.CD",
    "growth": "NY.GDP.MKTP.KD.ZG",
    "inflation": "FP.CPI.TOTL.ZG",
    "life": "SP.DYN.LE00.IN",
    "internet": "IT.NET.USER.ZS",
}


async def fetch_world_bank(client, cca2: str) -> Dict[str, Tuple[float, str]]:
    if not cca2:
        return {}
    if cca2 in _WB_CACHE:
        return _WB_CACHE[cca2]

    async def one(key: str, code: str):
        try:
            r = await client.get(
                f"https://api.worldbank.org/v2/country/{cca2}/indicator/{code}",
                params={"format": "json", "mrv": 4},
                timeout=4.0,
            )
            if r.status_code == 200:
                js = r.json()
                if isinstance(js, list) and len(js) > 1 and js[1]:
                    for row in js[1]:
                        if row.get("value") is not None:
                            return key, (float(row["value"]), str(row.get("date", "")))
        except Exception:
            pass
        return key, None

    results = await asyncio.gather(*[one(k, c) for k, c in _WB_INDICATORS.items()])
    out = {k: v for k, v in results if v}
    if out:
        _WB_CACHE[cca2] = out
    return out


def compose_country(c: Dict[str, Any], wb: Dict[str, Tuple[float, str]], wiki_text: str = "", lang: str = "en", concise: bool = True) -> Tuple[str, Dict[str, Any]]:
    name = c["name"]
    pop = c.get("population") or 0
    area = c.get("area") or 0
    density = round(pop / area) if area else 0
    where = c.get("subregion") or c.get("region") or ("dunia" if lang == "id" else "the world")
    official = f" (officially the {c['official']})" if c.get("official") and c["official"].lower() != name.lower() else ""

    if lang == "id":
        p1 = f"{name} adalah sebuah negara yang terletak di kawasan {where}."
        if c.get("capital"):
            p1 += f" Ibu kotanya adalah {c['capital']}."
        if c.get("income"):
            inc_id = c["income"].lower().replace("high income", "berpendapatan tinggi").replace("upper middle income", "berpendapatan menengah ke atas").replace("lower middle income", "berpendapatan menengah ke bawah").replace("low income", "berpendapatan rendah")
            p1 += f" Bank Dunia mengklasifikasikannya sebagai ekonomi {inc_id}."
        if pop:
            p1 += f" Jumlah penduduknya sekitar {human_number(pop, 'id')} jiwa"
            if area:
                p1 += f" yang tersebar di wilayah seluas kira-kira {area:,.0f} kilometer persegi, dengan kepadatan sekitar {density:,} jiwa per kilometer persegi"
            p1 += "."

        econ: List[str] = []
        if "gdp" in wb:
            econ.append(f"produk domestik bruto (PDB) sekitar {human_number(wb['gdp'][0], 'id')} dolar AS ({wb['gdp'][1]})")
        if "gdp_pc" in wb:
            econ.append(f"PDB per kapita sekitar {wb['gdp_pc'][0]:,.0f} dolar AS")
        p2 = ""
        if econ:
            p2 = f"Dari sisi ekonomi, {name} mencatat {_join_and(econ, 'id')}."
            if "growth" in wb:
                p2 += f" Pertumbuhan ekonominya tercatat sebesar {wb['growth'][0]:.1f} persen pada tahun {wb['growth'][1]}."
            if "inflation" in wb:
                p2 += f" Tingkat inflasi harga konsumen berada di angka {wb['inflation'][0]:.1f} persen."
        soc: List[str] = []
        if "life" in wb:
            soc.append(f"angka harapan hidup rata-rata mencapai {wb['life'][0]:.1f} tahun")
        if "internet" in wb:
            soc.append(f"sekitar {wb['internet'][0]:.0f} persen penduduknya terhubung ke internet")
        if soc:
            lead = "Secara sosial, " if p2 else f"Dari sisi sosial di {name}, "
            p2 = (p2 + " " if p2 else "") + f"{lead}{_join_and(soc, 'id')}."

        cult: List[str] = []
        if c.get("languages"):
            cult.append(f"Bahasa utamanya adalah {_join_and(c['languages'][:4], 'id')}")
        if c.get("currencies"):
            cult.append(f"mata uang resminya ialah {_join_and(c['currencies'][:2], 'id')}")
        p3 = ("; ".join(cult) + ".") if cult else ""
        borders = c.get("border_names") or c.get("borders") or []
        if borders:
            p3 += f" Negara ini berbatasan darat dengan {_join_and(borders[:8], 'id')}."
        elif c.get("facts_ok"):
            p3 += " Negara ini dikelilingi lautan tanpa perbatasan darat dengan negara lain."
        if c.get("calling_code"):
            p3 += f" Kode panggilan telepon internasionalnya adalah {c['calling_code']}."
        if c.get("driving_side"):
            side_id = "kanan" if "right" in c["driving_side"].lower() else "kiri"
            p3 += f" Lalu lintas kendaraan di negara ini menggunakan jalur {side_id}."
        p3 = p3.strip()

        p4 = ""
        if not concise and wiki_text and any(k in wiki_text.lower() for k in (" adalah ", " merupakan ", " terletak ", " dengan ")):
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", wiki_text) if len(s.strip()) > 25]
            p4 = " ".join(sents[:4]) if sents else ""
        if concise:
            text = f"{p1}\n\n{p3.split('.')[0]}." if p3 else p1
        else:
            text = "\n\n".join(p for p in (p1, p2, p3, p4) if p)
    else:
        p1 = f"{name}{official} is a country in {where}."
        if c.get("capital"):
            p1 += f" Its capital is {c['capital']}."
        if c.get("income"):
            p1 += f" The World Bank classifies it as a {c['income'].lower()} economy."
        if pop:
            p1 += f" About {human_number(pop)} people live there"
            if area:
                p1 += f", spread across roughly {area:,.0f} square kilometers, which works out to around {density:,} people per square kilometer"
            p1 += "."

        econ = []
        if "gdp" in wb:
            econ.append(f"a gross domestic product of about {human_number(wb['gdp'][0])} US dollars ({wb['gdp'][1]})")
        if "gdp_pc" in wb:
            econ.append(f"GDP per person of roughly {wb['gdp_pc'][0]:,.0f} US dollars")
        p2 = ""
        if econ:
            p2 = f"Economically, {name} shows {_join_and(econ)}."
            if "growth" in wb:
                p2 += f" Economic growth was {wb['growth'][0]:.1f} percent in {wb['growth'][1]}."
            if "inflation" in wb:
                p2 += f" Consumer price inflation stood at {wb['inflation'][0]:.1f} percent."
        soc = []
        if "life" in wb:
            soc.append(f"life expectancy is about {wb['life'][0]:.1f} years")
        if "internet" in wb:
            soc.append(f"around {wb['internet'][0]:.0f} percent of people use the internet")
        if soc:
            lead = "Socially, " if p2 else f"On the social side of {name}, "
            p2 = (p2 + " " if p2 else "") + f"{lead}{_join_and(soc)}."

        cult = []
        if c.get("languages"):
            cult.append(f"The main language{'s are' if len(c['languages']) > 1 else ' is'} {_join_and(c['languages'][:4])}")
        if c.get("currencies"):
            cult.append(f"the currency is the {_join_and(c['currencies'][:2])}")
        p3 = ("; ".join(cult) + ".") if cult else ""
        borders = c.get("border_names") or c.get("borders") or []
        if borders:
            p3 += f" It shares land borders with {_join_and(borders[:8])}."
        elif c.get("facts_ok"):
            p3 += " It has no land borders and is bounded entirely by the sea."
        if c.get("calling_code"):
            p3 += f" The international dialing code is {c['calling_code']}."
        if c.get("driving_side"):
            p3 += f" Traffic drives on the {c['driving_side'].replace('-hand', '').strip()} side of the road."
        p3 = p3.strip()

        p4 = ""
        if not concise and wiki_text:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", wiki_text) if len(s.strip()) > 25]
            p4 = "Background: " + " ".join(sents[:4]) if sents else ""
        if concise:
            econ_line = f" Its economy centers on {c.get('income', 'national').lower()} output" + (f" with a GDP around {human_number(wb['gdp'][0])} US dollars." if "gdp" in wb else ".")
            short_cult = f" The main language{'s are' if len(c.get('languages', [])) > 1 else ' is'} {_join_and(c.get('languages', [])[:2])}, and the currency is the {(c.get('currencies') or ['local currency'])[0]}." if c.get("languages") else ""
            text = f"{p1}\n\n{econ_line.strip()}{short_cult}"
        else:
            text = "\n\n".join(p for p in (p1, p2, p3, p4) if p)

    stats = [
        {"label": "IBU KOTA" if lang == "id" else "CAPITAL", "value": c.get("capital") or "—"},
        {"label": "POPULASI" if lang == "id" else "POPULATION", "value": human_number(pop, lang) if pop else "—"},
        {"label": "LUAS" if lang == "id" else "AREA", "value": f"{human_number(area, lang)} km²" if area else "—"},
        {"label": "KAWASAN" if lang == "id" else "REGION", "value": where},
        {"label": "BAHASA" if lang == "id" else "LANGUAGES", "value": ", ".join(c.get("languages", [])[:2]) or "—"},
        {"label": "MATA UANG" if lang == "id" else "CURRENCY", "value": (c.get("currencies") or ["—"])[0]},
    ]
    if "gdp_pc" in wb:
        stats.append({"label": "PDB / KAPITA" if lang == "id" else "GDP / PERSON", "value": f"${wb['gdp_pc'][0]:,.0f}"})
    if "life" in wb:
        stats.append({"label": "HARAPAN HIDUP" if lang == "id" else "LIFE EXPECTANCY", "value": f"{wb['life'][0]:.1f} thn" if lang == "id" else f"{wb['life'][0]:.1f} yrs"})
    module = {
        "type": "world_card",
        "badge": "WORLD ATLAS",
        "title": f"{name.upper()} // {'PROFIL NEGARA' if lang == 'id' else 'COUNTRY DOSSIER'}",
        "meta": "WORLD BANK · WIKIDATA · WIKIPEDIA",
        "image": c.get("flag_png", ""),
        "stats": stats,
        "rows": [],
    }
    return text, module


# ---------------------------------------------------------------------------
# PLACE RESOLUTION (countries -> capital, cities -> Open-Meteo geocoder)
# ---------------------------------------------------------------------------
async def resolve_place(client, raw_name: str) -> Optional[Dict[str, Any]]:
    q = normalize_place_name(raw_name)
    if not q or len(q) < 2:
        return None
    key = q.lower()
    if key in _PLACE_CACHE:
        return _PLACE_CACHE[key]

    place: Optional[Dict[str, Any]] = None
    if key in COUNTRY_CANON:
        c = await fetch_country(client, q)
        if c and c.get("capital"):
            place = {
                "name": c["capital"],
                "country": c["name"],
                "lat": float(c["capital_lat"]),
                "lon": float(c["capital_lon"]),
                "label": f"{c['capital']}, {c['name']}",
                "is_country": True,
                "country_data": c,
            }
    if place is None:
        try:
            r = await client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": q, "count": 6, "language": "en", "format": "json"},
                timeout=3.0,
            )
            if r.status_code == 200:
                results = r.json().get("results") or []
                if results:
                    exact = [x for x in results if x.get("name", "").lower() == key]
                    pool = exact or results
                    best = sorted(pool, key=lambda x: x.get("population") or 0, reverse=True)[0] if exact else pool[0]
                    label = f"{best.get('name', q)}, {best.get('country', '')}".strip(", ")
                    place = {
                        "name": best.get("name", q),
                        "country": best.get("country", ""),
                        "lat": float(best["latitude"]),
                        "lon": float(best["longitude"]),
                        "label": label,
                        "timezone": best.get("timezone", ""),
                        "country_code": best.get("country_code", ""),
                        "is_country": False,
                    }
        except Exception:
            place = None
    if place is not None:
        _PLACE_CACHE[key] = place
    return place


# ---------------------------------------------------------------------------
# EARTHQUAKES (USGS)
# ---------------------------------------------------------------------------
async def fetch_earthquakes(client, region: Optional[str] = None) -> Optional[Dict[str, Any]]:
    feeds = [("2.5_day", "past 24 hours"), ("2.5_week", "past 7 days"), ("4.5_month", "past 30 days")]
    rlow = (region or "").lower().strip()
    for feed, label in feeds:
        try:
            r = await client.get(
                f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{feed}.geojson", timeout=6.0
            )
            if r.status_code != 200:
                continue
            feats = r.json().get("features") or []
            quakes = []
            for f in feats:
                p = f.get("properties") or {}
                place = p.get("place") or ""
                if rlow and rlow not in place.lower():
                    continue
                coords = (f.get("geometry") or {}).get("coordinates") or [0, 0, 0]
                quakes.append(
                    {
                        "mag": float(p.get("mag") or 0),
                        "place": place,
                        "time": int(p.get("time") or 0),
                        "depth": float(coords[2]) if len(coords) > 2 else 0.0,
                        "tsunami": bool(p.get("tsunami")),
                        "url": p.get("url", ""),
                    }
                )
            if quakes or not rlow:
                if not quakes:
                    continue
                return {"window": label, "total": len(quakes), "quakes": quakes, "region": region}
        except Exception:
            continue
    return None


def compose_earthquakes(d: Dict[str, Any], lang: str = "en") -> Tuple[str, Dict[str, Any]]:
    qs = d["quakes"]
    where = d["region"] or ("berbagai belahan dunia" if lang == "id" else "around the world")
    strongest = max(qs, key=lambda q: q["mag"])
    latest = max(qs, key=lambda q: q["time"])

    def when(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000).strftime("%d %b pukul %H:%M" if lang == "id" else "%b %d at %H:%M")

    top = sorted(qs, key=lambda q: q["mag"], reverse=True)[:5]
    if lang == "id":
        win_id = {"past 24 hours": "24 jam terakhir", "past 7 days": "7 hari terakhir", "past 30 days": "30 hari terakhir"}.get(d["window"], d["window"])
        tsunami_note = "dengan peringatan tsunami" if strongest["tsunami"] else "tanpa peringatan tsunami"
        text = (
            f"Data USGS mencatat {d['total']} gempa di {where} dalam {win_id}, terkuat magnitudo {strongest['mag']:.1f} di {strongest['place']} ({tsunami_note}). "
            f"Gempa terbaru terjadi bermagnitudo {latest['mag']:.1f} di {latest['place']} pada {when(latest['time'])}."
        )
    else:
        tsunami_en = "with a tsunami advisory" if strongest["tsunami"] else "with no tsunami advisory"
        text = (
            f"USGS recorded {d['total']} notable earthquake{'s' if d['total'] != 1 else ''} {where} in the {d['window']}, led by M{strongest['mag']:.1f} {strongest['place']} ({tsunami_en}). "
            f"The latest event was M{latest['mag']:.1f} near {latest['place']} on {when(latest['time'])}."
        )
    module = {
        "type": "world_card",
        "badge": "USGS SEISMOLOGY",
        "title": f"EARTHQUAKE MONITOR // {(d['region'] or 'WORLDWIDE').upper()}",
        "meta": f"{d['total']} EVENTS · {d['window'].upper()}",
        "image": "",
        "stats": [
            {"label": "TERKUAT" if lang == "id" else "STRONGEST", "value": f"M{strongest['mag']:.1f}"},
            {"label": "KEJADIAN" if lang == "id" else "EVENTS", "value": str(d["total"])},
            {"label": "PERIODE" if lang == "id" else "WINDOW", "value": d["window"]},
        ],
        "rows": [
            {"title": f"M{q['mag']:.1f}  {q['place']}", "sub": f"{when(q['time'])} · depth {q['depth']:.0f} km", "right": "TSUNAMI" if q["tsunami"] else ""}
            for q in top
        ],
    }
    return text, module


# ---------------------------------------------------------------------------
# DICTIONARY
# ---------------------------------------------------------------------------
async def fetch_definition(client, word: str) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word)}", timeout=4.0)
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list) and arr:
                return arr[0]
    except Exception:
        pass
    return None


def compose_definition(entry: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    word = entry.get("word", "")
    phon = entry.get("phonetic") or next((p.get("text") for p in entry.get("phonetics", []) if p.get("text")), "")
    paras: List[str] = [f"The word \"{word}\"" + (f", pronounced {phon}," if phon else "") + " carries the following meanings."]
    rows = []
    syns: List[str] = []
    for m in (entry.get("meanings") or [])[:3]:
        pos = m.get("partOfSpeech", "")
        defs = m.get("definitions") or []
        parts = []
        for i, d in enumerate(defs[:2]):
            parts.append(d.get("definition", ""))
            if i == 0 and d.get("example"):
                parts.append(f"For example: \"{d['example']}\"")
        syns += (m.get("synonyms") or [])[:4]
        if parts:
            paras.append(f"As a {pos}, it means: " + " ".join(parts))
            rows.append({"title": pos.upper(), "sub": defs[0].get("definition", "")[:140], "right": ""})
    syns = list(dict.fromkeys(syns))[:6]
    if syns:
        paras.append("Related words include " + _join_and(syns) + ".")
    module = {
        "type": "world_card",
        "badge": "LEXICON",
        "title": f"DICTIONARY // {word.upper()}",
        "meta": phon or "ENGLISH",
        "image": "",
        "stats": [],
        "rows": rows,
    }
    return "\n\n".join(paras), module


# ---------------------------------------------------------------------------
# WORLD CLOCK (Open-Meteo timezone=auto)
# ---------------------------------------------------------------------------
async def fetch_local_time(client, place: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": place["lat"], "longitude": place["lon"], "current": "temperature_2m", "timezone": "auto"},
            timeout=3.5,
        )
        if r.status_code == 200:
            js = r.json()
            cur = js.get("current") or {}
            return {
                "timezone": js.get("timezone", ""),
                "abbr": js.get("timezone_abbreviation", ""),
                "offset": int(js.get("utc_offset_seconds", 0)),
                "local": datetime.fromisoformat(cur["time"]),
                "temp": cur.get("temperature_2m"),
            }
    except Exception:
        pass
    return None


def compose_local_time(place: Dict[str, Any], t: Dict[str, Any], lang: str = "en") -> Tuple[str, Dict[str, Any]]:
    dt: datetime = t["local"]
    clock = dt.strftime("%I:%M %p").lstrip("0")
    date = f"{dt:%A, %B} {dt.day}, {dt.year}"
    off_h = t["offset"] / 3600
    off_txt = f"UTC{'+' if off_h >= 0 else '-'}{abs(off_h):g}"
    mine = datetime.now().astimezone().utcoffset()
    my_h = (mine.total_seconds() / 3600) if mine else 0
    diff = off_h - my_h
    if lang == "id":
        if abs(diff) < 0.01:
            rel = "Waktu tersebut sama persis dengan jam pada komputer Anda."
        else:
            rel = f"Perbedaannya {abs(diff):g} jam lebih {'cepat' if diff > 0 else 'lambat'} dibandingkan waktu di komputer Anda."
        text = (
            f"Saat ini di {place['label']} menunjukkan pukul {clock}, tanggal {dt.day} {dt:%B %Y}.\n\n"
            f"Zona waktu lokalnya adalah {t['timezone']} ({off_txt}). {rel}"
        )
    else:
        if abs(diff) < 0.01:
            rel = "That is the same time as on your workstation."
        else:
            rel = f"That is {abs(diff):g} hour{'s' if abs(diff) != 1 else ''} {'ahead of' if diff > 0 else 'behind'} your workstation clock."
        text = (
            f"It is currently {clock} in {place['label']}, on {date}.\n\n"
            f"The local timezone is {t['timezone']} ({off_txt}). {rel}"
        )
    module = {
        "type": "world_card",
        "badge": "WORLD CLOCK",
        "title": f"LOCAL TIME // {place['label'].upper()}",
        "meta": f"{t['timezone']} · {off_txt}",
        "image": "",
        "stats": [
            {"label": "WAKTU LOKAL" if lang == "id" else "LOCAL TIME", "value": clock},
            {"label": "TANGGAL" if lang == "id" else "DATE", "value": f"{dt:%b} {dt.day}"},
            {"label": "ZONA" if lang == "id" else "OFFSET", "value": off_txt},
        ],
        "rows": [],
    }
    return text, module


# ---------------------------------------------------------------------------
# AIR QUALITY (Open-Meteo)
# ---------------------------------------------------------------------------
async def fetch_air_quality(client, place: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(
            "https://air-quality-api.open-meteo.com/v1/air-quality",
            params={
                "latitude": place["lat"],
                "longitude": place["lon"],
                "current": "us_aqi,pm2_5,pm10,ozone,nitrogen_dioxide,carbon_monoxide,uv_index",
                "timezone": "auto",
            },
            timeout=4.0,
        )
        if r.status_code == 200:
            cur = r.json().get("current") or {}
            if cur.get("us_aqi") is not None:
                return cur
    except Exception:
        pass
    return None


def compose_air_quality(place: Dict[str, Any], cur: Dict[str, Any], lang: str = "en") -> Tuple[str, Dict[str, Any]]:
    aqi = float(cur.get("us_aqi") or 0)
    bands = [
        (50, "Good", "Baik", "Air quality is satisfactory and poses little or no health risk.", "Kualitas udara sangat baik dan aman bagi kesehatan tanpa risiko berarti."),
        (100, "Moderate", "Sedang", "Air quality is acceptable, though unusually sensitive people may notice mild effects.", "Kualitas udara masih tergolong wajar, meski kelompok yang sangat sensitif sebaiknya tetap waspada."),
        (150, "Unhealthy for Sensitive Groups", "Tidak Sehat bagi Kelompok Sensitif", "Children, older adults, and anyone with asthma or heart conditions should limit prolonged outdoor exertion.", "Anak-anak, lansia, serta penderita asma atau gangguan jantung sebaiknya membatasi aktivitas berat di luar ruangan."),
        (200, "Unhealthy", "Tidak Sehat", "Everyone may begin to feel health effects; sensitive groups should avoid outdoor exertion and consider a mask.", "Udara dapat memicu gangguan kesehatan bagi siapa saja; gunakan masker jika harus beraktivitas di luar ruangan."),
        (300, "Very Unhealthy", "Sangat Tidak Sehat", "Health alert: everyone should reduce outdoor activity and keep windows closed.", "Peringatan kesehatan: kurangi aktivitas luar ruangan dan tutup ventilasi jendela."),
        (9999, "Hazardous", "Berbahaya", "Emergency conditions: stay indoors, use air purification, and wear an N95 mask if you must go out.", "Kondisi darurat udara: tetap berada di dalam ruangan dan gunakan masker N95 bila terpaksa keluar."),
    ]
    cat_en, cat_id, adv_en, adv_id = next((ce, ci, ae, ai) for lim, ce, ci, ae, ai in bands if aqi <= lim)
    if lang == "id":
        p1 = f"Kualitas udara di {place['label']} saat ini berada pada kategori {cat_id.lower()} dengan Indeks Kualitas Udara (US AQI) sebesar {aqi:.0f}."
        p2 = (
            f"Konsentrasi partikel halus PM2.5 tercatat sebesar {cur.get('pm2_5', 0):.1f} mikrogram per meter kubik dan partikel PM10 sebesar {cur.get('pm10', 0):.1f}. "
            f"Sementara itu kadar ozon berada pada angka {cur.get('ozone', 0):.0f}, nitrogen dioksida {cur.get('nitrogen_dioxide', 0):.0f}, dan karbon monoksida {cur.get('carbon_monoxide', 0):.0f} mikrogram per meter kubik."
        )
        advice = adv_id
        cat = cat_id
    else:
        p1 = f"The air quality in {place['label']} is currently {cat_en.lower()}, with a US Air Quality Index of {aqi:.0f}."
        p2 = (
            f"Fine particles (PM2.5) measure {cur.get('pm2_5', 0):.1f} micrograms per cubic meter and coarse particles (PM10) measure "
            f"{cur.get('pm10', 0):.1f}. Ozone is {cur.get('ozone', 0):.0f}, nitrogen dioxide is {cur.get('nitrogen_dioxide', 0):.0f}, "
            f"and carbon monoxide is {cur.get('carbon_monoxide', 0):.0f} micrograms per cubic meter."
        )
        advice = adv_en
        cat = cat_en
    module = {
        "type": "world_card",
        "badge": "AIR QUALITY",
        "title": f"AIR QUALITY INDEX // {place['label'].upper()}",
        "meta": cat.upper(),
        "image": "",
        "stats": [
            {"label": "US AQI", "value": f"{aqi:.0f}"},
            {"label": "PM2.5", "value": f"{cur.get('pm2_5', 0):.1f}"},
            {"label": "PM10", "value": f"{cur.get('pm10', 0):.1f}"},
            {"label": "OZONE", "value": f"{cur.get('ozone', 0):.0f}"},
            {"label": "NO₂", "value": f"{cur.get('nitrogen_dioxide', 0):.0f}"},
            {"label": "UV INDEX", "value": f"{cur.get('uv_index', 0):.1f}"},
        ],
        "rows": [],
    }
    return "\n\n".join([p1, p2, advice]), module


# ---------------------------------------------------------------------------
# PUBLIC HOLIDAYS (Nager.Date)
# ---------------------------------------------------------------------------
async def fetch_holidays(client, cca2: str, year: int) -> Optional[List[Dict[str, Any]]]:
    try:
        r = await client.get(f"https://date.nager.at/api/v3/PublicHolidays/{year}/{cca2}", timeout=5.0)
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list) and arr:
                return arr
    except Exception:
        pass
    return None


def compose_holidays(country: str, year: int, hols: List[Dict[str, Any]], today: datetime) -> Tuple[str, Dict[str, Any]]:
    def d(h):
        return datetime.strptime(h["date"], "%Y-%m-%d")

    upcoming = [h for h in hols if d(h).date() >= today.date()]
    show = (upcoming or hols)[:7]
    p1 = f"{country} observes {len(hols)} public holidays in {year}."
    if upcoming:
        nxt = upcoming[0]
        days = (d(nxt).date() - today.date()).days
        when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
        p1 += f" The next one is {nxt['name']} ({nxt['localName']}) on {d(nxt):%A, %B} {d(nxt).day}, which is {when}."
    else:
        p1 += " All of this year's holidays have already passed."
    p2 = "Here are the holidays coming up: " + "; ".join(f"{h['name']} on {d(h):%B} {d(h).day}" for h in show) + "."
    module = {
        "type": "world_card",
        "badge": "CALENDAR",
        "title": f"PUBLIC HOLIDAYS // {country.upper()} {year}",
        "meta": f"{len(hols)} OFFICIAL DAYS",
        "image": "",
        "stats": [],
        "rows": [
            {"title": h["name"], "sub": f"{d(h):%A, %B} {d(h).day} · {h['localName']}", "right": ""} for h in show
        ],
    }
    return "\n\n".join([p1, p2]), module


# ---------------------------------------------------------------------------
# SPACE & ASTRONOMY (Open-Notify ISS + Spaceflight News API v4)
# ---------------------------------------------------------------------------
async def fetch_space_status(client, topic: str = "") -> Optional[Dict[str, Any]]:
    async def get_iss():
        try:
            r = await client.get("http://api.open-notify.org/iss-now.json", timeout=3.5)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None

    async def get_astros():
        try:
            r = await client.get("http://api.open-notify.org/astros.json", timeout=3.5)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None

    async def get_news():
        try:
            params: Dict[str, Any] = {"limit": 5}
            if topic and topic.lower() not in {"space", "spaceflight", "astronomy", "iss", "nasa", "spacex"}:
                params["search"] = topic
            r = await client.get("https://api.spaceflightnewsapi.net/v4/articles/", params=params, timeout=4.5)
            if r.status_code == 200:
                return (r.json() or {}).get("results") or []
        except Exception:
            pass
        return []

    iss, astros, articles = await asyncio.gather(get_iss(), get_astros(), get_news())
    if not iss and not astros and not articles:
        return None
    return {"iss": iss, "astros": astros, "articles": articles, "topic": topic}


def compose_space_status(d: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    paras: List[str] = []
    stats: List[Dict[str, str]] = []
    rows: List[Dict[str, str]] = []
    iss = d.get("iss") or {}
    pos = iss.get("iss_position") or {}
    if pos.get("latitude") and pos.get("longitude"):
        lat, lon = float(pos["latitude"]), float(pos["longitude"])
        paras.append(
            f"At this exact moment, the International Space Station is orbiting Earth at approximately 408 kilometers altitude and 27,600 kilometers per hour, "
            f"currently positioned above {lat:.2f} degrees latitude and {lon:.2f} degrees longitude."
        )
        stats.append({"label": "ISS LAT / LON", "value": f"{lat:.1f}°, {lon:.1f}°"})

    astros = d.get("astros") or {}
    if astros.get("number"):
        people = astros.get("people") or []
        crafts = sorted({p.get("craft", "") for p in people if p.get("craft")})
        sample_names = [p.get("name", "") for p in people[:5] if p.get("name")]
        paras.append(
            f"There are currently {astros['number']} astronauts in orbit aboard {', '.join(crafts) or 'active orbital spacecraft'}, "
            f"including {_join_and(sample_names)}."
        )
        stats.append({"label": "HUMANS IN SPACE", "value": str(astros["number"])})

    arts = d.get("articles") or []
    if arts:
        lead_items = []
        for a in arts[:3]:
            title = (a.get("title") or "").strip().rstrip(".")
            site = a.get("news_site") or "Spaceflight News"
            summary = (a.get("summary") or "").strip()
            if summary and len(summary) > 150:
                summary = summary[:147].rsplit(" ", 1)[0] + "..."
            lead_items.append(f"{title} ({site}): {summary}" if summary else f"{title} via {site}")
            rows.append({"title": title, "sub": site, "right": (a.get("published_at") or "")[:10]})
        paras.append("Recent spaceflight developments report that: " + " ".join(lead_items))

    module = {
        "type": "world_card",
        "badge": "ORBITAL & SPACE",
        "title": "SPACE TELEMETRY & MISSION BRIEFING",
        "meta": "OPEN-NOTIFY ISS · SPACEFLIGHT NEWS",
        "image": (arts[0].get("image_url") if arts else "") or "",
        "stats": stats,
        "rows": rows[:4],
    }
    return "\n\n".join(paras), module


# ---------------------------------------------------------------------------
# ACADEMIC RESEARCH PAPERS (OpenAlex — 250M+ scholarly works)
# ---------------------------------------------------------------------------
async def fetch_academic_research(client, query: str) -> Optional[List[Dict[str, Any]]]:
    try:
        r = await client.get(
            "https://api.openalex.org/works",
            params={"search": query, "per-page": 4, "sort": "cited_by_count:desc"},
            timeout=4.5,
        )
        if r.status_code == 200:
            res = (r.json() or {}).get("results") or []
            return res or None
    except Exception:
        pass
    return None


def compose_academic_research(query: str, works: List[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    p1 = f"According to the OpenAlex global scholarly database, here are the most influential peer-reviewed research studies related to {query}."
    detail_paras: List[str] = []
    rows: List[Dict[str, str]] = []
    for w in works[:3]:
        title = (w.get("title") or "Untitled Study").strip()
        yr = w.get("publication_year") or "N/A"
        cites = int(w.get("cited_by_count") or 0)
        auths = [
            ((a.get("author") or {}).get("display_name") or "").strip()
            for a in (w.get("authorships") or [])[:3]
            if (a.get("author") or {}).get("display_name")
        ]
        auth_str = _join_and(auths) if auths else "international researchers"
        detail_paras.append(
            f"The study titled \"{title}\", published in {yr} by {auth_str}, has been cited {cites:,} times across global scientific literature."
        )
        rows.append({"title": title[:78], "sub": f"{auth_str} · {yr}", "right": f"{cites:,} cites"})

    module = {
        "type": "world_card",
        "badge": "OPENALEX RESEARCH",
        "title": f"SCHOLARLY LITERATURE // {query.upper()}",
        "meta": "250M+ PEER-REVIEWED WORKS",
        "image": "",
        "stats": [{"label": "TOP CITATIONS", "value": f"{int(works[0].get('cited_by_count') or 0):,}"}],
        "rows": rows,
    }
    return "\n\n".join([p1] + detail_paras), module


# ---------------------------------------------------------------------------
# CHEMISTRY DATABASE (PubChem NIH)
# ---------------------------------------------------------------------------
async def fetch_chemical_compound(client, name: str) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(
            f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{urllib.parse.quote(name)}/property/MolecularFormula,MolecularWeight,IUPACName,ExactMass/JSON",
            timeout=4.5,
        )
        if r.status_code == 200:
            props = ((r.json() or {}).get("PropertyTable") or {}).get("Properties") or []
            if props:
                return props[0]
    except Exception:
        pass
    return None


def compose_chemical_compound(name: str, prop: Dict[str, Any], wiki_text: str = "") -> Tuple[str, Dict[str, Any]]:
    formula = prop.get("MolecularFormula", "Unknown")
    weight = prop.get("MolecularWeight", "Unknown")
    iupac = prop.get("IUPACName", "")
    cid = prop.get("CID", "")
    p1 = (
        f"According to the National Institutes of Health PubChem database, {name} has the chemical formula {formula} "
        f"and a molecular weight of {weight} grams per mole."
    )
    if iupac:
        p1 += f" Its formal IUPAC systematic name is {iupac}."
    paras = [p1]
    if wiki_text:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", wiki_text) if len(s.strip()) > 25]
        if sents:
            paras.append(" ".join(sents[:4]))
    module = {
        "type": "world_card",
        "badge": "PUBCHEM NIH",
        "title": f"CHEMICAL COMPOUND // {name.upper()}",
        "meta": f"PUBCHEM CID {cid}" if cid else "MOLECULAR DATABASE",
        "image": "",
        "stats": [
            {"label": "FORMULA", "value": str(formula)},
            {"label": "MOL. WEIGHT", "value": f"{weight} g/mol"},
            {"label": "PUBCHEM CID", "value": str(cid or "—")},
        ],
        "rows": [{"title": "IUPAC NAME", "sub": str(iupac or name), "right": ""}],
    }
    return "\n\n".join(paras), module


# ---------------------------------------------------------------------------
# BIODIVERSITY & SPECIES TAXONOMY (GBIF)
# ---------------------------------------------------------------------------
async def fetch_species_taxonomy(client, name: str) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get("https://api.gbif.org/v1/species/match", params={"name": name}, timeout=4.0)
        if r.status_code == 200:
            js = r.json()
            if js.get("matchType") in ("EXACT", "HIGHERRANK") and js.get("scientificName"):
                return js
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# WORLD BOOK ARCHIVE (Open Library)
# ---------------------------------------------------------------------------
async def fetch_book_info(client, query: str) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(
            "https://openlibrary.org/search.json",
            params={"q": query, "limit": 3},
            timeout=4.5,
        )
        if r.status_code == 200:
            docs = (r.json() or {}).get("docs") or []
            if docs:
                return docs[0]
    except Exception:
        pass
    return None


def compose_book_info(doc: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    title = doc.get("title", "Unknown Title")
    authors = ", ".join((doc.get("author_name") or ["Unknown Author"])[:3])
    year = doc.get("first_publish_year") or "unknown year"
    editions = doc.get("edition_count") or 1
    subs = [s for s in (doc.get("subject") or [])[:5] if len(s) < 40]
    cover_i = doc.get("cover_i")
    cover_url = f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg" if cover_i else ""
    p1 = (
        f"According to the Open Library global catalog, \"{title}\" was written by {authors} and first published in {year}. "
        f"It appears across {editions} recorded editions worldwide."
    )
    paras = [p1]
    if subs:
        paras.append(f"Key subjects associated with this work include {_join_and(subs)}.")
    module = {
        "type": "world_card",
        "badge": "OPEN LIBRARY",
        "title": f"LITERATURE // {title.upper()}",
        "meta": f"FIRST PUBLISHED {year}",
        "image": cover_url,
        "stats": [
            {"label": "AUTHOR", "value": authors},
            {"label": "YEAR", "value": str(year)},
            {"label": "EDITIONS", "value": str(editions)},
        ],
        "rows": [{"title": "SUBJECTS", "sub": ", ".join(subs) or "General Literature", "right": ""}],
    }
    return "\n\n".join(paras), module

