import hashlib
import html
import json
import os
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
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
CHANNEL_HANDLE = os.environ.get("CHANNEL_HANDLE", "@hermesforex369")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

MAX_AGE_HOURS = 4      # only news published in the last N hours
MAX_POSTS_PER_RUN = 1  # posts per run
SEEN_FILE = "seen.json"

QUERIES = [
    "gold price when:1d",
    "XAUUSD gold Fed dollar when:1d",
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
            return json.load(f)
    except Exception:
        return []


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(seen[-500:], f)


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


PROMPT = """You are a gold-market news analyst writing for a Persian-language Telegram channel.
Below is a news headline (with its source). Use ONLY the information in the headline.
Never invent numbers, prices, quotes or facts that are not in the headline.

Headline: {title}
Source: {source}

Return JSON with these keys:
- relevant: true only if the news can plausibly move the gold price (gold, dollar, Fed, rates,
  inflation, jobs data, geopolitics, central banks, ETF flows). false for ads, opinion fluff,
  jewelry shopping, or unrelated news.
- headline_fa: natural, concise Persian headline, max 70 characters.
- detail_fa: one short Persian line with the key fact from the headline.
- why_fa: Persian, 1-2 sentences, max 160 characters, answering "why does this matter for gold?".
  Cautious analytical tone, no financial advice, no certainty.
- impact: "bullish", "bearish" or "neutral" (for gold).
"""


def analyze(item):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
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
                    "impact": {"type": "STRING", "enum": ["bullish", "bearish", "neutral"]},
                },
                "required": ["relevant", "headline_fa", "detail_fa", "why_fa", "impact"],
            },
        },
    }
    r = requests.post(url, json=body, headers={"x-goog-api-key": GEMINI_API_KEY}, timeout=60)
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text)


def persian_date(dt_utc):
    d = dt_utc.astimezone(TEHRAN)
    j = jdatetime.datetime.fromgregorian(datetime=d)
    fa_line = f"{WEEKDAYS[d.weekday()]} {fa(j.day)} {MONTHS[j.month - 1]} {fa(j.year)}"
    en_line = d.strftime("%d %B %Y")
    return fa_line, en_line


IMPACT = {
    "bullish": ("اثر صعودی", "#6fcf97", "rgba(111,207,151,.12)", "rgba(111,207,151,.45)"),
    "bearish": ("اثر نزولی", "#eb7b7b", "rgba(235,123,123,.12)", "rgba(235,123,123,.45)"),
    "neutral": ("اثر نامشخص", "#c9a96a", "rgba(201,169,106,.10)", "rgba(201,169,106,.40)"),
}

TEMPLATE = """<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;500;700;800&family=Roboto:wght@400;500&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{width:1080px;height:1920px;background:#131416;color:#f4f1ea;
  font-family:'Vazirmatn','Roboto',sans-serif;position:relative;overflow:hidden}
.glow{position:absolute;top:-120px;right:-120px;width:760px;height:760px;border-radius:50%;
  background:radial-gradient(circle,rgba(201,169,106,.28),rgba(201,169,106,0) 65%)}
.ring{position:absolute;top:10px;right:5px;width:420px;height:420px;border-radius:50%;
  border:1.5px solid rgba(201,169,106,.28)}
.ring2{position:absolute;top:60px;right:55px;width:320px;height:320px;border-radius:50%;
  border:1px solid rgba(201,169,106,.15)}
.head{position:absolute;top:78px;right:80px;left:80px;text-align:right}
.pill{display:inline-block;padding:14px 26px;border-radius:40px;border:1.5px solid rgba(201,169,106,.45);
  background:rgba(201,169,106,.08);color:#d8bb7e;font-size:27px;font-weight:700}
h1{margin-top:44px;font-size:104px;font-weight:800;color:#c9a96a;line-height:1.15}
.meta{margin-top:30px;font-size:31px;color:#cfcac0;line-height:1.75;font-weight:400}
.line{position:absolute;top:543px;right:80px;left:80px;height:1.5px;
  background:linear-gradient(90deg,rgba(201,169,106,0),rgba(201,169,106,.7),rgba(201,169,106,0))}
.card{position:absolute;top:618px;right:80px;left:80px;border-radius:44px;padding:52px 46px 44px;
  background:linear-gradient(160deg,#252729,#1c1d1f);border:1.5px solid rgba(201,169,106,.25);
  box-shadow:0 40px 90px rgba(0,0,0,.55)}
.kicker{color:#d2b476;font-size:25px;font-weight:700}
.title{margin-top:34px;font-size:60px;font-weight:800;line-height:1.55;color:#f7f4ec}
.date{margin-top:36px;font-size:26px;color:#b9b5ad}
.detail{margin-top:12px;font-size:26px;color:#b9b5ad;line-height:1.7}
.hr{margin:34px 0 30px;height:1.5px;background:rgba(255,255,255,.1)}
.q{color:#d2b476;font-size:25px;font-weight:700}
.why{margin-top:22px;font-size:40px;font-weight:700;line-height:1.85;color:#f1eee6}
.badge{display:inline-block;margin-top:34px;padding:16px 28px;border-radius:20px;font-size:27px;font-weight:700;
  color:%(bc)s;background:%(bb)s;border:1.5px solid %(bd)s}
.src{margin-top:30px;font-size:23px;color:#8f8b84}
.foot{position:absolute;bottom:80px;left:0;right:0;text-align:center;color:#d2b476;
  font-family:'Roboto',sans-serif;font-size:32px;font-weight:500;direction:ltr}
.foot i{display:block;margin:34px auto 0;width:160px;height:1.5px;background:rgba(201,169,106,.5)}
</style></head><body>
<div class="glow"></div><div class="ring"></div><div class="ring2"></div>
<div class="head">
  <span class="pill">نمونه آزمایشی</span>
  <h1>نبض طلا</h1>
  <div class="meta">خبر: %(fa_date)s<br>تاریخ انتشار به وقت تهران · <span dir="ltr">%(en_date)s</span></div>
</div>
<div class="line"></div>
<div class="card">
  <div class="kicker">%(source)s · گزارش بازار طلا</div>
  <div class="title">%(headline)s</div>
  <div class="date">%(fa_date)s</div>
  <div class="detail">%(detail)s</div>
  <div class="hr"></div>
  <div class="q">چرا برای طلا مهم است؟</div>
  <div class="why">%(why)s</div>
  <span class="badge">%(impact)s</span>
  <div class="src">منبع: %(source)s</div>
</div>
<div class="foot">%(handle)s<i></i></div>
</body></html>"""


def render_card(item, a, path="card.png"):
    fa_date, en_date = persian_date(item["time"])
    label, color, bg, border = IMPACT[a["impact"]]
    page_html = TEMPLATE % {
        "bc": color, "bb": bg, "bd": border,
        "fa_date": fa_date, "en_date": en_date,
        "source": html.escape(item["source"] or "خبرگزاری"),
        "headline": html.escape(a["headline_fa"]),
        "detail": html.escape(a["detail_fa"]),
        "why": html.escape(a["why_fa"]),
        "impact": label,
        "handle": html.escape(CHANNEL_HANDLE),
    }
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=path)
        browser.close()
    return path


def send_telegram(path, caption):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    with open(path, "rb") as f:
        r = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption},
                          files={"photo": f}, timeout=60)
    if not r.ok:
        print("Telegram error:", r.text)
    r.raise_for_status()


def main():
    seen = load_seen()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    posted = 0

    for item in fetch_news():
        if posted >= MAX_POSTS_PER_RUN:
            break
        if item["id"] in seen or item["time"] < cutoff:
            continue
        seen.append(item["id"])
        try:
            a = analyze(item)
        except Exception as ex:
            print("Gemini error:", ex)
            continue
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
