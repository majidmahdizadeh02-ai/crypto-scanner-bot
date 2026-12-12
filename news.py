"""Daily CoinDesk news digest (v7): top headlines of the last 24h from CoinDesk's
public RSS, sent once a day (09:00 Tehran, its own message after the market
brief). The bot has no translation path, so titles stay in English under a
Persian header. Duplicates (same link or same title) are dropped; if the feed
is down nothing is sent and nothing breaks."""
import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

FEEDS = ["https://feeds.feedburner.com/CoinDesk",          # CoinDesk's own feed, mirrored (direct URL rate-limits bots)
         "https://www.coindesk.com/arc/outboundfeeds/rss/"]
MAX_ITEMS = 7
log = logging.getLogger("news")
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
TEHRAN = timezone(timedelta(hours=3, minutes=30))
SECTION_FA = {"markets": "بازار", "policy": "قانون‌گذاری", "tech": "فناوری", "business": "کسب‌وکار",
              "finance": "مالی", "web3": "وب۳", "daybook-us": "بازار", "opinion": "دیدگاه"}


def fetch(hours=24, now=None):
    """[(when, title, link, section)] newest first, last `hours`, deduped. [] on any error."""
    root = None
    for feed in FEEDS:
        try:
            r = requests.get(feed, timeout=20, headers={"User-Agent": "Mozilla/5.0 crypto-scanner-bot"})
            r.raise_for_status()
            root = ET.fromstring(r.content)
            break
        except Exception as e:
            log.warning("coindesk feed %s failed: %s", feed, e)
    if root is None:
        return []
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    seen, out = set(), []
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip().split("?")[0]
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "")
        except Exception:
            continue
        if not title or not link or when < cutoff:
            continue
        key = re.sub(r"\W+", " ", title.lower()).strip()
        if link in seen or key in seen:
            continue
        seen.update((link, key))
        m = re.search(r"coindesk\.com/([a-z0-9-]+)/", link)
        out.append((when, title, link, m.group(1) if m else ""))
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def digest(now=None):
    """Telegram HTML text, or None when there is nothing to send."""
    items = fetch(now=now)[:MAX_ITEMS]
    if not items:
        return None
    day = (now or datetime.now(timezone.utc)).astimezone(TEHRAN).strftime("%Y-%m-%d")
    L = [f"📰 <b>خلاصه اخبار کوین‌دسک (۲۴ ساعت گذشته)</b> | {day.translate(FA)}", ""]
    for n, (when, title, link, sec) in enumerate(items, 1):
        t = when.astimezone(TEHRAN).strftime("%H:%M").translate(FA)
        tag = SECTION_FA.get(sec, "")
        L.append(f"{str(n).translate(FA)}. <a href=\"{html.escape(link)}\">{html.escape(title, quote=False)}</a>"
                 f"\n    🕒 {t} تهران" + (f" · {tag}" if tag else ""))
    L += ["", "منبع: CoinDesk (عنوان‌ها به زبان اصلی). این توصیه مالی نیست."]
    return "\n".join(L)


KEYS = re.compile(r"\b(fed|fomc|powell|rate (cut|hike)|interest rate|cpi|inflation|jobs report|payrolls|"
                  r"sec|etf|blackrock|regulat\w*|ban|lawsuit|court|trump|congress|senate|stablecoin|"
                  r"hack\w*|exploit\w*|stolen|bankrupt\w*|liquidat\w*|crash\w*|plunge\w*|soar\w*|surge\w*|"
                  r"record|all-time high|ath|halving|treasury|reserve|tariff\w*|binance|coinbase|tether|"
                  r"microstrategy|strategy|saylor)\b", re.I)


def important(since_ts, now=None):
    """[(when, title, link, section)] published after since_ts whose title hits KEYS, max 6."""
    hours = max(1, (datetime.now(timezone.utc).timestamp() - since_ts) / 3600 + 0.1)
    return [x for x in fetch(hours=hours, now=now)
            if x[0].timestamp() > since_ts and x[3] != "opinion" and KEYS.search(x[1])][:6]


def important_text(items):
    from fa_tr import to_fa
    L = ["🚨 <b>اخبار مهم بازار کریپتو</b> (CoinDesk)", ""]
    for when, title, link, sec in items:
        t = when.astimezone(TEHRAN).strftime("%H:%M").translate(FA)
        fa = to_fa(title)
        L.append(f"• <a href=\"{html.escape(link)}\">{html.escape(fa, quote=False)}</a>  🕒 {t}")
    L += ["", "ترجمهٔ خودکار؛ برای متن کامل روی هر خبر بزنید. این توصیه مالی نیست."]
    return "\n".join(L)
