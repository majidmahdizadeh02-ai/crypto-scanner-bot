"""Federal Reserve monetary-policy press releases -> Telegram, checked every 5 minutes
by .github/workflows/fed.yml (free on a public repo). Sends each new item once to the
private channel (channel_id from the v8 state) and the owner's chat. First run only
records what already exists. State: state/fed.json on the bot-state branch."""
import html, json, os, re, sys
import xml.etree.ElementTree as ET
from datetime import timezone, timedelta
from email.utils import parsedate_to_datetime
import requests

FEEDS = ["https://www.federalreserve.gov/feeds/press_monetary.xml"]
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
STATE = os.getenv("FED_STATE", "state-wt/state/fed.json")
SIG = os.getenv("STATE_FILE", "state-wt/state/signals8.json")
TEHRAN = timezone(timedelta(hours=3, minutes=30))
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def items():
    out = []
    for f in FEEDS:
        r = requests.get(f, timeout=20, headers={"User-Agent": "Mozilla/5.0 crypto-scanner-bot"})
        r.raise_for_status()
        for it in ET.fromstring(r.content.lstrip(b"\xef\xbb\xbf")).iter("item"):
            link = (it.findtext("link") or "").strip()
            title = re.sub(r"\s+", " ", html.unescape(it.findtext("title") or "")).strip()
            try:
                when = parsedate_to_datetime((it.findtext("pubDate") or "").strip())
            except Exception:
                when = None
            if link and title:
                out.append((link, title, when))
    return out


from fa_tr import to_fa


def main():
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {"seen": []}
    first = not st["seen"]
    new = [x for x in items() if x[0] not in st["seen"]]
    try:
        chan = json.load(open(SIG)).get("channel_id")
    except Exception:
        chan = None
    for link, title, when in reversed(new):
        st["seen"].append(link)
        if first or not TOKEN:
            continue
        t = when.astimezone(TEHRAN).strftime("%Y-%m-%d %H:%M").translate(FA) if when else ""
        txt = (f"🏛 <b>فوری — فدرال رزرو آمریکا</b>\n\n<a href=\"{html.escape(link)}\">{html.escape(to_fa(title), quote=False)}</a>"
               + (f"\n🕒 {t} تهران" if t else "") + "\n\nخبرهای فدرال رزرو می‌تونه بازار کریپتو رو سریع جابه‌جا کنه؛ مراقب ریسک باشید.")
        for c in {str(x) for x in (chan, CHAT_ID) if x}:
            requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", timeout=20,
                          json={"chat_id": c, "text": txt, "parse_mode": "HTML", "disable_web_page_preview": True})
    st["seen"] = st["seen"][-300:]
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(st, open(STATE, "w"), indent=1)
    print(f"fed: {len(new)} new{' (seeded)' if first else ''}")


if __name__ == "__main__":
    main()
