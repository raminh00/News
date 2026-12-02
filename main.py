import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import feedparser
import jdatetime
import requests
from playwright.sync_api import sync_playwright

try:  # لوگوی کانال (فایل logo_data.py). اگر نبود، آیکون پیش‌فرض نشان داده می‌شود.
    from logo_data import LOGO_B64
except Exception:
    LOGO_B64 = ""
LOGO_URI = ("data:image/jpeg;base64," + LOGO_B64) if LOGO_B64 else ""
PULSE_SVG = ('<svg viewBox="0 0 24 24" fill="none" stroke="#e6c77a" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round"><polyline points="2,14 7,14 10,5 14,19 17,11 22,11"/></svg>')

# ───────────────────────── تنظیمات ─────────────────────────
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
CHANNEL_HANDLE = os.environ.get("CHANNEL_HANDLE", "@mathvortex369")

# لینک یک پیام داخل تاپیک اخبار گروه
GROUP_LINK = "https://t.me/c/4322922702/1397/1398"

# ارسال به کانال: فقط اگر ربات در کانال ادمین است True کنید
SEND_TO_CHANNEL = False

MAX_AGE_HOURS = 4          # فقط خبرهای N ساعت اخیر
MAX_POSTS_PER_RUN = 2      # حداکثر تعداد ارسال در هر اجرا
MIN_IMPORTANCE = "high"  # low | medium | high | breaking  (خبرهای کم‌اهمیت‌تر ارسال نمی‌شوند)
DUPLICATE_THRESHOLD = 0.55 # شباهت تیتر برای تشخیص خبر تکراری

# ساعات سکوت (به وقت تهران): در این بازه فقط خبرهای «بالا» ارسال می‌شوند
QUIET_START = 0
QUIET_END = 7

# هشدار قبل از رویداد مهم: چند دقیقه قبل از رویداد کارت هشدار ارسال شود
ALERT_WINDOW_MIN = 35

# گروه مدیریت (فقط شما و ربات): هشدار سلامت ربات به اینجا می‌آید
ADMIN_LINK = "https://t.me/c/6090175685/3"
STALE_HOURS = 8   # اگر در ساعات کاری روزهای هفته N ساعت هیچ کارتی ارسال نشد، به شما اطلاع بده

# حرکت ناگهانی قیمت: درصد تغییر در یک ساعت
SPIKE_THRESHOLDS = {"gold": 1.0, "usd": 0.5, "eur": 0.6, "gbp": 0.7, "jpy": 0.8}
SPIKE_COOLDOWN_H = 3

# منابع خبر: منابع معتبر اولویت دارند و منابع ضعیف حذف می‌شوند
TRUSTED_SOURCES = [
    "reuters", "bloomberg", "cnbc", "financial times", "wall street journal", "wsj",
    "associated press", "ap news", "marketwatch", "barron", "yahoo finance", "fxstreet", "kitco",
    "investing.com", "dailyfx", "forexlive", "action forex", "fxstreet", "forbes", "bbc", "guardian",
    "new york times", "federal reserve", "ecb", "european central bank", "fox business",
]
BLOCKED_SOURCES = [
    "cryptonews", "coinpedia", "coinrepublic", "zycrypto", "crypto news flash", "newsbtc",
    "u.today", "ambcrypto", "the market periodical", "bitcoinist",
]
CLICKBAIT = [
    r"price prediction", r"predicted to", r"\bwill (?:hit|reach|soar|explode)\b", r"how to buy",
    r"\b(?:top|best) \d+\b", r"sponsored", r"press release", r"you won'?t believe",
]
CRYPTO_RE = re.compile(r"\b(?:bitcoin|btc|crypto\w*|ethereum|ether|xrp|solana|dogecoin|altcoin\w*|stablecoin\w*)\b",
                       re.I)
OFFICIAL_FEEDS = [
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("ECB", "https://www.ecb.europa.eu/rss/press.html"),
]

# بازه‌ی مجاز ارسال کارت‌های زمان‌بندی‌شده (ساعت تهران). اگر Cronjob اشتباه تنظیم شود، خارج از این بازه ارسال نمی‌شود.
MORNING_WINDOW = (6, 12)    # برنامه‌ی امروز و سطوح کلیدی
EVENING_WINDOW = (19, 24)   # جمع‌بندی شب
WEEKLY_WINDOW = (19, 24)    # جمع‌بندی هفتگی (جمعه)

SEEN_FILE = "seen.json"

QUERIES = [
    "gold price when:1d",
    "US dollar index Fed when:1d",
    "EUR/USD euro ECB when:1d",
    "GBP/USD pound Bank of England when:1d",
    "USD/JPY yen Bank of Japan when:1d",
    "forex market dollar outlook when:1d",
]

_env_model = os.environ.get("GEMINI_MODEL", "").strip()
MODEL_CANDIDATES = ([_env_model] if _env_model else []) + [
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
_working_model = None

TEHRAN = ZoneInfo("Asia/Tehran")
WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
          "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
IMPORTANCE_RANK = {"low": 0, "medium": 1, "high": 2, "breaking": 3}


class ModelUnavailable(Exception):
    pass


SENT_ANY = False


def fa(n):
    return str(n).translate(FA_DIGITS)


# ───────────────────────── حافظه ─────────────────────────
def load_state():
    base = {"ids": [], "titles": [], "posted": [], "daily": {}, "alerted": [],
            "resulted": [], "spiked": {}, "health": {}, "last_sent": ""}
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("v") == 2:
            for k in base:
                if k in data:
                    base[k] = data[k]
    except Exception:
        pass
    return base


def save_state(state):
    if SENT_ANY:
        state["last_sent"] = datetime.now(timezone.utc).isoformat()
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"v": 2, "ids": state["ids"][-500:], "titles": state["titles"][-80:],
                   "posted": state["posted"][-150:], "daily": state["daily"],
                   "alerted": state["alerted"][-100:], "resulted": state["resulted"][-100:],
                   "spiked": state["spiked"], "health": state["health"],
                   "last_sent": state["last_sent"]}, f)


STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "as", "at", "by", "is", "are",
        "with", "after", "from", "that", "this", "its", "it", "be", "will", "says", "say"}


def norm_title(title):
    t = title.rsplit(" - ", 1)[0].lower()
    words = [w for w in re.findall(r"[a-z0-9$%.]+", t) if w not in STOP and len(w) > 1]
    return " ".join(words)


def is_duplicate(title, known):
    a = set(norm_title(title).split())
    if not a:
        return False
    for k in known:
        b = set(k.split())
        if b and len(a & b) / len(a | b) >= DUPLICATE_THRESHOLD:
            return True
    return False


def entry_id(e):
    raw = e.get("id") or e.get("link") or e.get("title", "")
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def entry_time(e):
    try:
        return parsedate_to_datetime(e.get("published")).astimezone(timezone.utc)
    except Exception:
        return None


def clean_context(raw, title):
    txt = re.sub(r"<[^>]+>", " ", html.unescape(raw or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt or norm_title(txt) == norm_title(title):
        return ""
    return txt[:500]


def is_trusted(source):
    src = (source or "").lower()
    return any(t in src for t in TRUSTED_SOURCES)


def is_blocked(item):
    src = (item.get("source") or "").lower()
    if any(b in src for b in BLOCKED_SOURCES):
        return True
    title = item.get("title", "").lower()
    if CRYPTO_RE.search(title):
        return True
    return any(re.search(p, title) for p in CLICKBAIT)


def fetch_official():
    out = []
    for name, url in OFFICIAL_FEEDS:
        try:
            for e in feedparser.parse(url).entries[:15]:
                t = entry_time(e)
                if t is None:
                    continue
                title = e.get("title", "")
                out.append({"id": entry_id(e), "title": title, "source": name, "link": e.get("link", ""),
                            "context": clean_context(e.get("summary", ""), title), "time": t,
                            "official": True})
        except Exception as ex:
            print(f"Official feed failed ({name}):", type(ex).__name__)
    return out


def fetch_news():
    items, ids = [], set()
    for q in QUERIES:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-US&gl=US&ceid=US:en"
        for e in feedparser.parse(url).entries:
            eid = entry_id(e)
            if eid in ids:
                continue
            ids.add(eid)
            t = entry_time(e)
            if t is None:
                continue
            title = e.get("title", "")
            items.append({
                "id": eid,
                "title": title,
                "source": (e.get("source") or {}).get("title", ""),
                "link": e.get("link", ""),
                "context": clean_context(e.get("summary", ""), title),
                "time": t,
            })
    for it in fetch_official():
        if it["id"] not in ids:
            ids.add(it["id"])
            items.append(it)
    # منابع رسمی و معتبر اول، بعد بقیه؛ در هر گروه جدیدترین اول
    items.sort(key=lambda x: (0 if (x.get("official") or is_trusted(x["source"])) else 1,
                              -x["time"].timestamp()))
    return items


# ───────────────────────── جمنای ─────────────────────────
PROMPT = """You are a financial-market news analyst writing for a Persian-language Telegram channel
that covers gold, the US dollar and the major forex pairs (EUR/USD, GBP/USD, USD/JPY).
Below is a news headline (with its source){ctx_note}. Use ONLY the information given.
Never invent numbers, prices, quotes or facts that are not in the text.

Headline: {title}
Source: {source}{context}

Return JSON with these keys:
- relevant: true only if the news can plausibly move gold, the US dollar, EUR/USD, GBP/USD or USD/JPY
  (Fed, ECB, Bank of England, Bank of Japan, rates, inflation, jobs data, GDP, geopolitics, central
  banks, major moves in these markets). false for cryptocurrency news, ads, opinion fluff, shopping,
  or unrelated news.
- importance: "breaking" ONLY for rare, genuinely market-shaking and unexpected developments
  (surprise central-bank decision, major war escalation, sudden crash or spike, major regulatory shock);
  "high" for major scheduled data, central-bank decisions, big geopolitical news or large price moves;
  "medium" for notable developments; "low" for minor items, routine commentary or price-recap fluff.
- headline_fa: natural, concise Persian headline, max 70 characters.
- detail_fa: one short Persian line with the key fact from the text.
- why_fa: Persian, 1-2 sentences, max 170 characters, answering "why does this matter for the market?".
  Cautious analytical tone, no financial advice, no certainty.
- gold, usd, eur, gbp, jpy: the likely short-term effect on gold (XAU/USD), the US dollar index (DXY),
  EUR/USD, GBP/USD and USD/JPY. The value describes the direction of that price: "bullish" = the price
  rises (for eur, gbp and jpy this means EUR/USD, GBP/USD or USD/JPY rising), "bearish" = it falls,
  "neutral", or "none" if the news is not relevant to that market.
  At least one of them must not be "none" when relevant is true.
- primary_asset: "gold", "usd", "eur", "gbp" or "jpy" - the market most affected by this news.
"""

STATE_ENUM = {"type": "STRING", "enum": ["bullish", "bearish", "neutral", "none"]}


def gemini_call(prompt, schema):
    global _working_model
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3,
                             "responseSchema": schema},
    }
    models = ([_working_model] if _working_model else []) + [m for m in MODEL_CANDIDATES if m != _working_model]
    last = ""
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in (1, 2):
            r = requests.post(url, json=body, headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=60)
            if r.status_code in (429, 500, 502, 503, 504):  # موقت: کمی صبر و تلاش دوباره
                last = f"{model}: HTTP {r.status_code}"
                print("Gemini temporary error:", last)
                if attempt == 1:
                    time.sleep(5)
                    continue
                break
            if r.status_code in (400, 403, 404):
                last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
                print("Model not usable:", last)
                break
            r.raise_for_status()
            _working_model = model
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
    raise ModelUnavailable(last)


NEWS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "relevant": {"type": "BOOLEAN"},
        "importance": {"type": "STRING", "enum": ["low", "medium", "high", "breaking"]},
        "headline_fa": {"type": "STRING"},
        "detail_fa": {"type": "STRING"},
        "why_fa": {"type": "STRING"},
        "gold": STATE_ENUM,
        "usd": STATE_ENUM,
        "eur": STATE_ENUM,
        "gbp": STATE_ENUM,
        "jpy": STATE_ENUM,
        "primary_asset": {"type": "STRING", "enum": ["gold", "usd", "eur", "gbp", "jpy"]},
    },
    "required": ["relevant", "importance", "headline_fa", "detail_fa", "why_fa",
                 "gold", "usd", "eur", "gbp", "jpy", "primary_asset"],
}


def analyze(item):
    ctx = item.get("context") or ""
    prompt = PROMPT.format(
        title=item["title"], source=item["source"],
        ctx_note=" and extra context from the news feed" if ctx else "",
        context=f"\nContext: {ctx}" if ctx else "")
    return gemini_call(prompt, NEWS_SCHEMA)


# ───────────────────────── قیمت‌ها، سطوح کلیدی، ترس و طمع ─────────────────────────
PRICE_ASSETS = [
    ("gold", "طلا", ["XAUUSD=X", "GC=F"], 2),
    ("usd", "دلار", ["DX-Y.NYB"], 2),
    ("eur", "یورو", ["EURUSD=X"], 4),
    ("gbp", "پوند", ["GBPUSD=X"], 4),
    ("jpy", "ین", ["USDJPY=X"], 2),
]
LONG_NAME = {"gold": "طلا (XAU/USD)", "usd": "شاخص دلار (DXY)", "eur": "یورو/دلار (EUR/USD)",
             "gbp": "پوند/دلار (GBP/USD)", "jpy": "دلار/ین (USD/JPY)"}


def fetch_gold_api():
    """قیمت اسپات طلا از یک منبع رایگان (اگر در دسترس بود)."""
    try:
        r = requests.get("https://api.gold-api.com/price/XAU", timeout=8)
        r.raise_for_status()
        d = r.json()
        price = float(d["price"])
        ts = datetime.fromisoformat(str(d["updatedAt"]).replace("Z", "+00:00")).timestamp()
        return price, int(ts)
    except Exception as ex:
        print("Gold API failed:", type(ex).__name__)
        return None


def fetch_live(key, sym):
    """تازه‌ترین قیمت: کندل یک‌دقیقه‌ای یاهو؛ برای طلا اگر منبع اسپات تازه‌تر بود همان."""
    yahoo = None
    try:
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym, safe='=')}"
               "?range=1d&interval=1m")
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}, timeout=10)
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        for t, c in zip(reversed(res["timestamp"]), reversed(res["indicators"]["quote"][0]["close"])):
            if c is not None:
                yahoo = (float(c), int(t))
                break
    except Exception as ex:
        print(f"Live price failed for {sym}:", type(ex).__name__)
    if key == "gold":
        g = fetch_gold_api()
        if g and (time.time() - g[1]) < 900:
            return g
    return yahoo


def fetch_prices():
    out = []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}
    for key, name, symbols, decimals in PRICE_ASSETS:
        for sym in symbols:
            try:
                url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym, safe='=')}"
                       "?range=1mo&interval=1d")
                r = requests.get(url, headers=headers, timeout=10)
                r.raise_for_status()
                res = r.json()["chart"]["result"][0]
                meta, q, ts = res["meta"], res["indicators"]["quote"][0], res["timestamp"]
                price = float(meta["regularMarketPrice"])
                price_ts = int(meta.get("regularMarketTime") or time.time())
                live = fetch_live(key, sym)
                if live:
                    price, price_ts = live
                rows = [(t, h, l, c) for t, h, l, c in zip(ts, q["high"], q["low"], q["close"])
                        if None not in (h, l, c)]
                closes = [x[3] for x in rows]
                if len(closes) < 2:
                    raise ValueError("not enough candles")
                pct = (price / closes[-2] - 1) * 100
                week_pct = (price / closes[-6] - 1) * 100 if len(closes) >= 6 else None
                spark = closes[-7:-1] + [price]
                last_day = datetime.fromtimestamp(rows[-1][0], timezone.utc).date()
                idx = -2 if last_day == datetime.now(timezone.utc).date() else -1
                _, ph, pl, pc = rows[idx]
                out.append({"key": key, "name": name, "price": price, "pct": pct, "week_pct": week_pct,
                            "decimals": decimals, "spark": spark, "prev": {"h": ph, "l": pl, "c": pc},
                            "ts": price_ts})
                break
            except Exception as ex:
                print(f"Price fetch failed for {sym}: {ex}")
    return out


def pivots(prev):
    h, l, c = prev["h"], prev["l"], prev["c"]
    p = (h + l + c) / 3
    return {"S2": p - (h - l), "S1": 2 * p - h, "P": p, "R1": 2 * p - l, "R2": p + (h - l)}


def spark_svg(values, color, w=58, h=26):
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = [(i * (w - 8) / (len(vals) - 1) + 4, h - 5 - (v - lo) / rng * (h - 10)) for i, v in enumerate(vals)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    lx, ly = pts[-1]
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
            f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.5" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.5" fill="{color}"/></svg>')


def tiles_html(prices, weekly=False):
    if not prices:
        return ""
    tiles = []
    for p in prices:
        price = f"{p['price']:,.{p['decimals']}f}"
        pct = p["week_pct"] if weekly else p["pct"]
        if pct is None:
            chg, color = "", "#aebbd8"
        else:
            color = "#7be0a4" if pct >= 0 else "#ff8f8f"
            arrow = "▲" if pct >= 0 else "▼"
            chg = f"{arrow} {abs(pct):.2f}%" + (" هفته" if weekly else "")
        tiles.append(f'<div class="tile"><div class="tn">{p["name"]}</div>'
                     f'<div class="tp">{price}</div>'
                     f'<div class="tc" style="color:{color}">{chg}</div>'
                     f'{spark_svg(p.get("spark"), color)}</div>')
    html_out = '<div class="ticker">' + "".join(tiles) + "</div>"
    stamps = [p["ts"] for p in prices if p.get("ts")]
    if stamps and not weekly:
        asof = datetime.fromtimestamp(min(stamps), TEHRAN).strftime("%H:%M")
        html_out += (f'<div class="asof">آخرین قیمت‌ها: {fa(asof)} به وقت تهران · داده‌ی آنلاین رایگان؛ '
                     'ممکن است چند واحد با قیمت کارگزار شما تفاوت داشته باشد</div>')
    return html_out


# ───────────────────────── ساخت کارت ─────────────────────────
def persian_date(dt_utc):
    d = dt_utc.astimezone(TEHRAN)
    j = jdatetime.datetime.fromgregorian(datetime=d)
    fa_line = f"{WEEKDAYS[d.weekday()]} {fa(j.day)} {MONTHS[j.month - 1]} {fa(j.year)}"
    return fa_line, fa(d.strftime("%H:%M"))


STATES = {
    "bullish": ("صعودی", "▲", "#7be0a4", "rgba(123,224,164,.14)", "rgba(123,224,164,.55)"),
    "bearish": ("نزولی", "▼", "#ff8f8f", "rgba(255,143,143,.14)", "rgba(255,143,143,.55)"),
    "neutral": ("نامشخص", "●", "#e6c77a", "rgba(230,199,122,.14)", "rgba(230,199,122,.55)"),
}
ASSETS = [("gold", "طلا", "#طلا"), ("usd", "دلار", "#دلار"), ("eur", "یورو/دلار", "#یورو_دلار"),
          ("gbp", "پوند/دلار", "#پوند_دلار"), ("jpy", "دلار/ین", "#دلار_ین")]
ASSET_ICON = {"gold": "Au", "usd": "$", "eur": "€", "gbp": "£", "jpy": "¥"}
# ── سیستم رنگ‌بندی: هر دسته رنگ مخصوص خودش را دارد
CAT = {
    "low": "#8fa3c7",       # خاکستری-آبی: اهمیت کم
    "medium": "#4da3ff",    # آبی: اهمیت متوسط
    "high": "#f0b429",      # طلایی: اهمیت بالا
    "breaking": "#ff4d4f",  # قرمز: فوری
    "morning": "#2ec4b6",   # فیروزه‌ای: برنامه‌ی امروز
    "levels": "#a58bff",    # بنفش: سطوح کلیدی
    "alert": "#ff9d4d",     # نارنجی: هشدار رویداد
    "evening": "#e879b9",   # سرخابی: جمع‌بندی شب
    "weekly": "#dfe7ff",    # نقره‌ای: جمع‌بندی هفتگی
    "result": "#c8e64a",    # لیمویی: نتیجه‌ی گزارش
    "spike": "#ff4d4f",     # قرمز: حرکت ناگهانی قیمت
}
CAT_LABEL = {
    "low": "اهمیت کم", "medium": "اهمیت متوسط", "high": "اهمیت بالا", "breaking": "فوری",
    "morning": "برنامه‌ی امروز", "levels": "سطوح کلیدی", "alert": "هشدار رویداد",
    "evening": "جمع‌بندی شب", "weekly": "جمع‌بندی هفتگی",
    "result": "نتیجه‌ی گزارش", "spike": "حرکت ناگهانی قیمت",
}
CAT_EMOJI = {
    "low": "⚪", "medium": "🔵", "high": "🟡", "breaking": "🔴",
    "morning": "🟢", "levels": "🟣", "alert": "🟠", "evening": "🌸", "weekly": "💠",
    "result": "📊", "spike": "⚡",
}
CAT_TEXT = {k: "#0a1330" for k in CAT}
CAT_TEXT["breaking"] = "#ffffff"
CAT_TEXT["spike"] = "#ffffff"
IMPORTANCE_UI = {
    "breaking": ("فوری", CAT["breaking"]),
    "high": ("اهمیت بالا", CAT["high"]),
    "medium": ("اهمیت متوسط", CAT["medium"]),
    "low": ("اهمیت کم", CAT["low"]),
}


def badges_html(a):
    out = []
    for key, name, _ in ASSETS:
        st = STATES.get(a.get(key))
        if not st:
            continue
        label, icon, color, bg, border = st
        out.append(f'<span class="badge" style="color:{color};background:{bg};border-color:{border}">'
                   f'{name} · {label} {icon}</span>')
    return "".join(out)


def accent_for(a):
    vals = [a.get(k) for k, _, _ in ASSETS]
    up, down = vals.count("bullish"), vals.count("bearish")
    if up > down:
        return "#5fd39a"
    if down > up:
        return "#f27a7a"
    return "#e6c77a"


def importance_chip(a):
    imp = a.get("importance")
    label, color = IMPORTANCE_UI.get(imp, IMPORTANCE_UI["medium"])
    if imp == "breaking":
        return f'<span class="chip urgent"><i></i>{label}</span>'
    return (f'<span class="chip" style="color:{color};border-color:{color}">'
            f'<i style="background:{color}"></i>{label}</span>')


TEMPLATE = """<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;700;800&family=Roboto:wght@400;500;700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
html{width:1080px;height:__H__px;overflow:hidden}
body{--cat:__CAT__;--catt:__CATT__;width:1080px;height:__H__px;position:relative;overflow:hidden;color:#f4f6fb;
  font-family:'Vazirmatn','Roboto',sans-serif;display:flex;flex-direction:column;padding:126px 60px 48px;
  background:linear-gradient(170deg,#06112a 0%,#0a1d45 52%,#071531 100%)}
.bg{position:absolute;top:0;left:0;width:1080px;height:__H__px;overflow:hidden;z-index:0}
.glow1{position:absolute;top:-260px;left:-200px;width:900px;height:900px;border-radius:50%;
  background:radial-gradient(circle,rgba(46,103,214,.38),rgba(46,103,214,0) 65%)}
.glow2{position:absolute;bottom:-300px;right:-250px;width:950px;height:950px;border-radius:50%;
  background:radial-gradient(circle,color-mix(in srgb,var(--cat) 26%,transparent),transparent 65%)}
.tint{position:absolute;top:0;left:0;right:0;height:760px;background:linear-gradient(180deg,color-mix(in srgb,var(--cat) 38%,transparent) 0%,transparent 100%)}
.band{position:absolute;top:0;left:0;right:0;height:94px;z-index:3;display:flex;align-items:center;justify-content:center;gap:28px;background:var(--cat);color:var(--catt);font-size:48px;font-weight:800;box-shadow:0 12px 50px color-mix(in srgb,var(--cat) 60%,transparent)}
.band i{width:16px;height:16px;transform:rotate(45deg);background:var(--catt);opacity:.75}
.band.breaking{background:repeating-linear-gradient(135deg,#ff4d4f 0 30px,#d42a2d 30px 60px);text-shadow:0 2px 10px rgba(0,0,0,.35)}
.bg svg{position:absolute;left:0;bottom:30px;width:1080px;height:300px;opacity:.10}
.head,.ticker,.card,.foot{position:relative;z-index:1}
.head{display:flex;justify-content:space-between;align-items:center}
.brand{display:flex;align-items:center;gap:22px}
.logo{width:100px;height:100px;border-radius:50%;border:2.5px solid rgba(230,199,122,.85);overflow:hidden;
  background:rgba(230,199,122,.08);display:flex;align-items:center;justify-content:center;
  box-shadow:0 0 34px rgba(230,199,122,.40),0 0 70px color-mix(in srgb,var(--cat) 30%,transparent)}
.logo svg{width:46px;height:46px}
.logo img{width:100%;height:100%;object-fit:cover;display:block}
.wm{position:absolute;left:50%;top:330px;width:1020px;height:1020px;margin-left:-510px;background-size:cover;
  background-position:center;opacity:.26;mix-blend-mode:screen;
  -webkit-mask-image:radial-gradient(circle,#000 28%,transparent 68%);mask-image:radial-gradient(circle,#000 28%,transparent 68%)}
.foot img{width:44px;height:44px;border-radius:50%;vertical-align:middle;margin-right:16px;
  border:1.5px solid rgba(230,199,122,.7);object-fit:cover}
.chart{margin-top:22px;padding:14px 20px 8px;border-radius:24px;background:rgba(8,20,50,.45);
  border:1.5px solid rgba(255,255,255,.08)}
.ch{display:flex;justify-content:space-between;align-items:baseline}
.cn{font-size:22px;color:#aebbd8;font-weight:500}
.cp{font-family:'Roboto',sans-serif;font-size:26px;font-weight:700;color:#fff;direction:ltr}
.cp b{font-size:22px;margin-left:8px}
.chart svg{display:block;margin-top:6px}
h1{font-size:68px;font-weight:800;line-height:1.2;
  background:linear-gradient(180deg,#f6e3a6,#c99b3c);-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{font-size:23px;color:var(--cat);margin-top:2px;font-weight:700}
.sd{display:inline-block;width:12px;height:12px;border-radius:50%;background:var(--cat);margin-left:10px}
.when{text-align:left;direction:ltr}
.when .t{font-family:'Roboto',sans-serif;font-size:46px;font-weight:700;color:#f6e3a6;line-height:1.1}
.when .d{font-size:24px;color:#aebbd8;margin-top:6px;direction:rtl;text-align:left}
.ticker{display:flex;gap:10px;margin-top:30px}
.tile{position:relative;flex:1;padding:14px 14px 12px;border-radius:22px;border:1.5px solid rgba(230,199,122,.28);
  background:linear-gradient(165deg,rgba(255,255,255,.08),rgba(255,255,255,.02))}
.tile .spark{position:absolute;left:10px;top:12px}
.asof{margin-top:10px;font-size:18px;color:#8e9bbb;line-height:1.6;position:relative;z-index:1}
.tn{font-size:21px;color:#e6c77a;font-weight:700}
.tp{font-family:'Roboto',sans-serif;font-size:30px;font-weight:700;color:#fff;margin-top:4px;direction:ltr;text-align:right}
.tc{font-family:'Roboto',sans-serif;font-size:19px;font-weight:500;margin-top:2px;direction:ltr;text-align:right}
.card{margin-top:30px;border-radius:44px;padding:44px 46px 38px;
  background:linear-gradient(165deg,rgba(255,255,255,.10),rgba(255,255,255,.03));
  border:3.5px solid var(--cat);box-shadow:0 40px 100px rgba(0,0,0,.45),0 0 60px color-mix(in srgb,var(--cat) 25%,transparent)}
.card.urgent{box-shadow:0 40px 100px rgba(0,0,0,.45),0 0 90px rgba(255,77,79,.40)}
.card:before{content:"";position:absolute;top:0;left:60px;right:60px;height:5px;border-radius:0 0 6px 6px;
  background:linear-gradient(90deg,transparent,var(--cat),transparent)}
.row{display:flex;justify-content:space-between;align-items:center}
.kick{display:flex;align-items:center;gap:16px}
.aicon{width:56px;height:56px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  font-family:'Roboto',sans-serif;font-size:25px;font-weight:700;color:#1b1406;
  background:linear-gradient(160deg,#f6e3a6,#c99b3c)}
.kicker{color:#e6c77a;font-size:26px;font-weight:700}
.chip{display:inline-flex;align-items:center;gap:10px;padding:8px 20px;border-radius:30px;
  font-size:23px;font-weight:700;border:1.5px solid}
.chip i{display:inline-block;width:12px;height:12px;border-radius:50%}
.chip.urgent{background:#ff4d4f;color:#fff;border-color:#ff4d4f;font-size:25px;padding:8px 24px}
.chip.urgent i{background:#fff}
.title{margin-top:28px;font-size:54px;font-weight:800;line-height:1.55;color:#fff}
.detail{margin-top:14px;font-size:26px;color:#aebbd8;line-height:1.7}
.why-box{margin-top:30px;padding:28px 34px;border-radius:28px;background:rgba(8,20,50,.55);
  border-right:7px solid var(--cat)}
.q{color:#e6c77a;font-size:25px;font-weight:700}
.why{margin-top:14px;font-size:35px;font-weight:700;line-height:1.8;color:#eef2fb}
.badges{margin-top:28px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.badges .lbl{font-size:24px;color:#aebbd8;margin-left:2px}
.badge{padding:11px 17px;border-radius:16px;font-size:24px;font-weight:700;border:1.5px solid}
.src{margin-top:24px;font-size:22px;color:#8e9bbb}
.foot{margin-top:auto;padding-top:20px;text-align:center}
.foot span{display:inline-block;padding:13px 40px;border-radius:50px;direction:ltr;
  font-family:'Roboto',sans-serif;font-size:29px;font-weight:500;color:#e6c77a;
  border:1.5px solid rgba(230,199,122,.45);background:rgba(230,199,122,.07)}
</style></head><body>
<div class="bg"><div class="glow1"></div><div class="glow2"></div><div class="tint"></div>__WM__
<svg viewBox="0 0 1080 300" preserveAspectRatio="none"><polyline fill="none" stroke="#e6c77a" stroke-width="3"
 points="0,230 90,200 170,215 260,150 340,170 430,95 520,130 610,70 700,110 790,60 880,95 980,40 1080,70"/></svg></div>
<div class="band __BANDCLS__"><i></i><span>__BAND__</span><i></i></div>
<div class="head">
  <div class="brand">
    <div class="logo">__LOGO__</div>
    <div><h1>بررسی مارکت</h1><div class="sub"><i class="sd"></i>__SUB__</div></div>
  </div>
  <div class="when"><div class="t">__TIME__</div><div class="d">__FA_DATE__ · به وقت تهران</div></div>
</div>
__TICKER__
<div class="card __CARDCLS__">
  <div class="row"><div class="kick"><span class="aicon">__ICON__</span><span class="kicker">__SOURCE__</span></div>__CHIP__</div>
  <div class="title">__HEADLINE__</div>
  <div class="detail">__DETAIL__</div>__CHART__
  <div class="why-box">
    <div class="q">چرا مهم است؟</div>
    <div class="why">__WHY__</div>
  </div>
  <div class="badges"><span class="lbl">اثر احتمالی:</span>__BADGES__</div>
  <div class="src">منبع: __SOURCE__</div>
</div>
<div class="foot"><span>__FOOTLOGO__ __HANDLE__</span></div>
</body></html>"""


def fill(template, values):
    base = {
        "H": "1440", "CHART": "",
        "LOGO": f'<img src="{LOGO_URI}">' if LOGO_URI else PULSE_SVG,
        "WM": f'<div class="wm" style="background-image:url({LOGO_URI})"></div>' if LOGO_URI else "",
        "FOOTLOGO": f'<img src="{LOGO_URI}">' if LOGO_URI else "",
    }
    base.update(values)
    for key, val in base.items():
        template = template.replace(f"__{key}__", val)
    return template


def build_html(item, a, prices, chart_html="", height=1440):
    fa_date, time_str = persian_date(item["time"])
    return fill(TEMPLATE, {
        "H": str(height), "CHART": chart_html,
        "SUB": "تحلیل لحظه‌ای بازار",
        "CAT": CAT.get(a.get("importance"), CAT["medium"]),
        "CATT": CAT_TEXT.get(a.get("importance"), "#0a1330"),
        "BAND": CAT_LABEL.get(a.get("importance"), "اهمیت متوسط"),
        "BANDCLS": "breaking" if a.get("importance") == "breaking" else "",
        "CARDCLS": "urgent" if a.get("importance") == "breaking" else "",
        "ICON": ASSET_ICON.get(a.get("primary_asset"), "Au"),
        "FA_DATE": fa_date,
        "TIME": time_str,
        "TICKER": tiles_html(prices),
        "CHIP": "",
        "BADGES": badges_html(a),
        "SOURCE": html.escape(item["source"] or "خبرگزاری"),
        "HEADLINE": html.escape(a["headline_fa"]),
        "DETAIL": html.escape(a["detail_fa"]),
        "WHY": html.escape(a["why_fa"]),
        "HANDLE": html.escape(CHANNEL_HANDLE),
    })


FIT_JS = """() => {
  const f = document.querySelector('.foot');
  const limit = window.innerHeight - 36;
  const els = [['.title', 54, 40], ['.why', 35, 28], ['.detail', 26, 22]];
  let k = 0;
  while (f.getBoundingClientRect().bottom > limit && k < 14) {
    k++;
    els.forEach(([sel, size, min]) => {
      document.querySelector(sel).style.fontSize = Math.max(size - 2 * k, min) + 'px';
    });
  }
}"""

FIT_ZOOM_JS = """() => {
  const f = document.querySelector('.foot');
  const card = document.querySelector('.card');
  const limit = window.innerHeight - 36;
  let z = 1, k = 0;
  while (f.getBoundingClientRect().bottom > limit && k < 16) {
    z -= 0.03; k++;
    card.style.zoom = z;
  }
}"""


def screenshot(page_html, path, fit_js, height=1440):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": height})
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.evaluate(fit_js)
        page.screenshot(path=path)
        browser.close()
    return path


def news_chart_html(key):
    """نمودار ۲۴ ساعتهٔ بازار اصلیِ خبر (جایگزین عکس خبر؛ دادهٔ واقعی و بدون مشکل حق نشر)."""
    if not key:
        return ""
    try:
        rows = fetch_intraday(key)
    except Exception:
        return ""
    if len(rows) < 30:
        return ""
    last_ts = rows[-1][0]
    day = [r for r in rows if r[0] >= last_ts - 24 * 3600] or rows[-120:]
    step = max(1, len(day) // 110)
    pts = day[::step]
    if pts[-1] != day[-1]:
        pts.append(day[-1])
    vals = [c for _, c in pts]
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    W, Hh, pad = 840, 120, 10
    xs = [pad + i * (W - 2 * pad) / (len(vals) - 1) for i in range(len(vals))]
    ys = [Hh - pad - (v - lo) / rng * (Hh - 2 * pad) for v in vals]
    pct = (vals[-1] / vals[0] - 1) * 100
    up = pct >= 0
    color = "#7be0a4" if up else "#ff8f8f"
    line = " L".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    area = f"M{line} L{xs[-1]:.1f},{Hh} L{xs[0]:.1f},{Hh} Z"
    decimals = next((d for k, _, _, d in PRICE_ASSETS if k == key), 2)
    arrow = "▲" if up else "▼"
    name = LONG_NAME.get(key, key)
    return (f'<div class="chart"><div class="ch"><span class="cn">{name} — نمودار ۲۴ ساعته</span>'
            f'<span class="cp">{vals[-1]:,.{decimals}f} <b style="color:{color}">{arrow} {abs(pct):.2f}%</b></span></div>'
            f'<svg viewBox="0 0 {W} {Hh}" preserveAspectRatio="none" width="100%" height="{Hh}">'
            f'<defs><linearGradient id="cg" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="{color}" stop-opacity=".38"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></linearGradient></defs>'
            f'<path d="{area}" fill="url(#cg)"/>'
            f'<path d="M{line}" fill="none" stroke="{color}" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="5" fill="{color}"/></svg></div>')


def render_card(item, a, prices, path="card.png"):
    chart = news_chart_html(a.get("primary_asset"))
    height = 1590 if chart else 1440
    return screenshot(build_html(item, a, prices, chart, height), path, FIT_JS, height)


# ───────────────────────── ارسال به تلگرام ─────────────────────────
def parse_tg_link(link):
    m = re.search(r"t\.me/c/(\d+)/(\d+)(?:/(\d+))?", link or "")
    if not m:
        return None
    return "-100" + m.group(1), (m.group(2) if m.group(3) else None)


def group_target():
    link = os.environ.get("GROUP_LINK", "").strip() or GROUP_LINK.strip()
    if not link:
        return None
    t = parse_tg_link(link)
    if not t:
        print("GROUP_LINK format not recognized")
    return t


def notify_admin(text):
    """پیام خصوصی به گروه مدیریت (بدون افشای توکن‌ها)."""
    t = parse_tg_link(os.environ.get("ADMIN_LINK", "").strip() or ADMIN_LINK)
    if not t:
        return
    for secret in (TELEGRAM_BOT_TOKEN, GEMINI_API_KEY):
        if secret:
            text = text.replace(secret, "***")
    data = {"chat_id": t[0], "text": text[:3500]}
    if t[1]:
        data["message_thread_id"] = t[1]
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", data=data, timeout=20)
    except Exception as ex:
        print("Admin notify failed:", type(ex).__name__)


def health_notify(state, key, text, cooldown_h=3):
    last = state["health"].get(key)
    now = datetime.now(timezone.utc)
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() / 3600 < cooldown_h:
                return
        except Exception:
            pass
    notify_admin(text)
    state["health"][key] = now.isoformat()


def send_one(path, caption, chat_id, thread_id=None, button_url=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    data = {"chat_id": chat_id, "caption": caption}
    if thread_id:
        data["message_thread_id"] = thread_id
    if button_url:
        data["reply_markup"] = json.dumps(
            {"inline_keyboard": [[{"text": "مشاهده منبع خبر 🔗", "url": button_url}]]})
    with open(path, "rb") as f:
        r = requests.post(url, data=data, files={"photo": f}, timeout=60)
    if not r.ok:
        print(f"Telegram error ({chat_id}):", r.text)
    return r.ok


def make_caption(a):
    tags = [tag for key, _, tag in ASSETS if a.get(key) in ("bullish", "bearish", "neutral")]
    tags.append("#فارکس")
    tags.append("#بررسی_مارکت")
    imp = a.get("importance", "medium")
    head = f"{CAT_EMOJI.get(imp, '🔵')} " + ("فوری | " if imp == "breaking" else "")
    return f"{head}{a['headline_fa']}\n\n{' '.join(tags)}\n\n⚠️ این محتوا توصیه‌ی مالی نیست."


def send_telegram(path, caption, link=None):
    results = []
    if SEND_TO_CHANNEL and TELEGRAM_CHAT_ID:
        results.append(send_one(path, caption, TELEGRAM_CHAT_ID, None, link))
    g = group_target()
    if g:
        results.append(send_one(path, caption, g[0], g[1], link))
    if not results:
        raise RuntimeError("No Telegram target: set GROUP_LINK in main.py (or SEND_TO_CHANNEL = True)")
    if not any(results):
        raise RuntimeError("Telegram send failed for all targets")
    global SENT_ANY
    SENT_ANY = True


# ───────────────────────── کارت‌های ویژه (صبح، شب، هشدار، هفتگی) ─────────────────────────
CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
IMPACT_DOT = {"High": "#ff7a59", "Medium": "#e6c77a"}

EXTRA_CSS = """
.sect{color:#e6c77a;font-size:28px;font-weight:700;margin-bottom:8px}
.ev{display:flex;align-items:center;gap:18px;padding:15px 0;border-bottom:1px solid rgba(255,255,255,.08)}
.ev:last-child{border-bottom:none}
.ev .dot{width:15px;height:15px;border-radius:50%;flex:none}
.ev .tm{font-family:'Roboto',sans-serif;font-size:30px;font-weight:700;color:#f6e3a6;width:92px;direction:ltr;text-align:right;flex:none}
.ev .nm{flex:1;font-size:29px;font-weight:700;line-height:1.5;color:#fff}
.ev .nm small{display:block;font-family:'Roboto',sans-serif;font-size:21px;color:#9fb0d0;font-weight:400;direction:ltr;text-align:right}
.cur{padding:4px 12px;border-radius:10px;border:1.5px solid rgba(230,199,122,.5);color:#e6c77a;
  font-family:'Roboto',sans-serif;font-size:20px;font-weight:700;flex:none}
.sumtxt{margin-top:14px;font-size:34px;font-weight:700;line-height:1.85;color:#eef2fb}
.bl{display:flex;align-items:flex-start;gap:16px;padding:12px 0}
.bl i{width:14px;height:14px;border-radius:50%;margin-top:18px;flex:none}
.bl span{font-size:28px;line-height:1.6;color:#dfe6f5;font-weight:500}
.gap{height:26px}
.lv{padding:16px 0 22px;border-bottom:1px solid rgba(255,255,255,.08)}
.lv:last-of-type{border-bottom:none}
.lh{display:flex;justify-content:space-between;align-items:baseline}
.ln{font-size:32px;font-weight:800;color:#e6c77a}
.lp{font-family:'Roboto',sans-serif;font-size:30px;font-weight:700;color:#fff;direction:ltr}
.lp small{font-size:22px;font-weight:500;margin-left:10px}
.lcols{display:flex;direction:ltr;margin-top:12px}
.lcol{flex:1;text-align:center}
.lk{font-family:'Roboto',sans-serif;font-size:20px;font-weight:700}
.lvv{font-family:'Roboto',sans-serif;font-size:23px;color:#dfe6f5;margin-top:2px}
.lbar{position:relative;height:8px;border-radius:6px;margin-top:14px;direction:ltr;
  background:linear-gradient(90deg,#3fbf86,#e6c77a 50%,#f27a7a)}
.mk{position:absolute;top:-8px;width:6px;height:24px;border-radius:3px;margin-left:-3px;background:#fff;
  box-shadow:0 0 12px rgba(255,255,255,.85)}
.fng{margin-top:14px;padding:22px 28px;border-radius:26px;background:rgba(8,20,50,.55)}
.ft{display:flex;justify-content:space-between;align-items:center}
.fv{font-family:'Roboto',sans-serif;font-size:46px;font-weight:700;color:#f6e3a6;direction:ltr}
.fl{font-size:28px;font-weight:700;color:#eef2fb}
.fl small{display:block;font-size:21px;color:#9fb0d0;font-weight:400}
.note{margin-top:14px;font-size:20px;color:#8e9bbb;line-height:1.7}
.cd{font-size:34px;font-weight:800;color:#ff9d6c}
.evt{margin-top:12px;font-size:56px;font-weight:800;line-height:1.5;color:#fff}
.evm{margin-top:6px;font-size:26px;color:#aebbd8}
.fp{display:flex;gap:16px;margin-top:26px}
.fp div{flex:1;padding:16px 22px;border-radius:22px;border:1.5px solid rgba(230,199,122,.3);background:rgba(255,255,255,.05)}
.fp b{display:block;font-size:22px;color:#e6c77a;font-weight:700}
.fp span{display:block;font-family:'Roboto',sans-serif;font-size:38px;font-weight:700;color:#fff;direction:ltr;text-align:right}
"""

_card_start = TEMPLATE.index('<div class="card')
_foot_start = TEMPLATE.index('<div class="foot">')
TEMPLATE2 = (TEMPLATE[:_card_start] + '<div class="card">__CARDBODY__</div>\n' + TEMPLATE[_foot_start:]
             ).replace("</style>", EXTRA_CSS + "</style>")


def build_extra_html(sub, body, now, ticker="", cat="morning", band=None):
    fa_date, time_str = persian_date(now)
    return fill(TEMPLATE2, {
        "SUB": sub, "CAT": CAT[cat], "CATT": CAT_TEXT[cat], "BAND": band or CAT_LABEL[cat],
        "BANDCLS": "breaking" if cat == "spike" else "", "FA_DATE": fa_date, "TIME": time_str,
        "TICKER": ticker, "CARDBODY": body, "HANDLE": html.escape(CHANNEL_HANDLE),
    })


def post_extra(sub, body, now, caption, path, ticker="", cat="morning"):
    page = build_extra_html(sub, body, now, ticker, cat)
    screenshot(page, path, FIT_ZOOM_JS)
    send_telegram(path, caption)


def is_manual():
    # فقط وقتی دستی با تیک force اجرا شود، محدودیت آخر هفته و ارسال تکراری نادیده گرفته می‌شود
    return os.environ.get("FORCE", "").strip().lower() == "true"


def outside_window(now, window):
    """True اگر ساعت فعلی خارج از بازه باشد (و اجرا دستی نیست)."""
    return (not is_manual()) and not (window[0] <= now.hour < window[1])


def market_closed_day(now):
    return now.weekday() in (5, 6)  # شنبه و یکشنبه


# ── تقویم اقتصادی
def load_calendar():
    r = requests.get(CALENDAR_URL, headers={"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"},
                     timeout=20)
    r.raise_for_status()
    out = []
    for e in r.json():
        try:
            dt = datetime.fromisoformat(e["date"]).astimezone(TEHRAN)
        except Exception:
            continue
        imp, cur = e.get("impact"), e.get("country", "")
        if imp not in IMPACT_DOT:
            continue
        if cur != "USD" and imp != "High":
            continue
        out.append({"dt": dt, "cur": cur, "title": e.get("title", ""), "impact": imp,
                    "forecast": e.get("forecast") or "", "previous": e.get("previous") or "",
                    "actual": e.get("actual") or ""})
    out.sort(key=lambda x: x["dt"])
    return out


def pick_today(cal, now):
    today = [e for e in cal if e["dt"].date() == now.date()]
    today.sort(key=lambda x: (0 if x["impact"] == "High" else 1, x["dt"]))
    return sorted(today[:6], key=lambda x: x["dt"])


def send_calendar_card(now, events, prices):
    lines = "\n".join(f"{i}. [{e['cur']}] {e['title']} (impact {e['impact']}, forecast {e['forecast'] or '-'}, "
                      f"previous {e['previous'] or '-'})" for i, e in enumerate(events))
    prompt = ("You are a macro analyst for a Persian-language market channel covering gold, the US dollar "
              "and major forex pairs. These are today's scheduled economic events:\n" + lines +
              "\n\nReturn JSON: events = for every index a short natural Persian name (title_fa), e.g. "
              "'شاخص قیمت مصرف‌کننده (CPI)'; tip_fa = 1-2 Persian sentences (max 200 characters) on what "
              "to watch today and why it matters for gold, the dollar and forex. No financial advice, "
              "no invented numbers.")
    schema = {"type": "OBJECT", "properties": {
        "events": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "i": {"type": "INTEGER"}, "title_fa": {"type": "STRING"}}, "required": ["i", "title_fa"]}},
        "tip_fa": {"type": "STRING"}}, "required": ["events", "tip_fa"]}
    res = gemini_call(prompt, schema)
    names = {x["i"]: x["title_fa"] for x in res["events"]}
    rows = []
    for i, e in enumerate(events):
        extra = []
        if e["forecast"]:
            extra.append(f"Forecast {e['forecast']}")
        if e["previous"]:
            extra.append(f"Previous {e['previous']}")
        small = f"<small>{html.escape(' · '.join(extra))}</small>" if extra else ""
        rows.append(f'<div class="ev"><i class="dot" style="background:{IMPACT_DOT[e["impact"]]}"></i>'
                    f'<div class="tm">{e["dt"].strftime("%H:%M")}</div>'
                    f'<div class="nm">{html.escape(names.get(i, e["title"]))}{small}</div>'
                    f'<span class="cur">{html.escape(e["cur"])}</span></div>')
    body = ('<div class="sect">رویدادهای مهم امروز (به وقت تهران)</div>' + "".join(rows) +
            '<div class="why-box" style="margin-top:22px"><div class="q">نکته‌ی امروز</div>'
            f'<div class="why" style="font-size:31px">{html.escape(res["tip_fa"])}</div></div>')
    caption = ("🟢 برنامه‌ی امروز بازار\n\n#تقویم_اقتصادی #طلا #دلار #فارکس #بررسی_مارکت\n\n"
               "⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("رویدادهای مهم اقتصادی", body, now, caption, "morning.png", tiles_html(prices), "morning")
    print("Posted calendar card.")
    return True


# ── سطوح کلیدی و ترس و طمع
def fmt_price(v, decimals):
    return f"{v:,.{decimals}f}"


def marker_x(price, vals):
    if price <= vals[0]:
        return 4.0
    if price >= vals[-1]:
        return 96.0
    for i in range(len(vals) - 1):
        if vals[i] <= price < vals[i + 1]:
            f = (price - vals[i]) / ((vals[i + 1] - vals[i]) or 1)
            return 10 + (i + f) * 20
    return 50.0


def level_block(p):
    lv = pivots(p["prev"])
    order = [("S2", "#7be0a4"), ("S1", "#7be0a4"), ("P", "#e6c77a"), ("R1", "#ff8f8f"), ("R2", "#ff8f8f")]
    vals = [lv[k] for k, _ in order]
    cols = "".join(f'<div class="lcol"><div class="lk" style="color:{c}">{k}</div>'
                   f'<div class="lvv">{fmt_price(lv[k], p["decimals"])}</div></div>' for k, c in order)
    pct = p["pct"]
    color = "#7be0a4" if pct >= 0 else "#ff8f8f"
    chg = f'<small style="color:{color}">{"▲" if pct >= 0 else "▼"} {abs(pct):.2f}%</small>'
    x = marker_x(p["price"], vals)
    return (f'<div class="lv"><div class="lh"><span class="ln">{LONG_NAME.get(p["key"], p["name"])}</span>'
            f'<span class="lp">{fmt_price(p["price"], p["decimals"])}{chg}</span></div>'
            f'<div class="lcols">{cols}</div>'
            f'<div class="lbar"><div class="mk" style="left:{x:.1f}%"></div></div></div>')


def send_levels_card(now, prices):
    usable = [p for p in prices if p.get("prev")]
    if not usable:
        print("No price data for levels card.")
        return False
    body = ('<div class="sect">سطوح کلیدی امروز</div>' + "".join(level_block(p) for p in usable) +
            '<div class="note">حمایت (S) · محوری (P) · مقاومت (R). سطوح از بالا، پایین و بسته‌شدن '
            'دیروز (پیوت کلاسیک) محاسبه شده‌اند و پیش‌بینی قیمت نیستند.</div>')
    caption = ("🟣 سطوح کلیدی امروز\n\n#سطوح_کلیدی #حمایت_مقاومت #طلا #دلار #فارکس #بررسی_مارکت\n\n"
               "⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("حمایت و مقاومت امروز", body, now, caption, "levels.png", "", "levels")
    print("Posted levels card.")
    return True


def run_morning():
    now = datetime.now(TEHRAN)
    if market_closed_day(now) and not is_manual():
        print("Weekend, skipping morning cards.")
        return
    if outside_window(now, MORNING_WINDOW):
        print("Outside the morning window, skipping.")
        return
    state = load_state()
    today = now.strftime("%Y-%m-%d")
    if not is_manual() and state["daily"].get("morning") == today:
        print("Morning cards already posted today.")
        return
    prices = fetch_prices()
    sent = False
    try:
        events = pick_today(load_calendar(), now)
        if events:
            sent = send_calendar_card(now, events, prices) or sent
        else:
            print("No important events today, skipping calendar card.")
    except Exception as ex:
        print("Calendar card failed:", ex)
    try:
        sent = send_levels_card(now, prices) or sent
    except Exception as ex:
        print("Levels card failed:", ex)
    if sent:
        state["daily"]["morning"] = today
        save_state(state)


# ── جمع‌بندی شب
def run_evening():
    now = datetime.now(TEHRAN)
    if market_closed_day(now) and not is_manual():
        print("Weekend, skipping evening card.")
        return
    if outside_window(now, EVENING_WINDOW):
        print("Outside the evening window, skipping.")
        return
    state = load_state()
    today = now.strftime("%Y-%m-%d")
    if not is_manual() and state["daily"].get("evening") == today:
        print("Evening card already posted today.")
        return
    posted = [p for p in state["posted"] if p.get("d") == today]
    rank = {"breaking": -1, "high": 0, "medium": 1, "low": 2}
    posted.sort(key=lambda p: rank.get(p.get("i"), 1))
    prices = fetch_prices()
    if not posted and not prices:
        print("Nothing to summarize, skipping evening card.")
        return
    price_lines = ", ".join(f"{p['name']} {p['price']:,.{p['decimals']}f} "
                            f"({p['pct']:+.2f}%)" for p in prices) or "unavailable"
    news_lines = "\n".join(f"- {p['h']}" for p in posted[:6]) or "- (no major headlines were posted today)"
    prompt = ("You are a market analyst for a Persian-language channel covering gold, the US dollar and "
              "major forex pairs. Write today's wrap-up using ONLY the data below.\n"
              f"Daily price changes: {price_lines}\nHeadlines posted today:\n{news_lines}\n\n"
              "Return JSON: summary_fa = 2-3 Persian sentences (max 320 characters) summarizing the day; "
              "watch_fa = one Persian sentence (max 150 characters) on what to keep an eye on tomorrow, "
              "kept general (do not invent specific scheduled events or numbers). "
              "No financial advice, no invented facts.")
    schema = {"type": "OBJECT", "properties": {"summary_fa": {"type": "STRING"},
              "watch_fa": {"type": "STRING"}}, "required": ["summary_fa", "watch_fa"]}
    res = gemini_call(prompt, schema)
    dots = CAT
    bullets = "".join(f'<div class="bl"><i style="background:{dots.get(p.get("i"), "#e6c77a")}"></i>'
                      f'<span>{html.escape(p["h"])}</span></div>' for p in posted[:4])
    body = ('<div class="sect">خلاصه‌ی امروز</div>'
            f'<div class="sumtxt">{html.escape(res["summary_fa"])}</div>')
    if bullets:
        body += '<div class="gap"></div><div class="sect">مهم‌ترین خبرهای امروز</div>' + bullets
    body += ('<div class="why-box" style="margin-top:22px"><div class="q">نگاه فردا</div>'
             f'<div class="why" style="font-size:31px">{html.escape(res["watch_fa"])}</div></div>')
    caption = ("🌸 جمع‌بندی بازار امروز\n\n#جمع_بندی #طلا #دلار #فارکس #بررسی_مارکت\n\n"
               "⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("خلاصه‌ی بازار امروز", body, now, caption, "evening.png", tiles_html(prices), "evening")
    state["daily"]["evening"] = today
    save_state(state)
    print("Posted evening card.")


# ── دادهٔ لحظه‌ای و نتیجهٔ گزارش‌ها
ACTUAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
UA = {"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}


def fetch_intraday(key):
    """کندل‌های ۵ دقیقه‌ای دو روز اخیر: [(timestamp, close), ...]"""
    for k, name, symbols, decimals in PRICE_ASSETS:
        if k != key:
            continue
        for sym in symbols:
            try:
                url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym, safe='=')}"
                       "?range=2d&interval=5m")
                r = requests.get(url, headers=UA, timeout=10)
                r.raise_for_status()
                res = r.json()["chart"]["result"][0]
                rows = [(t, c) for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"])
                        if c is not None]
                if len(rows) >= 12:
                    return rows
            except Exception as ex:
                print(f"Intraday fetch failed for {sym}:", type(ex).__name__)
    return []


def move_since(rows, since_ts):
    """درصد تغییر از لحظهٔ since_ts تا آخرین کندل + نقاط نمودار."""
    if not rows:
        return None
    before = [r for r in rows if r[0] <= since_ts]
    start = before[-1][1] if before else rows[0][1]
    last = rows[-1][1]
    spark = [c for t, c in rows if t >= since_ts - 1800][-24:]
    return {"pct": (last / start - 1) * 100, "start": start, "last": last, "spark": spark}


def num(s):
    m = re.search(r"-?\d+(?:\.\d+)?", (s or "").replace(",", ""))
    return float(m.group()) if m else None


def fetch_actuals():
    import xml.etree.ElementTree as ET
    r = requests.get(ACTUAL_URL, headers=UA, timeout=20)
    r.raise_for_status()
    out = {}
    for ev in ET.fromstring(r.content).iter("event"):
        title = (ev.findtext("title") or "").strip()
        cur = (ev.findtext("country") or "").strip()
        actual = (ev.findtext("actual") or "").strip()
        date = (ev.findtext("date") or "").strip()
        if title and actual:
            out.setdefault((title, cur), []).append((date, actual))
    return out


def find_actual(e, actuals):
    if e.get("actual"):
        return e["actual"]
    cands = actuals.get((e["title"], e["cur"]), [])
    if not cands:
        return ""
    target = e["dt"].astimezone(timezone.utc).date()
    best, best_gap = "", 99
    for date, val in cands:
        try:
            d = datetime.strptime(date, "%m-%d-%Y").date()
        except Exception:
            continue
        gap = abs((d - target).days)
        if gap < best_gap:
            best, best_gap = val, gap
    return best if best_gap <= 1 else ""


def moves_tiles_html(moves):
    tiles = []
    for key, name, _, decimals in PRICE_ASSETS:
        m = moves.get(key)
        if not m:
            continue
        pct = m["pct"]
        color = "#7be0a4" if pct >= 0 else "#ff8f8f"
        tiles.append(f'<div class="tile"><div class="tn">{name}</div>'
                     f'<div class="tp">{m["last"]:,.{decimals}f}</div>'
                     f'<div class="tc" style="color:{color}">{"▲" if pct >= 0 else "▼"} {abs(pct):.2f}%</div>'
                     f'{spark_svg(m["spark"], color)}</div>')
    return '<div class="ticker" style="margin-top:12px">' + "".join(tiles) + "</div>" if tiles else ""


# ── هشدار قبل از رویداد مهم
def pre_event_alert(state, now, cal):
    upcoming = []
    for e in cal:
        minutes = (e["dt"] - now).total_seconds() / 60
        key = f"{e['dt'].isoformat()}|{e['cur']}|{e['title']}"
        if minutes <= 0:
            continue
        if is_manual() or (minutes <= ALERT_WINDOW_MIN and key not in state["alerted"]):
            upcoming.append((minutes, key, e))
    if not upcoming:
        print("No event to alert about right now.")
        return False
    minutes, key, e = sorted(upcoming, key=lambda x: x[0])[0]
    prompt = ("You are a macro analyst for a Persian-language market channel covering gold, the US dollar "
              "and major forex pairs. An important economic event is about to be released:\n"
              f"[{e['cur']}] {e['title']} (forecast {e['forecast'] or '-'}, previous {e['previous'] or '-'}).\n\n"
              "Return JSON: title_fa = short natural Persian name of the event; "
              "explain_fa = one Persian sentence (max 120 characters) saying what this indicator measures; "
              "reaction_fa = 1-2 Persian sentences (max 190 characters) describing how gold, the dollar and "
              "forex pairs usually react when the actual number comes in above or below the forecast "
              "(a general relationship only). Do NOT predict the result, no financial advice, no invented numbers.")
    schema = {"type": "OBJECT", "properties": {"title_fa": {"type": "STRING"}, "explain_fa": {"type": "STRING"},
              "reaction_fa": {"type": "STRING"}}, "required": ["title_fa", "explain_fa", "reaction_fa"]}
    res = gemini_call(prompt, schema)
    mins = max(1, round(minutes))
    when = f"حدود {fa(mins)} دقیقه دیگر" if mins < 120 else f"ساعت {fa(e['dt'].strftime('%H:%M'))}"
    fp = ""
    if e["forecast"] or e["previous"]:
        fp = ('<div class="fp">'
              f'<div><b>پیش‌بینی بازار</b><span>{html.escape(e["forecast"] or "-")}</span></div>'
              f'<div><b>مقدار قبلی</b><span>{html.escape(e["previous"] or "-")}</span></div></div>')
    body = (f'<div class="cd">⏰ {when}</div>'
            f'<div class="evt">{html.escape(res["title_fa"])}</div>'
            f'<div class="evm">{html.escape(e["cur"])} · ساعت {fa(e["dt"].strftime("%H:%M"))} به وقت تهران</div>'
            f'{fp}'
            '<div class="why-box" style="margin-top:28px">'
            '<div class="q">این گزارش چیست؟</div>'
            f'<div class="why" style="font-size:31px">{html.escape(res["explain_fa"])}</div></div>'
            '<div class="why-box" style="margin-top:20px"><div class="q">واکنش معمول بازار</div>'
            f'<div class="why" style="font-size:31px">{html.escape(res["reaction_fa"])}</div></div>')
    caption = (f"🟠 هشدار رویداد مهم | {res['title_fa']}\n\n"
               "#هشدار #تقویم_اقتصادی #طلا #دلار #فارکس #بررسی_مارکت\n\n⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("گزارش مهم در راه است", body, now, caption, "alert.png", tiles_html(fetch_prices()), "alert")
    state["alerted"].append(key)
    print("Posted alert for:", e["title"])
    return True


# ── کارت نتیجهٔ گزارش (واقعی در برابر پیش‌بینی)
def result_card(state, now, cal):
    due = []
    for e in cal:
        minutes_ago = (now - e["dt"]).total_seconds() / 60
        key = f"{e['dt'].isoformat()}|{e['cur']}|{e['title']}"
        if minutes_ago < 2 or minutes_ago > 180:
            continue
        if key in state["resulted"] and not is_manual():
            continue
        due.append((minutes_ago, key, e))
    if not due:
        return False
    try:
        actuals = fetch_actuals()
    except Exception as ex:
        print("Actuals fetch failed:", type(ex).__name__)
        actuals = {}
    for minutes_ago, key, e in sorted(due, key=lambda x: x[0]):
        actual = find_actual(e, actuals)
        if not actual:
            continue
        fnum, anum = num(e["forecast"]), num(actual)
        if fnum is None or anum is None:
            verdict, vcolor = "", "#e6c77a"
        elif abs(anum - fnum) < 1e-9:
            verdict, vcolor = "مطابق پیش‌بینی ●", "#e6c77a"
        elif anum > fnum:
            verdict, vcolor = "بالاتر از پیش‌بینی ▲", "#c8e64a"
        else:
            verdict, vcolor = "پایین‌تر از پیش‌بینی ▼", "#c8e64a"
        moves = {}
        since = e["dt"].timestamp()
        for key_a, _, _, _ in PRICE_ASSETS:
            m = move_since(fetch_intraday(key_a), since)
            if m:
                moves[key_a] = m
        moves_txt = ", ".join(f"{n} {moves[k]['pct']:+.2f}%" for k, n, _, _ in PRICE_ASSETS if k in moves) or "unavailable"
        prompt = ("You are a macro analyst for a Persian-language market channel covering gold, the US dollar "
                  "and major forex pairs. An economic figure was just released:\n"
                  f"[{e['cur']}] {e['title']}: actual {actual}, forecast {e['forecast'] or '-'}, "
                  f"previous {e['previous'] or '-'}.\nObserved price moves since the release: {moves_txt}.\n\n"
                  "Return JSON: title_fa = short natural Persian name of the event; "
                  "meaning_fa = 2 Persian sentences (max 230 characters) saying what the result means compared "
                  "with the forecast and describing the observed market moves. Do not claim certain causality, "
                  "do not predict, no financial advice, no invented numbers.")
        schema = {"type": "OBJECT", "properties": {"title_fa": {"type": "STRING"}, "meaning_fa": {"type": "STRING"}},
                  "required": ["title_fa", "meaning_fa"]}
        res = gemini_call(prompt, schema)
        fp = ('<div class="fp">'
              f'<div><b>پیش‌بینی</b><span>{html.escape(e["forecast"] or "-")}</span></div>'
              f'<div style="border-color:{CAT["result"]}"><b style="color:{CAT["result"]}">نتیجه</b>'
              f'<span style="color:{CAT["result"]}">{html.escape(actual)}</span></div>'
              f'<div><b>قبلی</b><span>{html.escape(e["previous"] or "-")}</span></div></div>')
        vline = f'<div class="evm" style="color:{vcolor};font-weight:700;font-size:30px">{verdict}</div>' if verdict else ""
        body = ('<div class="cd" style="color:var(--cat)">📊 نتیجه‌ی گزارش اعلام شد</div>'
                f'<div class="evt">{html.escape(res["title_fa"])}</div>{vline}{fp}'
                '<div class="sect" style="margin-top:26px">واکنش بازار از لحظه‌ی انتشار</div>'
                f'{moves_tiles_html(moves)}'
                '<div class="why-box" style="margin-top:22px"><div class="q">یعنی چه؟</div>'
                f'<div class="why" style="font-size:30px">{html.escape(res["meaning_fa"])}</div></div>')
        caption = (f"📊 نتیجه‌ی گزارش | {res['title_fa']}\n\n"
                   "#نتیجه_گزارش #تقویم_اقتصادی #طلا #دلار #فارکس #بررسی_مارکت\n\n⚠️ این محتوا توصیه‌ی مالی نیست.")
        post_extra("اعداد واقعی در برابر پیش‌بینی", body, now, caption, "result.png", "", "result")
        state["resulted"].append(key)
        print("Posted result for:", e["title"])
        return True
    print("Results not available yet.")
    return False


# ── حرکت ناگهانی قیمت
def spike_alert(state, now):
    best = None
    for key, name, _, decimals in PRICE_ASSETS:
        rows = fetch_intraday(key)
        if len(rows) < 14:
            continue
        last_ts = rows[-1][0]
        m = move_since(rows, last_ts - 3600)
        if not m:
            continue
        ratio = abs(m["pct"]) / SPIKE_THRESHOLDS[key]
        last_alert = state["spiked"].get(key)
        cooling = False
        if last_alert:
            try:
                cooling = (datetime.now(timezone.utc) - datetime.fromisoformat(last_alert)
                           ).total_seconds() / 3600 < SPIKE_COOLDOWN_H
            except Exception:
                pass
        if (ratio >= 1 and not cooling) or (is_manual() and (best is None or ratio > best[0])):
            if best is None or ratio > best[0]:
                best = (ratio, key, name, decimals, m)
    if not best:
        return False
    ratio, key, name, decimals, m = best
    name = LONG_NAME.get(key, name)
    pct = m["pct"]
    up = pct >= 0
    color = "#7be0a4" if up else "#ff8f8f"
    verb = "رشد کرد" if up else "افت کرد"
    pct_fa = fa(f"{abs(pct):.1f}").replace(".", "/")
    recent = [p["h"] for p in state["posted"] if p.get("d") == now.strftime("%Y-%m-%d")][-2:]
    news = ""
    if recent:
        news = ('<div class="gap"></div><div class="sect">آخرین خبرهای کانال</div>' +
                "".join(f'<div class="bl"><i style="background:#e6c77a"></i><span>{html.escape(h)}</span></div>'
                        for h in recent))
    big_spark = spark_svg(m["spark"], color, 220, 90).replace('class="spark"', 'class="spark" style="top:auto;bottom:26px;left:26px"')
    arrow = "▲" if up else "▼"
    tile = ('<div class="ticker" style="margin-top:14px"><div class="tile" style="padding:24px 26px">'
            f'<div class="tn" style="font-size:28px">{name}</div>'
            f'<div class="tp" style="font-size:54px">{m["last"]:,.{decimals}f}</div>'
            f'<div class="tc" style="color:{color};font-size:30px">{arrow} {abs(pct):.2f}% در یک ساعت</div>'
            f'{big_spark}</div></div>')
    fp = ('<div class="fp">'
          f'<div><b>یک ساعت پیش</b><span>{m["start"]:,.{decimals}f}</span></div>'
          f'<div><b>اکنون</b><span>{m["last"]:,.{decimals}f}</span></div></div>')
    body = (f'<div class="cd" style="color:#ff8f8f">⚡ حرکت ناگهانی قیمت</div>'
            f'<div class="evt">{name} در یک ساعت گذشته {pct_fa}٪ {verb}</div>{tile}{fp}{news}'
            '<div class="note">این کارت فقط تغییر قیمت را نشان می‌دهد و علت حرکت لزوماً مشخص نیست. '
            'خبرهای مرتبط را در همین گروه دنبال کنید.</div>')
    caption = (f"⚡ حرکت ناگهانی | {name} {abs(pct):.1f}% {'رشد' if up else 'افت'} در یک ساعت\n\n"
               "#حرکت_ناگهانی #طلا #دلار #فارکس #بررسی_مارکت\n\n⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("تغییر قیمت در یک ساعت", body, now, caption, "spike.png", "", "spike")
    state["spiked"][key] = datetime.now(timezone.utc).isoformat()
    print("Posted spike for:", name)
    return True


def run_alert():
    now = datetime.now(TEHRAN)
    if market_closed_day(now) and not is_manual():
        print("Weekend, skipping alerts.")
        return
    state = load_state()
    changed = False
    if is_manual():
        notify_admin("✅ تست اتصال: ربات به گروه مدیریت وصل است. هشدارهای سلامت ربات از این به بعد اینجا می‌آید.")
    try:
        cal = [e for e in load_calendar() if e["impact"] == "High"]
    except Exception as ex:
        print("Calendar load failed:", type(ex).__name__)
        cal = []
    for step in (lambda: pre_event_alert(state, now, cal),
                 lambda: result_card(state, now, cal),
                 lambda: spike_alert(state, now)):
        try:
            changed = step() or changed
        except ModelUnavailable as ex:
            health_notify(state, "gemini", f"⚠️ هیچ‌کدام از مدل‌های جمنای پاسخ ندادند.\n{ex}")
        except Exception as ex:
            print("Alert step failed:", type(ex).__name__, str(ex)[:200])
    if changed or is_manual():
        save_state(state)


# ── جمع‌بندی هفتگی
def run_weekly():
    now = datetime.now(TEHRAN)
    if now.weekday() != 4 and not is_manual():  # جمعه
        print("Not Friday, skipping weekly card.")
        return
    if outside_window(now, WEEKLY_WINDOW):
        print("Outside the weekly window, skipping.")
        return
    state = load_state()
    today = now.strftime("%Y-%m-%d")
    if not is_manual() and state["daily"].get("weekly") == today:
        print("Weekly card already posted today.")
        return
    prices = fetch_prices()
    since = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    week = [p for p in state["posted"] if p.get("d", "") >= since]
    rank = {"breaking": -1, "high": 0, "medium": 1, "low": 2}
    week.sort(key=lambda p: rank.get(p.get("i"), 1))
    if not prices and not week:
        print("Nothing to summarize for the week.")
        return
    price_lines = ", ".join(f"{p['name']} {p['week_pct']:+.2f}% this week" for p in prices
                            if p.get("week_pct") is not None) or "unavailable"
    news_lines = "\n".join(f"- {p['h']}" for p in week[:8]) or "- (no major headlines were posted this week)"
    prompt = ("You are a market analyst for a Persian-language channel covering gold, the US dollar and "
              "major forex pairs. Write the weekly wrap-up using ONLY the data below.\n"
              f"Weekly price changes: {price_lines}\nHeadlines posted this week:\n{news_lines}\n\n"
              "Return JSON: summary_fa = 3 Persian sentences (max 380 characters) summarizing the week; "
              "watch_fa = one Persian sentence (max 150 characters) on what to keep an eye on next week, "
              "kept general (no invented scheduled events or numbers). No financial advice, no invented facts.")
    schema = {"type": "OBJECT", "properties": {"summary_fa": {"type": "STRING"},
              "watch_fa": {"type": "STRING"}}, "required": ["summary_fa", "watch_fa"]}
    res = gemini_call(prompt, schema)
    dots = CAT
    bullets = "".join(f'<div class="bl"><i style="background:{dots.get(p.get("i"), "#e6c77a")}"></i>'
                      f'<span>{html.escape(p["h"])}</span></div>' for p in week[:3])
    body = ('<div class="sect">عملکرد هفته</div>' + tiles_html(prices, weekly=True) +
            '<div class="gap"></div><div class="sect">خلاصه‌ی هفته</div>'
            f'<div class="sumtxt" style="font-size:31px">{html.escape(res["summary_fa"])}</div>')
    if bullets:
        body += '<div class="gap"></div><div class="sect">مهم‌ترین خبرهای هفته</div>' + bullets
    body += ('<div class="why-box" style="margin-top:20px"><div class="q">نگاه هفته‌ی آینده</div>'
             f'<div class="why" style="font-size:30px">{html.escape(res["watch_fa"])}</div></div>')
    caption = ("💠 جمع‌بندی هفتگی بازار\n\n#جمع_بندی_هفتگی #طلا #دلار #فارکس #بررسی_مارکت\n\n"
               "⚠️ این محتوا توصیه‌ی مالی نیست.")
    post_extra("عملکرد هفته‌ی بازار", body, now, caption, "weekly.png", "", "weekly")
    state["daily"]["weekly"] = today
    save_state(state)
    print("Posted weekly card.")


# ───────────────────────── اجرای اصلی (خبرها) ─────────────────────────
def check_stale(state, now):
    if market_closed_day(now) or not (9 <= now.hour < 23):
        return
    last = state.get("last_sent")
    if not last:
        state["last_sent"] = datetime.now(timezone.utc).isoformat()
        return
    try:
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 3600
    except Exception:
        return
    if age_h >= STALE_HOURS:
        health_notify(state, "stale",
                      f"⚠️ حدود {int(age_h)} ساعت است هیچ کارتی در گروه ارسال نشده.\n"
                      "اگر خبر مهمی نبوده طبیعی است؛ در غیر این صورت تب Actions را بررسی کنید.", cooldown_h=6)


def main():
    state = load_state()
    now = datetime.now(TEHRAN)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    min_rank = IMPORTANCE_RANK[MIN_IMPORTANCE]
    if QUIET_START <= now.hour < QUIET_END:
        min_rank = IMPORTANCE_RANK["high"]
        print("Quiet hours: only high-importance news.")
    posted = 0
    check_stale(state, now)

    for item in fetch_news():
        if posted >= MAX_POSTS_PER_RUN:
            break
        if item["id"] in state["ids"] or item["time"] < cutoff:
            continue
        if is_blocked(item):
            state["ids"].append(item["id"])
            print("Skipped (blocked source/clickbait):", item["title"])
            continue
        if is_duplicate(item["title"], state["titles"]):
            state["ids"].append(item["id"])
            print("Skipped (duplicate story):", item["title"])
            continue
        try:
            a = analyze(item)
        except ModelUnavailable as ex:
            print("No Gemini model worked, stopping this run:", ex)
            health_notify(state, "gemini", f"⚠️ هیچ‌کدام از مدل‌های جمنای پاسخ ندادند و خبرها تحلیل نمی‌شوند.\n{ex}")
            break
        except Exception as ex:
            print("Gemini error:", ex)
            continue
        state["ids"].append(item["id"])
        if not a.get("relevant"):
            print("Skipped (not relevant):", item["title"])
            continue
        if IMPORTANCE_RANK.get(a.get("importance"), 1) < min_rank:
            print("Skipped (low importance):", item["title"])
            continue
        state["titles"].append(norm_title(item["title"]))
        prices = fetch_prices()
        path = render_card(item, a, prices)
        send_telegram(path, make_caption(a), item.get("link"))
        state["posted"].append({
            "d": now.strftime("%Y-%m-%d"), "h": a["headline_fa"],
            "i": a.get("importance", "medium"),
            "gold": a.get("gold"), "usd": a.get("usd"), "eur": a.get("eur"), "gbp": a.get("gbp"), "jpy": a.get("jpy"),
        })
        print("Posted:", item["title"])
        posted += 1

    save_state(state)
    if posted == 0:
        print("No new relevant news this run.")


def run_mode(mode):
    if mode == "morning":
        run_morning()
    elif mode == "evening":
        run_evening()
    elif mode == "alert":
        run_alert()
    elif mode == "weekly":
        run_weekly()
    else:
        return main()


if __name__ == "__main__":
    mode = os.environ.get("MODE", "news").strip().lower()
    try:
        code = run_mode(mode)
    except Exception as ex:
        notify_admin(f"❌ خطا در اجرای ربات (حالت {mode}):\n{type(ex).__name__}: {str(ex)[:300]}")
        raise
    sys.exit(code)
