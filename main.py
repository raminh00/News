import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import feedparser
import jdatetime
import requests
from playwright.sync_api import sync_playwright

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
CHANNEL_HANDLE = os.environ.get("CHANNEL_HANDLE", "@mathvortex369")
_env_model = os.environ.get("GEMINI_MODEL", "").strip()
MODEL_CANDIDATES = ([_env_model] if _env_model else []) + [
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
_working_model = None


class ModelUnavailable(Exception):
    pass

# لینک یک پیام داخل بخش «اخبار» گروه خصوصی را بین دو گیومه بگذارید.
# مثال: GROUP_LINK = "https://t.me/c/1234567890/5/12"
# اگر خالی بماند، فقط به کانال ارسال می‌شود.
GROUP_LINK = "https://t.me/c/4322922702/1397/1398"

# ارسال به کانال: فقط اگر ربات در کانال ادمین است True کنید.
SEND_TO_CHANNEL = False

MAX_AGE_HOURS = 4      # only news published in the last N hours
MAX_POSTS_PER_RUN = 1  # posts per run
SEEN_FILE = "seen.json"

QUERIES = [
    "gold price when:1d",
    "bitcoin price when:1d",
    "US dollar index Fed when:1d",
]

TEHRAN = ZoneInfo("Asia/Tehran")
WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
          "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(n):
    return str(n).translate(FA_DIGITS)


def load_seen():
    try:
        with open(SEEN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("v") == 2:
            return list(data.get("ids", []))
    except Exception:
        pass
    return []


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"v": 2, "ids": seen[-500:]}, f)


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
                "time": t,
            })
    items.sort(key=lambda x: x["time"], reverse=True)
    return items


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
- headline_fa: natural, concise Persian headline, max 70 characters.
- detail_fa: one short Persian line with the key fact from the headline.
- why_fa: Persian, 1-2 sentences, max 170 characters, answering "why does this matter for the market?".
  Cautious analytical tone, no financial advice, no certainty.
- gold, usd, btc: the likely short-term effect on gold, the US dollar and Bitcoin:
  "bullish", "bearish", "neutral", or "none" if the news is not relevant to that asset.
  At least one of them must not be "none" when relevant is true.
"""


def analyze(item):
    global _working_model
    body = {
        "contents": [{"parts": [{"text": PROMPT.format(title=item["title"], source=item["source"])}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "relevant": {"type": "BOOLEAN"},
                    "headline_fa": {"type": "STRING"},
                    "detail_fa": {"type": "STRING"},
                    "why_fa": {"type": "STRING"},
                    "gold": {"type": "STRING", "enum": ["bullish", "bearish", "neutral", "none"]},
                    "usd": {"type": "STRING", "enum": ["bullish", "bearish", "neutral", "none"]},
                    "btc": {"type": "STRING", "enum": ["bullish", "bearish", "neutral", "none"]},
                },
                "required": ["relevant", "headline_fa", "detail_fa", "why_fa", "gold", "usd", "btc"],
            },
        },
    }
    models = [_working_model] if _working_model else MODEL_CANDIDATES
    last = ""
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        r = requests.post(url, json=body, headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=60)
        if r.status_code in (400, 403, 404):
            last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
            print("Model not usable:", last)
            continue
        r.raise_for_status()
        _working_model = model
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    raise ModelUnavailable(last)


def persian_date(dt_utc):
    d = dt_utc.astimezone(TEHRAN)
    j = jdatetime.datetime.fromgregorian(datetime=d)
    fa_line = f"{WEEKDAYS[d.weekday()]} {fa(j.day)} {MONTHS[j.month - 1]} {fa(j.year)}"
    en_line = d.strftime("%d %B %Y")
    return fa_line, en_line


STATES = {
    "bullish": ("صعودی", "▲", "#7be0a4", "rgba(123,224,164,.14)", "rgba(123,224,164,.55)"),
    "bearish": ("نزولی", "▼", "#ff8f8f", "rgba(255,143,143,.14)", "rgba(255,143,143,.55)"),
    "neutral": ("نامشخص", "●", "#e6c77a", "rgba(230,199,122,.14)", "rgba(230,199,122,.55)"),
}
ASSETS = [("gold", "طلا"), ("usd", "دلار"), ("btc", "بیت‌کوین")]


def badges_html(a):
    out = []
    for key, name in ASSETS:
        st = STATES.get(a.get(key))
        if not st:
            continue
        label, icon, color, bg, border = st
        out.append(f'<span class="badge" style="color:{color};background:{bg};border-color:{border}">'
                   f'{name} · {label} {icon}</span>')
    return "".join(out)


TEMPLATE = """<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;700;800&family=Roboto:wght@400;500&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
html{width:1080px;height:1920px;overflow:hidden}
.bg{position:absolute;top:0;left:0;width:1080px;height:1920px;overflow:hidden}
body{width:1080px;height:1920px;position:relative;overflow:hidden;color:#f4f6fb;
  font-family:'Vazirmatn','Roboto',sans-serif;
  background:linear-gradient(170deg,#06112a 0%,#0a1d45 52%,#071531 100%)}
.glow1{position:absolute;top:-260px;left:-200px;width:900px;height:900px;border-radius:50%;
  background:radial-gradient(circle,rgba(46,103,214,.40),rgba(46,103,214,0) 65%)}
.glow2{position:absolute;bottom:-300px;right:-250px;width:950px;height:950px;border-radius:50%;
  background:radial-gradient(circle,rgba(212,175,85,.22),rgba(212,175,85,0) 65%)}
.head{position:absolute;top:96px;left:0;right:0;text-align:center}
.pill{display:inline-block;padding:13px 30px;border-radius:40px;font-size:26px;font-weight:700;
  color:#e6c77a;border:1.5px solid rgba(230,199,122,.5);background:rgba(230,199,122,.08)}
h1{margin-top:38px;font-size:120px;font-weight:800;line-height:1.2;
  background:linear-gradient(180deg,#f6e3a6,#c99b3c);-webkit-background-clip:text;background-clip:text;
  color:transparent}
.meta{margin-top:18px;font-size:30px;color:#b4c0dc;font-weight:400}
.div{position:absolute;top:470px;left:80px;right:80px;height:2px;
  background:linear-gradient(90deg,rgba(230,199,122,0),rgba(230,199,122,.85),rgba(230,199,122,0))}
.div b{position:absolute;left:50%;top:-9px;width:18px;height:18px;margin-left:-9px;background:#e6c77a;
  transform:rotate(45deg)}
.card{position:absolute;top:560px;left:70px;right:70px;border-radius:48px;padding:54px 50px 48px;
  background:linear-gradient(165deg,rgba(255,255,255,.10),rgba(255,255,255,.03));
  border:1.5px solid rgba(230,199,122,.35);box-shadow:0 40px 100px rgba(0,0,0,.45)}
.card:before{content:"";position:absolute;top:0;left:60px;right:60px;height:4px;border-radius:0 0 6px 6px;
  background:linear-gradient(90deg,#8a6a22,#f0d58a,#8a6a22)}
.row{display:flex;justify-content:space-between;align-items:center}
.kicker{color:#e6c77a;font-size:26px;font-weight:700}
.badges{margin-top:34px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.badges .lbl{font-size:24px;color:#aebbd8;margin-left:2px}
.badge{padding:11px 17px;border-radius:16px;font-size:24px;font-weight:700;border:1.5px solid}
.title{margin-top:40px;font-size:62px;font-weight:800;line-height:1.55;color:#ffffff}
.date{margin-top:34px;font-size:27px;color:#aebbd8}
.detail{margin-top:10px;font-size:27px;color:#aebbd8;line-height:1.7}
.why-box{margin-top:44px;padding:34px 38px;border-radius:30px;
  background:rgba(8,20,50,.55);border-right:7px solid #e6c77a}
.q{color:#e6c77a;font-size:26px;font-weight:700}
.why{margin-top:18px;font-size:40px;font-weight:700;line-height:1.85;color:#eef2fb}
.src{margin-top:34px;font-size:23px;color:#8e9bbb}
.foot{position:absolute;bottom:90px;left:0;right:0;text-align:center}
.foot span{display:inline-block;padding:16px 44px;border-radius:50px;direction:ltr;
  font-family:'Roboto',sans-serif;font-size:32px;font-weight:500;color:#e6c77a;
  border:1.5px solid rgba(230,199,122,.45);background:rgba(230,199,122,.07)}
</style></head><body>
<div class="bg"><div class="glow1"></div><div class="glow2"></div></div>
<div class="head">
  <span class="pill">تحلیل لحظه‌ای بازار</span>
  <h1>بررسی مارکت</h1>
  <div class="meta">__FA_DATE__ · <span dir="ltr">__EN_DATE__</span> · به وقت تهران</div>
</div>
<div class="div"><b></b></div>
<div class="card">
  <div class="row"><div class="kicker">__SOURCE__</div></div>
  <div class="title">__HEADLINE__</div>
  <div class="date">__FA_DATE__</div>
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


def render_card(item, a, path="card.png"):
    fa_date, en_date = persian_date(item["time"])
    page_html = fill(TEMPLATE, {
        "FA_DATE": fa_date, "EN_DATE": en_date,
        "BADGES": badges_html(a),
        "SOURCE": html.escape(item["source"] or "خبرگزاری"),
        "HEADLINE": html.escape(a["headline_fa"]),
        "DETAIL": html.escape(a["detail_fa"]),
        "WHY": html.escape(a["why_fa"]),
        "HANDLE": html.escape(CHANNEL_HANDLE),
    })
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=path)
        browser.close()
    return path


def group_target():
    link = os.environ.get("GROUP_LINK", "").strip() or GROUP_LINK.strip()
    if not link:
        return None
    m = re.search(r"t\.me/c/(\d+)/(\d+)(?:/(\d+))?", link)
    if not m:
        print("GROUP_LINK format not recognized:", link)
        return None
    chat_id = "-100" + m.group(1)
    thread_id = m.group(2) if m.group(3) else None  # two numbers = General topic
    return chat_id, thread_id


def send_one(path, caption, chat_id, thread_id=None):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    data = {"chat_id": chat_id, "caption": caption}
    if thread_id:
        data["message_thread_id"] = thread_id
    with open(path, "rb") as f:
        r = requests.post(url, data=data, files={"photo": f}, timeout=60)
    if not r.ok:
        print(f"Telegram error ({chat_id}):", r.text)
    return r.ok


def send_telegram(path, caption):
    results = []
    if SEND_TO_CHANNEL and TELEGRAM_CHAT_ID:
        results.append(send_one(path, caption, TELEGRAM_CHAT_ID))
    g = group_target()
    if g:
        results.append(send_one(path, caption, g[0], g[1]))
    if not results:
        raise RuntimeError("No Telegram target: set GROUP_LINK in main.py (or SEND_TO_CHANNEL = True)")
    if not any(results):
        raise RuntimeError("Telegram send failed for all targets")


def main():
    seen = load_seen()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    posted = 0

    for item in fetch_news():
        if posted >= MAX_POSTS_PER_RUN:
            break
        if item["id"] in seen or item["time"] < cutoff:
            continue
        try:
            a = analyze(item)
        except ModelUnavailable as ex:
            print("No Gemini model worked, stopping this run:", ex)
            break
        except Exception as ex:
            print("Gemini error:", ex)
            continue
        seen.append(item["id"])
        if not a.get("relevant"):
            print("Skipped (not relevant):", item["title"])
            continue
        path = render_card(item, a)
        send_telegram(path, f"{a['headline_fa']}\n\n{CHANNEL_HANDLE}")
        print("Posted:", item["title"])
        posted += 1

    save_seen(seen)
    if posted == 0:
        print("No new relevant news this run.")


if __name__ == "__main__":
    sys.exit(main())
