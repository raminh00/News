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
MAX_POSTS_PER_RUN = 1      # حداکثر تعداد ارسال در هر اجرا
MIN_IMPORTANCE = "medium"  # low | medium | high  (خبرهای کم‌اهمیت‌تر ارسال نمی‌شوند)
DUPLICATE_THRESHOLD = 0.55 # شباهت تیتر برای تشخیص خبر تکراری

SEEN_FILE = "seen.json"

QUERIES = [
    "gold price when:1d",
    "bitcoin price when:1d",
    "US dollar index Fed when:1d",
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
IMPORTANCE_RANK = {"low": 0, "medium": 1, "high": 2}


class ModelUnavailable(Exception):
    pass


def fa(n):
    return str(n).translate(FA_DIGITS)


# ───────────────────────── حافظه‌ی اخبار دیده‌شده ─────────────────────────
def load_state():
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("v") == 2:
            return {"ids": list(data.get("ids", [])), "titles": list(data.get("titles", [])),
                    "posted": list(data.get("posted", [])), "daily": dict(data.get("daily", {}))}
    except Exception:
        pass
    return {"ids": [], "titles": [], "posted": [], "daily": {}}


def save_state(state):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"v": 2, "ids": state["ids"][-500:], "titles": state["titles"][-80:],
                   "posted": state["posted"][-40:], "daily": state.get("daily", {})}, f)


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
            items.append({
                "id": eid,
                "title": e.get("title", ""),
                "source": (e.get("source") or {}).get("title", ""),
                "link": e.get("link", ""),
                "time": t,
            })
    items.sort(key=lambda x: x["time"], reverse=True)
    return items


# ───────────────────────── تحلیل با جمنای ─────────────────────────
PROMPT = """You are a financial-market news analyst writing for a Persian-language Telegram channel
that covers gold, the US dollar and Bitcoin.
Below is a news headline (with its source). Use ONLY the information in the headline.
Never invent numbers, prices, quotes or facts that are not in the headline.

Headline: {title}
Source: {source}

Return JSON with these keys:
- relevant: true only if the news can plausibly move gold, the US dollar or Bitcoin
  (Fed, rates, inflation, jobs data, geopolitics, central banks, ETF flows, crypto regulation,
  major moves in these assets). false for ads, opinion fluff, shopping, or unrelated news.
- importance: "high" for major scheduled data, central-bank decisions, big geopolitical shocks or
  large price moves; "medium" for notable developments; "low" for minor items, routine commentary
  or price-recap fluff.
- headline_fa: natural, concise Persian headline, max 70 characters.
- detail_fa: one short Persian line with the key fact from the headline.
- why_fa: Persian, 1-2 sentences, max 170 characters, answering "why does this matter for the market?".
  Cautious analytical tone, no financial advice, no certainty.
- gold, usd, btc: the likely short-term effect on gold, the US dollar and Bitcoin:
  "bullish", "bearish", "neutral", or "none" if the news is not relevant to that asset.
  At least one of them must not be "none" when relevant is true.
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
        "importance": {"type": "STRING", "enum": ["low", "medium", "high"]},
        "headline_fa": {"type": "STRING"},
        "detail_fa": {"type": "STRING"},
        "why_fa": {"type": "STRING"},
        "gold": STATE_ENUM,
        "usd": STATE_ENUM,
        "btc": STATE_ENUM,
    },
    "required": ["relevant", "importance", "headline_fa", "detail_fa", "why_fa", "gold", "usd", "btc"],
}


def analyze(item):
    return gemini_call(PROMPT.format(title=item["title"], source=item["source"]), NEWS_SCHEMA)


# ───────────────────────── قیمت‌های بازار ─────────────────────────
PRICE_ASSETS = [
    ("طلا", ["XAUUSD=X", "GC=F"], 2),
    ("دلار", ["DX-Y.NYB"], 2),
    ("بیت‌کوین", ["BTC-USD"], 0),
]


def fetch_prices():
    out = []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"}
    for name, symbols, decimals in PRICE_ASSETS:
        for sym in symbols:
            try:
                url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym, safe='=')}?range=1d&interval=1d"
                r = requests.get(url, headers=headers, timeout=10)
                r.raise_for_status()
                meta = r.json()["chart"]["result"][0]["meta"]
                price = float(meta["regularMarketPrice"])
                prev = meta.get("chartPreviousClose") or meta.get("previousClose")
                pct = (price / float(prev) - 1) * 100 if prev else None
                out.append({"name": name, "price": price, "pct": pct, "decimals": decimals})
                break
            except Exception as ex:
                print(f"Price fetch failed for {sym}: {ex}")
    return out


def ticker_html(prices):
    if not prices:
        return ""
    tiles = []
    for p in prices:
        price = f"{p['price']:,.{p['decimals']}f}"
        pct = p["pct"]
        if pct is None:
            chg, color = "", "#aebbd8"
        else:
            color = "#7be0a4" if pct >= 0 else "#ff8f8f"
            arrow = "▲" if pct >= 0 else "▼"
            chg = f"{arrow} {abs(pct):.2f}%"
        tiles.append(f'<div class="tile"><div class="tn">{p["name"]}</div>'
                     f'<div class="tp">{price}</div>'
                     f'<div class="tc" style="color:{color}">{chg}</div></div>')
    return '<div class="ticker">' + "".join(tiles) + "</div>"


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
ASSETS = [("gold", "طلا", "#طلا"), ("usd", "دلار", "#دلار"), ("btc", "بیت‌کوین", "#بیت_کوین")]
IMPORTANCE_UI = {
    "high": ("اهمیت بالا", "#ff9d6c"),
    "medium": ("اهمیت متوسط", "#e6c77a"),
    "low": ("اهمیت کم", "#8fa3c7"),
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
    label, color = IMPORTANCE_UI.get(a.get("importance"), IMPORTANCE_UI["medium"])
    return (f'<span class="chip" style="color:{color};border-color:{color}">'
            f'<i style="background:{color}"></i>{label}</span>')


TEMPLATE = """<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;700;800&family=Roboto:wght@400;500;700&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
html{width:1080px;height:1350px;overflow:hidden}
body{width:1080px;height:1350px;position:relative;overflow:hidden;color:#f4f6fb;
  font-family:'Vazirmatn','Roboto',sans-serif;display:flex;flex-direction:column;padding:60px 60px 52px;
  background:linear-gradient(170deg,#06112a 0%,#0a1d45 52%,#071531 100%)}
.bg{position:absolute;top:0;left:0;width:1080px;height:1350px;overflow:hidden;z-index:0}
.glow1{position:absolute;top:-260px;left:-200px;width:900px;height:900px;border-radius:50%;
  background:radial-gradient(circle,rgba(46,103,214,.38),rgba(46,103,214,0) 65%)}
.glow2{position:absolute;bottom:-300px;right:-250px;width:950px;height:950px;border-radius:50%;
  background:radial-gradient(circle,rgba(212,175,85,.20),rgba(212,175,85,0) 65%)}
.bg svg{position:absolute;left:0;bottom:30px;width:1080px;height:300px;opacity:.10}
.head,.ticker,.card,.foot{position:relative;z-index:1}
.head{display:flex;justify-content:space-between;align-items:center}
.brand{display:flex;align-items:center;gap:22px}
.logo{width:84px;height:84px;border-radius:50%;border:2px solid rgba(230,199,122,.7);
  background:rgba(230,199,122,.08);display:flex;align-items:center;justify-content:center}
.logo svg{width:46px;height:46px}
h1{font-size:68px;font-weight:800;line-height:1.2;
  background:linear-gradient(180deg,#f6e3a6,#c99b3c);-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{font-size:23px;color:#aebbd8;margin-top:2px}
.when{text-align:left;direction:ltr}
.when .t{font-family:'Roboto',sans-serif;font-size:46px;font-weight:700;color:#f6e3a6;line-height:1.1}
.when .d{font-size:24px;color:#aebbd8;margin-top:6px;direction:rtl;text-align:left}
.ticker{display:flex;gap:16px;margin-top:34px}
.tile{flex:1;padding:18px 20px;border-radius:26px;border:1.5px solid rgba(230,199,122,.28);
  background:linear-gradient(165deg,rgba(255,255,255,.08),rgba(255,255,255,.02))}
.tn{font-size:24px;color:#e6c77a;font-weight:700}
.tp{font-family:'Roboto',sans-serif;font-size:40px;font-weight:700;color:#fff;margin-top:6px;direction:ltr;text-align:right}
.tc{font-family:'Roboto',sans-serif;font-size:24px;font-weight:500;margin-top:2px;direction:ltr;text-align:right}
.card{margin-top:30px;border-radius:44px;padding:44px 46px 38px;
  background:linear-gradient(165deg,rgba(255,255,255,.10),rgba(255,255,255,.03));
  border:1.5px solid rgba(230,199,122,.35);box-shadow:0 40px 100px rgba(0,0,0,.45)}
.card:before{content:"";position:absolute;top:0;left:60px;right:60px;height:5px;border-radius:0 0 6px 6px;
  background:linear-gradient(90deg,transparent,__ACCENT__,transparent)}
.row{display:flex;justify-content:space-between;align-items:center}
.kicker{color:#e6c77a;font-size:26px;font-weight:700}
.chip{display:inline-flex;align-items:center;gap:10px;padding:8px 20px;border-radius:30px;
  font-size:23px;font-weight:700;border:1.5px solid}
.chip i{display:inline-block;width:12px;height:12px;border-radius:50%}
.title{margin-top:28px;font-size:54px;font-weight:800;line-height:1.55;color:#fff}
.detail{margin-top:14px;font-size:26px;color:#aebbd8;line-height:1.7}
.why-box{margin-top:30px;padding:28px 34px;border-radius:28px;background:rgba(8,20,50,.55);
  border-right:7px solid __ACCENT__}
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
<div class="bg"><div class="glow1"></div><div class="glow2"></div>
<svg viewBox="0 0 1080 300" preserveAspectRatio="none"><polyline fill="none" stroke="#e6c77a" stroke-width="3"
 points="0,230 90,200 170,215 260,150 340,170 430,95 520,130 610,70 700,110 790,60 880,95 980,40 1080,70"/></svg></div>
<div class="head">
  <div class="brand">
    <div class="logo"><svg viewBox="0 0 24 24" fill="none" stroke="#e6c77a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="2,14 7,14 10,5 14,19 17,11 22,11"/></svg></div>
    <div><h1>بررسی مارکت</h1><div class="sub">__SUB__</div></div>
  </div>
  <div class="when"><div class="t">__TIME__</div><div class="d">__FA_DATE__ · به وقت تهران</div></div>
</div>
__TICKER__
<div class="card">
  <div class="row"><div class="kicker">__SOURCE__</div>__CHIP__</div>
  <div class="title">__HEADLINE__</div>
  <div class="detail">__DETAIL__</div>
  <div class="why-box">
    <div class="q">چرا مهم است؟</div>
    <div class="why">__WHY__</div>
  </div>
  <div class="badges"><span class="lbl">اثر احتمالی:</span>__BADGES__</div>
  <div class="src">منبع: __SOURCE__</div>
</div>
<div class="foot"><span>__HANDLE__</span></div>
</body></html>"""


def fill(template, values):
    for key, val in values.items():
        template = template.replace(f"__{key}__", val)
    return template


def build_html(item, a, prices):
    fa_date, time_str = persian_date(item["time"])
    return fill(TEMPLATE, {
        "SUB": "تحلیل لحظه‌ای بازار",
        "ACCENT": accent_for(a),
        "FA_DATE": fa_date,
        "TIME": time_str,
        "TICKER": ticker_html(prices),
        "CHIP": importance_chip(a),
        "BADGES": badges_html(a),
        "SOURCE": html.escape(item["source"] or "خبرگزاری"),
        "HEADLINE": html.escape(a["headline_fa"]),
        "DETAIL": html.escape(a["detail_fa"]),
        "WHY": html.escape(a["why_fa"]),
        "HANDLE": html.escape(CHANNEL_HANDLE),
    })


FIT_JS = """() => {
  const f = document.querySelector('.foot');
  const limit = 1350 - 36;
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
  const limit = 1350 - 36;
  let z = 1, k = 0;
  while (f.getBoundingClientRect().bottom > limit && k < 14) {
    z -= 0.03; k++;
    card.style.zoom = z;
  }
}"""


def screenshot(page_html, path, fit_js):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1350})
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.evaluate(fit_js)
        page.screenshot(path=path)
        browser.close()
    return path


def render_card(item, a, prices, path="card.png"):
    return screenshot(build_html(item, a, prices), path, FIT_JS)


# ───────────────────────── ارسال به تلگرام ─────────────────────────
def group_target():
    link = os.environ.get("GROUP_LINK", "").strip() or GROUP_LINK.strip()
    if not link:
        return None
    m = re.search(r"t\.me/c/(\d+)/(\d+)(?:/(\d+))?", link)
    if not m:
        print("GROUP_LINK format not recognized:", link)
        return None
    chat_id = "-100" + m.group(1)
    thread_id = m.group(2) if m.group(3) else None
    return chat_id, thread_id


def send_one(path, caption, chat_id, thread_id=None, button_url=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    data = {"chat_id": chat_id, "caption": caption}
    if thread_id:
        data["message_thread_id"] = thread_id
    if button_url:
        data["reply_markup"] = json.dumps(
            {"inline_keyboard": [[{"text": "مشاهده‌ی خبر منبع 🔗", "url": button_url}]]})
    with open(path, "rb") as f:
        r = requests.post(url, data=data, files={"photo": f}, timeout=60)
    if not r.ok:
        print(f"Telegram error ({chat_id}):", r.text)
    return r.ok


def make_caption(a):
    tags = [tag for key, _, tag in ASSETS if a.get(key) in ("bullish", "bearish", "neutral")]
    tags.append("#بررسی_مارکت")
    return f"{a['headline_fa']}\n\n{' '.join(tags)}\n\n⚠️ این محتوا توصیه‌ی مالی نیست."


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


# ───────────────────────── کارت‌های صبح و شب ─────────────────────────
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
"""

_card_start = TEMPLATE.index('<div class="card">')
_foot_start = TEMPLATE.index('<div class="foot">')
TEMPLATE2 = (TEMPLATE[:_card_start] + '<div class="card">__CARDBODY__</div>\n' + TEMPLATE[_foot_start:]
             ).replace("</style>", EXTRA_CSS + "</style>")


def build_extra_html(sub, body, now):
    fa_date, time_str = persian_date(now)
    return fill(TEMPLATE2, {
        "SUB": sub, "ACCENT": "#e6c77a", "FA_DATE": fa_date, "TIME": time_str,
        "TICKER": ticker_html(fetch_prices()), "CARDBODY": body,
        "HANDLE": html.escape(CHANNEL_HANDLE),
    })


def is_manual():
    # فقط وقتی دستی با تیک force اجرا شود، محدودیت آخر هفته و ارسال تکراری نادیده گرفته می‌شود
    return os.environ.get("FORCE", "").strip().lower() == "true"


def market_closed_day(now):
    return now.weekday() in (5, 6)  # شنبه و یکشنبه


def fetch_calendar(today):
    r = requests.get(CALENDAR_URL, headers={"User-Agent": "Mozilla/5.0 (compatible; MarketBot/1.0)"},
                     timeout=20)
    r.raise_for_status()
    out = []
    for e in r.json():
        try:
            dt = datetime.fromisoformat(e["date"]).astimezone(TEHRAN)
        except Exception:
            continue
        if dt.date() != today.date():
            continue
        imp, cur = e.get("impact"), e.get("country", "")
        if imp not in IMPACT_DOT:
            continue
        if cur != "USD" and imp != "High":
            continue
        out.append({"dt": dt, "cur": cur, "title": e.get("title", ""), "impact": imp,
                    "forecast": e.get("forecast") or "", "previous": e.get("previous") or ""})
    out.sort(key=lambda x: (x["dt"], 0 if x["impact"] == "High" else 1))
    return out[:6]


def run_morning():
    now = datetime.now(TEHRAN)
    if market_closed_day(now) and not is_manual():
        print("Weekend, skipping morning card.")
        return
    state = load_state()
    today = now.strftime("%Y-%m-%d")
    if not is_manual() and state["daily"].get("morning") == today:
        print("Morning card already posted today.")
        return
    events = fetch_calendar(now)
    if not events:
        print("No important events today, skipping morning card.")
        return
    lines = "\n".join(f"{i}. [{e['cur']}] {e['title']} (impact {e['impact']}, forecast {e['forecast'] or '-'}, "
                      f"previous {e['previous'] or '-'})" for i, e in enumerate(events))
    prompt = ("You are a macro analyst for a Persian-language market channel covering gold, the US dollar "
              "and Bitcoin. These are today's scheduled economic events:\n" + lines +
              "\n\nReturn JSON: events = for every index a short natural Persian name (title_fa), e.g. "
              "'شاخص قیمت مصرف‌کننده (CPI)'; tip_fa = 1-2 Persian sentences (max 200 characters) on what "
              "to watch today and why it matters for gold, the dollar and Bitcoin. No financial advice, "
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
    page = build_extra_html("برنامه‌ی امروز بازار", body, now)
    path = screenshot(page, "morning.png", FIT_ZOOM_JS)
    caption = "برنامه‌ی امروز بازار\n\n#تقویم_اقتصادی #طلا #دلار #بیت_کوین #بررسی_مارکت\n\n⚠️ این محتوا توصیه‌ی مالی نیست."
    send_telegram(path, caption)
    state["daily"]["morning"] = today
    save_state(state)
    print("Posted morning card.")


def run_evening():
    now = datetime.now(TEHRAN)
    if market_closed_day(now) and not is_manual():
        print("Weekend, skipping evening card.")
        return
    state = load_state()
    today = now.strftime("%Y-%m-%d")
    if not is_manual() and state["daily"].get("evening") == today:
        print("Evening card already posted today.")
        return
    posted = [p for p in state["posted"] if p.get("d") == today]
    rank = {"high": 0, "medium": 1, "low": 2}
    posted.sort(key=lambda p: rank.get(p.get("i"), 1))
    prices = fetch_prices()
    if not posted and not prices:
        print("Nothing to summarize, skipping evening card.")
        return
    price_lines = ", ".join(f"{p['name']} {p['price']:,.{p['decimals']}f} "
                            f"({p['pct']:+.2f}%)" for p in prices if p["pct"] is not None) or "unavailable"
    news_lines = "\n".join(f"- {p['h']}" for p in posted[:6]) or "- (no major headlines were posted today)"
    prompt = ("You are a market analyst for a Persian-language channel covering gold, the US dollar and "
              "Bitcoin. Write today's wrap-up using ONLY the data below.\n"
              f"Daily price changes: {price_lines}\nHeadlines posted today:\n{news_lines}\n\n"
              "Return JSON: summary_fa = 2-3 Persian sentences (max 320 characters) summarizing the day; "
              "watch_fa = one Persian sentence (max 150 characters) on what to keep an eye on tomorrow, "
              "kept general (do not invent specific scheduled events or numbers). "
              "No financial advice, no invented facts.")
    schema = {"type": "OBJECT", "properties": {"summary_fa": {"type": "STRING"},
              "watch_fa": {"type": "STRING"}}, "required": ["summary_fa", "watch_fa"]}
    res = gemini_call(prompt, schema)
    dots = {"high": "#ff7a59", "medium": "#e6c77a", "low": "#8fa3c7"}
    bullets = "".join(f'<div class="bl"><i style="background:{dots.get(p.get("i"), "#e6c77a")}"></i>'
                      f'<span>{html.escape(p["h"])}</span></div>' for p in posted[:4])
    body = ('<div class="sect">خلاصه‌ی امروز</div>'
            f'<div class="sumtxt">{html.escape(res["summary_fa"])}</div>')
    if bullets:
        body += '<div class="gap"></div><div class="sect">مهم‌ترین خبرهای امروز</div>' + bullets
    body += ('<div class="why-box" style="margin-top:22px"><div class="q">نگاه فردا</div>'
             f'<div class="why" style="font-size:31px">{html.escape(res["watch_fa"])}</div></div>')
    page = build_extra_html("جمع‌بندی بازار امروز", body, now)
    path = screenshot(page, "evening.png", FIT_ZOOM_JS)
    caption = "جمع‌بندی بازار امروز\n\n#جمع_بندی #طلا #دلار #بیت_کوین #بررسی_مارکت\n\n⚠️ این محتوا توصیه‌ی مالی نیست."
    send_telegram(path, caption)
    state["daily"]["evening"] = today
    save_state(state)
    print("Posted evening card.")


# ───────────────────────── اجرای اصلی ─────────────────────────
def main():
    state = load_state()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    min_rank = IMPORTANCE_RANK[MIN_IMPORTANCE]
    posted = 0

    for item in fetch_news():
        if posted >= MAX_POSTS_PER_RUN:
            break
        if item["id"] in state["ids"] or item["time"] < cutoff:
            continue
        if is_duplicate(item["title"], state["titles"]):
            state["ids"].append(item["id"])
            print("Skipped (duplicate story):", item["title"])
            continue
        try:
            a = analyze(item)
        except ModelUnavailable as ex:
            print("No Gemini model worked, stopping this run:", ex)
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
            "d": datetime.now(TEHRAN).strftime("%Y-%m-%d"), "h": a["headline_fa"],
            "i": a.get("importance", "medium"),
            "gold": a.get("gold"), "usd": a.get("usd"), "btc": a.get("btc"),
        })
        print("Posted:", item["title"])
        posted += 1

    save_state(state)
    if posted == 0:
        print("No new relevant news this run.")


if __name__ == "__main__":
    mode = os.environ.get("MODE", "news").strip().lower()
    if mode == "morning":
        run_morning()
    elif mode == "evening":
        run_evening()
    else:
        sys.exit(main())
