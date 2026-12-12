"""Free English->Persian headline translation (Google Translate public endpoint, no key).
Falls back to the original text on any error."""
import requests


def to_fa(text):
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single", timeout=10,
                         params={"client": "gtx", "sl": "en", "tl": "fa", "dt": "t", "q": text})
        r.raise_for_status()
        out = "".join(p[0] for p in r.json()[0] if p and p[0]).strip()
        return out or text
    except Exception:
        return text
