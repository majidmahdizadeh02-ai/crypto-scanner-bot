"""
@MajidCryptoScannerBot v8 - signals only, no auto trading.

One run = one pass (made for a free cron, e.g. GitHub Actions every hour):
  1. answer /stats and /start sent to the bot since the last run (getUpdates)
  2. follow every open signal on closed 1h candles and reply to its message on:
     entry filled, TP1, TP2, stop, breakeven stop, expired, max hold reached
  3. if a new 4h candle has closed: scan, publish at most MAX_SIGNALS_PER_DAY (2)
     per Tehran day (highest scores first), one open signal per coin
  4. once a day (after 19:00 Tehran) a short market-status message if no signal went out
  5. every NEWS_EVERY_H (4) hours: important CoinDesk headlines (keyword filter)
Long signals also carry a spot (no leverage) block. Fed news: fed.py, its own 5-min workflow.
`python bot8.py --loop` runs the same pass every LOOP_MIN minutes (for Render).

Data: Binance public spot API; api.binance.com first, data-api.binance.vision if
blocked (api.binance.com returns 451 from US IPs such as GitHub runners and Render).
Closed candles only.

Environment (set as secrets, never in code):
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   required to send (otherwise dry run: printed)
  ACCOUNT_SIZE (USDT, default 1000), RISK_PCT (default 1), MAX_LEVERAGE (default 3, never above 3)
  MAX_MARGIN_PCT (default 25), MAX_SIGNALS_PER_DAY (default 2), MIN_VOLUME_USDT (default 10000000)
  TOP_N (default 30), STATE_FILE (default state/signals8.json), DRY_RUN=1 to never send
"""
import html, json, math, os, sys, time, bisect, logging
from datetime import datetime, timezone, timedelta
import requests
import strategy8 as S8
import news

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
DRY = os.getenv("DRY_RUN", "0") == "1" or not TOKEN or not CHAT_ID
ACCOUNT = float(os.getenv("ACCOUNT_SIZE", "1000"))
RISK_PCT = float(os.getenv("RISK_PCT", "1"))
MAX_LEV = min(3, int(os.getenv("MAX_LEVERAGE", "3")))
MAX_MARGIN_PCT = float(os.getenv("MAX_MARGIN_PCT", "25"))
MAX_PER_DAY = int(os.getenv("MAX_SIGNALS_PER_DAY", "2"))
MIN_VOL = float(os.getenv("MIN_VOLUME_USDT", "10000000"))
TOP_N = int(os.getenv("TOP_N", "30"))
STATE_FILE = os.getenv("STATE_FILE", "state/signals8.json")
SPOT_MAX_PCT = float(os.getenv("SPOT_MAX_PCT", "50"))
NEWS_EVERY_H = float(os.getenv("NEWS_EVERY_H", "4"))
STATUS_HOUR = 19                       # Tehran hour after which the no-signal status may go out
HOSTS = ["https://api.binance.com", "https://data-api.binance.vision"]
STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "EUR", "USD1", "RLUSD", "XUSD", "USDE", "PYUSD",
          "AEUR", "EURI", "BFUSD", "U", "USDS", "RWUSD", "USDG", "PAXG", "XAUT", "WBTC", "WBETH", "EURC"}
TEHRAN = timezone(timedelta(hours=3, minutes=30))
IV = {"1h": 3600, "4h": 14400, "1d": 86400}
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("v8")
http = requests.Session()
_host = [None]


# ---------------- data ----------------
def get(path, params=None):
    hosts = [_host[0]] if _host[0] else HOSTS
    for h in hosts + [x for x in HOSTS if x not in hosts]:
        for a in range(3):
            try:
                r = http.get(h + path, params=params, timeout=20)
                if r.status_code in (451, 403):
                    break                                  # region-blocked: next host
                r.raise_for_status()
                _host[0] = h
                return r.json()
            except Exception as e:
                log.warning("GET %s%s failed: %s", h, path, e)
                time.sleep(1 + a)
    raise RuntimeError("Binance unreachable: " + path)


def klines(sym, iv, limit=1000, start=None, now=None):
    p = {"symbol": sym, "interval": iv, "limit": limit}
    if start:
        p["startTime"] = int(start * 1000)
    d = get("/api/v3/klines", p)
    now = now or time.time()
    d = [x for x in d if x[0] // 1000 + IV[iv] <= now]           # closed candles only
    return {"time": [x[0] // 1000 for x in d], "open": [float(x[1]) for x in d], "high": [float(x[2]) for x in d],
            "low": [float(x[3]) for x in d], "close": [float(x[4]) for x in d], "vol": [float(x[7]) for x in d]}


def universe():
    rows = []
    for x in get("/api/v3/ticker/24hr"):
        s = x["symbol"]
        if s.endswith("USDT") and s[:-4] not in STABLE and float(x["quoteVolume"]) >= MIN_VOL:
            rows.append((float(x["quoteVolume"]), s))
    return [s for _, s in sorted(rows, reverse=True)[:TOP_N]]


def load(sym, now):
    D = {"1d": klines(sym, "1d", 400, now=now), "4h": klines(sym, "4h", 500, now=now), "1h": klines(sym, "1h", 300, now=now)}
    if len(D["1d"]["time"]) < 210 or len(D["4h"]["time"]) < 260:
        return None                     # too new (also drops freshly listed tokenized stocks)
    return D


# ---------------- formatting ----------------
FA = str.maketrans("0123456789.,-", "۰۱۲۳۴۵۶۷۸۹٫٬-")


def fa(x):
    return str(x).translate(FA)


def px(x):
    if x >= 1000: s = f"{x:,.1f}"
    elif x >= 1: s = f"{x:,.4f}".rstrip("0").rstrip(".")
    elif x > 0: s = f"{x:.{4 - math.floor(math.log10(x))}f}".rstrip("0").rstrip(".")
    else: s = "0"
    return fa(s)


def usd(x):
    return fa(f"{x:,.2f}")


def g2j(gy, gm, gd):
    gdm = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + gdm[gm - 1]
    jy = -1595 + 33 * (days // 12053); days %= 12053
    jy += 4 * (days // 1461); days %= 1461
    if days > 365:
        jy += (days - 1) // 365; days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


JM = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def tehran(ts, date=True):
    d = datetime.fromtimestamp(ts, TEHRAN)
    y, m, dd = g2j(d.year, d.month, d.day)
    s = fa(d.strftime("%H:%M"))
    return f"{s} {fa(dd)} {JM[m - 1]} {fa(y)}" if date else s


def spot_size(entry, sl):
    """Spot buy sized for RISK_PCT, never more than SPOT_MAX_PCT (50%) of the account."""
    risk_usd = ACCOUNT * RISK_PCT / 100
    stop = abs(entry - sl) / entry
    notional, cut = risk_usd / stop, False
    cap = ACCOUNT * SPOT_MAX_PCT / 100
    if notional > cap:
        notional, cut = cap, True
    return {"notional": notional, "qty": notional / entry, "risk_usd": notional * stop,
            "risk_pct": notional * stop / ACCOUNT * 100, "cut": cut}


def sizing(entry, sl):
    """Isolated position from ACCOUNT_SIZE and RISK_PCT: lowest leverage (<= 3x) that keeps
    margin <= MAX_MARGIN_PCT of the account; size is cut if even 3x cannot carry it."""
    risk_usd = ACCOUNT * RISK_PCT / 100
    stop = abs(entry - sl) / entry
    notional = risk_usd / stop
    cap = ACCOUNT * MAX_MARGIN_PCT / 100
    lev = max(1, min(MAX_LEV, math.ceil(notional / cap)))
    cut = False
    if notional / lev > cap:
        notional, cut = cap * lev, True
    return {"lev": lev, "notional": notional, "margin": notional / lev, "qty": notional / entry,
            "risk_usd": notional * stop, "risk_pct": notional * stop / ACCOUNT * 100, "cut": cut}


def reasons(s):
    g = s["g"]
    reg = ("بیت‌کوین روزانه بالای EMA50 و EMA200" if g == 1 else "بیت‌کوین روزانه زیر EMA50 و EMA200") \
        if s["regime_full"] else "بیت‌کوین بین EMA50 و EMA200 (فقط امتیاز خیلی بالا)"
    l1 = f"{S8.NAMES[s['setup']]} روی 4h + کندل تأیید 1h؛ {reg}، روند روزانهٔ ارز هم‌جهت."
    f, extra = s["f"], []
    if f["ichi"]: extra.append("بالای ابر ایچیموکو" if g == 1 else "زیر ابر ایچیموکو")
    if f["st"]: extra.append("سوپرترند هم‌جهت")
    if f["ema_stack"]: extra.append("EMA20/50/200 مرتب")
    if f["vol"]: extra.append(f"حجم {fa(round(s['vol_x'], 1))} برابر میانگین")
    l2 = f"ADX {fa(round(s['adx']))}، RSI(4h) {fa(round(s['rsi4']))}" + ("، " + "، ".join(extra[:3]) if extra else "") + "."
    return l1, l2


LAT = str.maketrans("۰۱۲۳۴۵۶۷۸۹٫٬", "0123456789.,")


def message(s, bt):
    g, e, sl, t1, t2 = s["g"], s["entry"], s["sl"], s["tp1"], s["tp2"]
    coin = s["sym"][:-4]
    side = "اسپات یا فیوچرز" if g == 1 else "فقط فیوچرز"
    pct = lambda x: fa(f"{abs(x - e) / e * 100:.2f}") + "٪"
    zlo, zhi = s["zone"]
    b = bt.get(s["setup"], {})
    r1, r2 = reasons(s)
    z = sizing(e, sl)
    rr1, rr2 = fa(f"{s['rr1']:.1f}"), fa(f"{s['rr2']:.1f}")
    pxl = lambda v: px(v).translate(LAT)
    E = lambda x: html.escape(str(x), quote=False)
    head = "🟢 <b>سیگنال خرید (LONG)</b>" if g == 1 else "🔴 <b>سیگنال فروش (SHORT)</b>"
    sep = "━━━━━━━━━━━━━━"
    lines = [
        f"{head}  |  <b>#{coin}/USDT</b>",
        f"⭐️ امتیاز: <b>{fa(s['score'])}/۱۰۰</b>   •   {E(side)}",
        sep,
        "📍 <b>ورود</b>",
        f"   ناحیه: <code>{pxl(zlo)}</code> تا <code>{pxl(zhi)}</code>",
        f"   قیمت لیمیت: <code>{pxl(e)}</code>",
        "",
        "🎯 <b>تارگت‌ها</b>",
        f"   تارگت ۱ (۵۰٪ حجم): <code>{pxl(t1)}</code>  ({pct(t1)})  —  R:R ۱:{rr1}",
        f"   تارگت ۲ (بقیه): <code>{pxl(t2)}</code>  ({pct(t2)})  —  R:R ۱:{rr2}",
        "",
        "🛑 <b>حد ضرر</b>",
        f"   <code>{pxl(sl)}</code>  ({pct(sl)})",
        f"   بعد از تارگت ۱، حد ضرر به نقطهٔ ورود (<code>{pxl(e)}</code>) منتقل شود.",
        sep,
        "📊 <b>تحلیل</b>",
        f"   • {E(r1)}",
    ] + ([f"   • {E(r2)}"] if r2 else []) + [
        f"   • وین‌ریت بک‌تست این ستاپ: {fa(b.get('win', 0))}٪ ({fa(b.get('n', 0))} معامله)",
        "",
        "⏳ <b>زمان</b>",
        f"   صدور: {tehran(s['t'])} (تهران)",
        f"   اعتبار ورود تا: {tehran(s['t'] + S8.EXPIRY_4H * 14400)}",
        "   حداکثر نگهداری: ۵ روز بعد از ورود",
        sep,
        "⚙️ <b>فیوچرز — همهٔ صرافی‌ها</b>",
        "   Binance • Bybit • OKX • MEXC • KCEX • Bitget",
        f"   جفت‌ارز: <code>{coin}USDT</code> (پرپچوال)",
        f"   مارجین: ایزوله (Isolated)  •  اهرم: {fa(z['lev'])}x",
        f"   سفارش: لیمیت — {'Open Long / خرید' if g == 1 else 'Open Short / فروش'} در <code>{pxl(e)}</code>",
        f"   مقدار: {usd(z['notional'])} USDT (≈ {px(z['qty'])} {coin})",
        f"   مارجین لازم: {usd(z['margin'])} USDT",
        f"   TP: <code>{pxl(t1)}</code>  •  SL: <code>{pxl(sl)}</code>",
        f"   ریسک: {usd(z['risk_usd'])} USDT = {fa(round(z['risk_pct'], 2))}٪ از {usd(ACCOUNT)} USDT"
        + (" (حجم به خاطر سقف مارجین کم شد)" if z["cut"] else ""),
        "   ℹ️ قیمت‌ها بر اساس بایننس است؛ در صرافی‌های دیگر ممکن است کمی فرق کند. اگر فاصلهٔ قیمت زیاد بود، وارد نشوید.",
    ]
    if g == 1:  # long setups are also published as a spot buy (no leverage)
        q = spot_size(e, sl)
        lines += ["",
                  "💰 <b>نسخهٔ اسپات (بدون اهرم)</b>",
                  f"   خرید لیمیت {coin} در <code>{pxl(e)}</code>",
                  f"   مقدار: {usd(q['notional'])} USDT (≈ {px(q['qty'])} {coin})",
                  f"   فروش ۵۰٪ در <code>{pxl(t1)}</code>  •  بقیه در <code>{pxl(t2)}</code>",
                  f"   حد ضرر: <code>{pxl(sl)}</code>  •  ریسک {usd(q['risk_usd'])} USDT"
                  + (" (حجم به خاطر سقف ۵۰٪ سرمایه کم شد)" if q["cut"] else "")]
    lines += [sep, "⚠️ <i>توصیهٔ مالی قطعی نیست؛ مدیریت ریسک با خودتان.</i>"]
    return "\n".join(lines)


EVENT_FA = {"FILLED": "ورود فعال شد", "TP1": "تارگت ۱ خورد — نصف سیو، حد ضرر به نقطهٔ ورود",
            "TP2": "تارگت ۲ خورد — معامله بسته شد", "SL": "حد ضرر خورد", "BE": "حد ضرر در نقطهٔ ورود خورد (سربه‌سر)",
            "EXPIRED": "منقضی شد — به ناحیهٔ ورود نرسید", "CANCELLED": "لغو شد — قیمت قبل از ورود به تارگت ۱ یا حد ضرر رسید",
            "TIME": "پایان حداکثر زمان نگهداری — بسته شد"}


# ---------------- telegram ----------------
def tg(method, **kw):
    if DRY:
        return None
    try:
        r = http.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=kw, timeout=20)
        return r.json() if r.ok else log.error("telegram %s: %s %s", method, r.status_code, r.text[:200])
    except Exception as e:
        log.error("telegram %s failed: %s", method, e)


TARGET = {}  # private channel id, set when the owner forwards a channel post to the bot


def send(text, reply_to=None, chat=None, html_mode=False):
    if DRY:
        print("----- DRY RUN (not sent) -----\n" + text + ("\n[reply to %s]" % reply_to if reply_to else ""))
        return None
    kw = {"chat_id": chat or TARGET.get("id") or CHAT_ID, "text": text, "disable_web_page_preview": True}
    if html_mode:
        kw["parse_mode"] = "HTML"
    if reply_to:
        kw.update(reply_to_message_id=reply_to, allow_sending_without_reply=True)
    r = tg("sendMessage", **kw)
    return r["result"]["message_id"] if r and r.get("ok") else None


# ---------------- state ----------------
def load_state():
    try:
        return json.load(open(STATE_FILE))
    except Exception:
        return {"signals": [], "last_4h": 0, "status_day": "", "update_offset": 0, "next_id": 1}


def save_state(st):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    json.dump(st, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def tday(ts):
    return datetime.fromtimestamp(ts, TEHRAN).strftime("%Y-%m-%d")


def stats_text(st, now):
    out = ["آمار سیگنال‌های واقعی v8"]
    for days in (7, 30):
        done = [s for s in st["signals"] if s.get("status") in ("SL", "BE", "TP2", "TIME") and s.get("closed_at", 0) >= now - days * 86400]
        if not done:
            out.append(f"{fa(days)} روز اخیر: هنوز معاملهٔ بسته‌شده‌ای نیست"); continue
        n, w, R = len(done), sum(s["R"] > 0 for s in done), sum(s["R"] for s in done)
        out.append(f"{fa(days)} روز اخیر: {fa(n)} معامله، وین‌ریت {fa(round(100 * w / n))}٪، "
                   f"مجموع {fa(f'{R:+.2f}')}R (≈ {fa(f'{R * RISK_PCT:+.1f}')}٪ سرمایه با ریسک {fa(f'{RISK_PCT:g}')}٪)")
    op = [s for s in st["signals"] if s.get("status") in ("PENDING", "OPEN")]
    out.append(f"سیگنال باز: {fa(len(op))}")
    return "\n".join(out)


def handle_commands(st, now):
    if DRY:
        return
    r = tg("getUpdates", offset=st.get("update_offset", 0), timeout=0, allowed_updates=["message", "channel_post"])
    for u in (r or {}).get("result", []):
        st["update_offset"] = u["update_id"] + 1
        m = u.get("message") or u.get("channel_post") or {}
        cid = str(m.get("chat", {}).get("id", ""))
        owner = cid == str(CHAT_ID)
        # owner forwards any post from his private channel -> signals go there
        fc = m.get("forward_from_chat") or (m.get("forward_origin") or {}).get("chat") or {}
        if owner and fc.get("type") == "channel":
            st["channel_id"] = fc["id"]
            TARGET["id"] = fc["id"]
            send("کانال ثبت شد ✅ از این به بعد سیگنال‌ها در کانال خصوصی ارسال می‌شود.", chat=CHAT_ID)
            send("ربات سیگنال v8 به این کانال وصل شد ✅", chat=fc["id"])
            continue
        if not (owner or (st.get("channel_id") and cid == str(st["channel_id"]))):
            continue  # private: ignore everyone else
        t = (m.get("text") or "").split("@")[0].strip()
        if t in ("/stats", "/start"):
            send(stats_text(st, now) if t == "/stats" else "ربات سیگنال v8 فعال است. /stats برای آمار.", chat=m["chat"]["id"])


# ---------------- follow-up ----------------
def follow(st, now):
    for s in st["signals"]:
        if s.get("status") not in ("PENDING", "OPEN"):
            continue
        h = klines(s["sym"], "1h", 1000, start=s["t"], now=now)
        if not h["time"] or h["time"][0] != s["t"]:
            continue
        sim = S8.simulate(s, h, 0)
        seen = s.setdefault("events_sent", [])
        for j, name, p in sim["events"]:
            key = f"{name}@{h['time'][j]}"
            if key in seen:
                continue
            seen.append(key)
            txt = f"🔔 <b>#{s['sym'][:-4]}</b> — {EVENT_FA.get(name, name)}\nقیمت: <code>{px(p).translate(LAT)}</code>\nشناسه: #{fa(s['id'])}  •  {tehran(h['time'][j] + 3600)}"
            if name in ("SL", "BE", "TP2", "TIME"):
                txt += "\nنتیجه: <b>" + fa(f"{sim['R']:+.2f}") + "R</b>"
            send(txt, reply_to=s.get("msg_id"), html_mode=True)
        s["status"] = sim["status"]
        if s["status"] not in ("PENDING", "OPEN"):
            s["R"] = sim["R"]; s["closed_at"] = h["time"][sim["events"][-1][0]] + 3600


# ---------------- scan ----------------
def scan(st, now):
    syms = universe()
    B = S8.prep(load("BTCUSDT", now))
    i4 = len(B["kt"]) - 1
    t4 = B["kt"][i4]
    if t4 <= st.get("last_4h", 0):
        return None
    reg, vals = S8.btc_regime(B, t4)
    busy = {s["sym"] for s in st["signals"] if s.get("status") in ("PENDING", "OPEN")}
    today = tday(t4)
    left = MAX_PER_DAY - sum(1 for s in st["signals"] if tday(s["t"]) == today)
    found = []
    for sym in syms:
        if sym in busy:
            continue
        try:
            D = load(sym, now) if sym != "BTCUSDT" else None
            R = B if sym == "BTCUSDT" else (S8.prep(D) if D else None)
            if not R or R["kt"][-1] != t4:
                continue
            best = None
            for c in S8.candidates(R, len(R["kt"]) - 1, reg):
                sc = S8.publishable(c)
                if sc is not None and (not best or sc > best["score"]):
                    best = dict(c, score=sc)
            if best:
                best["sym"] = sym; found.append(best)
        except Exception as e:
            log.warning("%s: %s", sym, e)
    found.sort(key=lambda c: -c["score"])
    bt = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "weights8.json"))).get("backtest_test", {})
    for c in found[:max(0, left)]:
        c["id"] = st.get("next_id", 1); st["next_id"] = c["id"] + 1
        keep = {k: c[k] for k in ("id", "sym", "side", "g", "setup", "t", "score", "entry", "zone", "sl", "tp1", "tp2",
                                  "risk", "rr1", "rr2", "regime_full", "f", "adx", "rsi4", "vol_x")}
        keep["zone"] = list(keep["zone"])
        txt = message(c, bt) + f"\n🆔 شناسه: #{fa(c['id'])}"
        keep["msg_id"] = send(txt, html_mode=True)
        keep["status"] = "PENDING"
        st["signals"].append(keep)
        log.info("SIGNAL_JSON %s", json.dumps(keep, ensure_ascii=False))
    st["last_4h"] = t4
    return {"t4": t4, "regime": reg, "btc": vals, "scanned": len(syms), "found": len(found)}


def status_message(st, now, info):
    today = tday(now)
    if datetime.fromtimestamp(now, TEHRAN).hour < STATUS_HOUR or st.get("status_day") == today:
        return
    if any(tday(s["t"]) == today for s in st["signals"]):
        return
    B = S8.prep(load("BTCUSDT", now))
    reg, (c, e50, e200) = S8.btc_regime(B, B["kt"][-1])
    mode = {1: "فقط خرید", -1: "فقط فروش (فیوچرز)", 0: "بی‌جهت — فقط سیگنال با امتیاز خیلی بالا"}[reg]
    op = sum(1 for s in st["signals"] if s.get("status") in ("PENDING", "OPEN"))
    send("\n".join([f"وضعیت بازار — {tehran(now)}",
                    "امروز هیچ سیگنالی از فیلترها رد نشد.",
                    f"بیت‌کوین روزانه: {px(c)} | EMA50: {px(e50)} | EMA200: {px(e200)} → {mode}",
                    f"سیگنال باز: {fa(op)}",
                    "«توصیهٔ مالی قطعی نیست»"]))
    st["status_day"] = today


def news_step(st, now):
    """Every NEWS_EVERY_H hours: important CoinDesk headlines not sent before."""
    if now - st.get("last_news", 0) < NEWS_EVERY_H * 3600 - 600:
        return
    sent = st.setdefault("news_sent", [])
    since = max(st.get("last_news", 0), now - 24 * 3600) if st.get("last_news") else now - NEWS_EVERY_H * 3600
    items = [x for x in news.important(since) if x[2] not in sent]
    st["last_news"] = now
    if not items:
        return
    txt = news.important_text(items)
    if DRY:
        print("----- DRY RUN news -----\n" + txt)
    else:
        tg("sendMessage", chat_id=TARGET.get("id") or CHAT_ID, text=txt, parse_mode="HTML",
           disable_web_page_preview=True)
    sent.extend(x[2] for x in items)
    del sent[:-300]


def run_once(now=None):
    now = now or time.time()
    st = load_state()
    if st.get("channel_id"):
        TARGET["id"] = st["channel_id"]
    handle_commands(st, now)
    follow(st, now)
    info = scan(st, now)
    status_message(st, now, info)
    try:
        news_step(st, now)
    except Exception as e:
        log.error("news failed: %s", e)
    save_state(st)
    return info


if __name__ == "__main__":
    if "--loop" in sys.argv:
        while True:
            try:
                run_once()
            except Exception as e:
                log.error("run failed: %s", e)
            time.sleep(int(os.getenv("LOOP_MIN", "5")) * 60)
    else:
        print(run_once())
