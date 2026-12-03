"""
Crypto Scanner Bot for KCEX futures traders (signals only, no auto-trading).

v6: v5 plus popular public TradingView scripts that passed the same walk-forward
test (strategy6.py, tvind.py). Crypto v5 setups are only sent when the UT Bot
Alerts (QuantNomad) ATR trailing stop agrees with the trade; the chart draws that
line. Optional extra setup: Hull Suite (HMA 55) 1h trend flip, off unless
HULL_1H=1 (weaker on unseen data); its chart is 1h with the Hull line.

v5: same two v4 setups, but only when the 1h trend is strong (ADX >= 25), BTC's
1h/4h trend is not against the trade and 15m ATR >= 0.5% (strategy5.py). Exit:
2xATR stop, TP1 1R (half off, stop to entry), runner trails 2xATR with TP2 at 4R.
Every signal is sent as a chart image (chart.py) with a Persian TA caption.

v4: entries come from strategy4.py (price action: liquidity sweep + reclaim with
15m/1h market structure, and Bollinger squeeze breakouts), exits 2xATR stop,
TP1 1R, TP2 2R. Every signal is also taken on a paper-trading account
(paper.py) whose state lives in a pinned Telegram message.

v3: a macro/fundamental filter (macro.py) scores the market every 30 min from
TOTAL/TOTAL2, BTC and USDT dominance, S&P 500, Nasdaq, gold, oil, Whale Alert
flows, CoinDesk / CoinMarketCap / Cointelegraph headlines, Iran-US news and the
US economic calendar. It blocks counter-regime signals, pauses all signals 30
min around high-impact US data, always scans gold (XAU) and silver, and sends a
market brief at 09:00 and 18:00 Tehran.

KCEX has no public API, so market data comes from MEXC's public futures API
(same USDT-perpetual pairs, very close prices). The bot scans liquid pairs with
the v2 strategy in strategy.py (EMA + MACD + RSI + volume on 15m, 1h/4h trend
filter, ATR stop and targets), sends signals to Telegram, records every signal,
follows it until stop or target, and reports each result plus a daily scorecard.

Environment variables (set them in Render, never in code):
  TELEGRAM_BOT_TOKEN   token from @BotFather            (required)
  TELEGRAM_CHAT_ID     your chat / channel id           (required)
  MIN_VOLUME_USDT      min 24h turnover, default 5000000
  SCAN_INTERVAL_MIN    minutes between scans, default 5
  COOLDOWN_MIN         minutes before repeating a symbol, default 120
  MAX_LEVERAGE         leverage cap shown in signals, default 5
  RISK_PERCENT         account risk per trade shown, default 1
  SIGNAL_LOG           file for the signal journal, default signals.jsonl
  HULL_1H              1 = also send Hull Suite 1h setups, default 0 (off)

Every signal and result is also printed as one "SIGNAL_JSON"/"RESULT_JSON" log
line, so the record survives in Render's logs even if the free instance's disk
is wiped on restart.
"""

import json
import os
import time
import threading
import logging
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

import strategy as S
import strategy4 as V
import strategy5 as V5
import strategy6 as V6
import tvind as TV
import chart
import macro
import paper
import pa as P

# ---------------- settings ----------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
MIN_VOLUME = float(os.getenv("MIN_VOLUME_USDT", "5000000"))
SCAN_INTERVAL = int(os.getenv("SCAN_INTERVAL_MIN", "5")) * 60
COOLDOWN = int(os.getenv("COOLDOWN_MIN", "120")) * 60
MAX_LEV = int(os.getenv("MAX_LEVERAGE", "5"))
RISK_PCT = float(os.getenv("RISK_PERCENT", "1"))
SIGNAL_LOG = os.getenv("SIGNAL_LOG", "signals.jsonl")

BASE = "https://contract.mexc.com/api/v1/contract"
EXCLUDE = {"USDC_USDT"}
PUMP_PCT, PUMP_VOL = 4.0, 3.0
TEHRAN = timezone(timedelta(hours=3, minutes=30))
BRIEF_HOURS = (9, 18)
MAX_HOLD_BARS = 96  # follow a signal for 24h of 15m candles, then close it

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scanner")
session = requests.Session()
last_signal = {}
open_signals = []   # signals still being followed
lock = threading.Lock()


# ---------------- data ----------------
def get(url, params=None):
    for attempt in range(3):
        try:
            r = session.get(url, params=params, timeout=15)
            r.raise_for_status()
            j = r.json()
            if j.get("success"):
                return j["data"]
        except Exception as e:
            log.warning("request failed (%s): %s", attempt + 1, e)
        time.sleep(2)
    return None


def liquid_symbols():
    data = get(f"{BASE}/ticker") or []
    return [
        (t["symbol"], float(t.get("fundingRate") or 0))
        for t in data
        if t["symbol"].endswith("_USDT") and t["symbol"] not in EXCLUDE
        and (float(t.get("amount24") or 0) >= MIN_VOLUME or t["symbol"] in macro.METALS)
    ]


def klines(symbol, interval, need):
    d = get(f"{BASE}/kline/{symbol}", {"interval": interval})
    if not d or len(d.get("close", [])) < need + 1:
        return None
    # drop the still-open candle so signals don't repaint
    k = {key: [float(x) for x in d[key][:-1]] for key in ("open", "high", "low", "close", "vol")}
    k["time"] = [int(t) for t in d["time"][:-1]]
    return k


# ---------------- journal ----------------
def journal(kind, rec):
    rec = dict(rec, kind=kind)
    log.info("%s_JSON %s", kind, json.dumps(rec, ensure_ascii=False))
    try:
        with open(SIGNAL_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("journal write failed: %s", e)


def load_journal():
    """Rebuild open signals after a restart (works while the disk survives)."""
    if not os.path.exists(SIGNAL_LOG):
        return
    sigs, done = {}, set()
    with open(SIGNAL_LOG, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") == "SIGNAL":
                sigs[r["id"]] = r
            elif r.get("kind") == "RESULT":
                done.add(r["id"])
    open_signals.extend(s for i, s in sigs.items() if i not in done)
    log.info("journal loaded, %d open signals", len(open_signals))


def stats(since_ts=0):
    if not os.path.exists(SIGNAL_LOG):
        return None
    res = []
    with open(SIGNAL_LOG, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") == "RESULT" and r.get("signal_ts", 0) >= since_ts:
                res.append(r)
    if not res:
        return None
    wins = [r for r in res if r["R"] > 0]
    return {"n": len(res), "wins": len(wins), "losses": len(res) - len(wins),
            "total_R": sum(r["R"] for r in res)}


# ---------------- strategy ----------------
def btc_trend():
    """BTC 1h/4h bias for the v5 filter (0 if data is missing)."""
    h1 = klines("BTC_USDT", "Min60", S.EMA_TREND + 5)
    h4 = klines("BTC_USDT", "Hour4", 55)
    return V5.btc_bias(h1, h4) if h1 and h4 else 0


def analyze(symbol, funding, btc=0):
    m15 = klines(symbol, "Min15", S.EMA_TREND + 10)
    h1 = klines(symbol, "Min60", S.EMA_TREND + 5)
    h4 = klines(symbol, "Hour4", 55)
    if not m15 or not h1 or not h4:
        return None
    E = S.prep_entry(m15)
    i = len(m15["close"]) - 1
    sig = V6.setup_at(m15, h1, h4, btc, symbol)
    if sig:
        lev = max(1, min(MAX_LEV, int(10 / sig["stop_pct"]))) if sig["stop_pct"] > 0 else 1
        candle_close = m15["time"][i] + 900
        return dict(sig, type="SIGNAL", symbol=symbol, lev=lev, funding=funding * 100,
                    ts=candle_close, id=f"{symbol}-{candle_close}", _m15=m15, _h1=h1)
    c, v = E["c"], E["v"]
    change = (c[i] - c[i - 1]) / c[i - 1] * 100
    vol_x = v[i] / (E["vavg"][i] or 1e-12)
    if abs(change) >= PUMP_PCT and vol_x >= PUMP_VOL:
        return {"type": "ALERT", "symbol": symbol, "price": c[i], "change": change, "vol_x": vol_x}
    return None


def follow_up():
    """Check every open signal against 15m candles since its entry."""
    with lock:
        pending = list(open_signals)
    for s in pending:
        k = klines(s["symbol"], "Min15", 2)
        if not k:
            continue
        idx = [n for n, t in enumerate(k["time"]) if t >= s["ts"]]
        if not idx:
            continue
        a = idx[0]
        out, r, bars, stop_now = V5.resolve(s, k["high"][a:], k["low"][a:], k["close"][a:],
                                            max_bars=s.get("max_bars") or MAX_HOLD_BARS)
        if out == "OPEN":
            continue
        if out == "OPEN_TP1":
            trail_note(s, stop_now)
            continue
        rec = {"id": s["id"], "symbol": s["symbol"], "side": s["side"], "result": out,
               "R": round(r, 2), "bars": bars, "signal_ts": s["ts"], "closed_at": int(time.time())}
        journal("RESULT", rec)
        pnl = paper.close_trade(s["id"], r)
        send(result_message(s, rec) + (f"\n💼 حساب آزمایشی: {fa(format(pnl, '+.2f'))} دلار → "
                                       f"{fa(format(paper.state['bal'], ',.2f'))} دلار" if pnl is not None else ""))
        with lock:
            open_signals[:] = [x for x in open_signals if x["id"] != s["id"]]
        time.sleep(0.15)


def trail_note(s, stop_now):
    """After TP1: tell the user once to move the stop to entry, then each time the
    trailing stop has moved another 0.5R in profit."""
    pair = s["symbol"].replace("_", "/")
    risk = abs(s["price"] - s["sl"]) or 1e-12
    locked = abs(stop_now - s["price"]) / risk
    if not s.get("tp1_noted"):
        s["tp1_noted"], s["trail_R"] = True, locked
        send(f"✅ تارگت ۱ <b>{pair}</b> خورد: نصف پوزیشن را ببند و حد ضرر بقیه را به نقطه ورود "
             f"({fmt(s['price'])}) ببر. از این به بعد حد ضرر متحرک ({fa(format(V5.TRAIL_ATR, 'g'))} برابر ATR) "
             f"است و هر وقت جابه‌جا شود خبر می‌دهم. تارگت ۲: {fmt(s['tp2'])}")
    elif locked - s.get("trail_R", 0) >= 0.5:
        s["trail_R"] = locked
        send(f"🔒 <b>{pair}</b>: حد ضرر متحرک را به {fmt(stop_now)} ببر "
             f"({fa(format(0.5 * V5.TP1_R + 0.5 * locked, '.2f'))}R سود قفل شد).")


# ---------------- telegram ----------------
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(x):
    return str(x).translate(FA)


def fmt(x):
    s = f"{x:.8f}".rstrip("0").rstrip(".") if x < 1 else f"{x:,.4f}".rstrip("0").rstrip(".")
    return s


def send(text):
    if not TOKEN or not CHAT_ID:
        log.warning("TELEGRAM NOT CONFIGURED - message NOT delivered:\n%s", text)
        return
    try:
        r = session.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                         json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML",
                               "disable_web_page_preview": True}, timeout=15)
        if not r.ok:
            log.error("telegram send failed: %s %s", r.status_code, r.text[:200])
    except Exception as e:
        log.error("telegram send failed: %s", e)


def send_photo(png, caption, fallback_text):
    """sendPhoto with an HTML caption (<= 1024 chars); falls back to a text message."""
    if not TOKEN or not CHAT_ID:
        log.warning("TELEGRAM NOT CONFIGURED - photo NOT delivered:\n%s", caption)
        return
    try:
        r = session.post(f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
                         data={"chat_id": CHAT_ID, "caption": caption, "parse_mode": "HTML"},
                         files={"photo": ("signal.png", png, "image/png")}, timeout=30)
        if r.ok:
            return
        log.error("telegram sendPhoto failed: %s %s", r.status_code, r.text[:200])
    except Exception as e:
        log.error("telegram sendPhoto failed: %s", e)
    send(fallback_text)


def rsi_fa(r, side):
    if side == "SHORT":
        if r < 30:
            return "اشباع فروش؛ احتمال برگشت کوتاه، با احتیاط"
        if r <= 50:
            return "زیر ۵۰، مومنتوم نزولی"
        return "بالای ۵۰؛ فروش در اوج پولبک"
    if r > 70:
        return "اشباع خرید؛ احتمال اصلاح کوتاه، با احتیاط"
    if r >= 50:
        return "بالای ۵۰، مومنتوم صعودی"
    return "زیر ۵۰؛ خرید در کف پولبک"


def caption_v5(s):
    """Persian caption with the TA reasons for the chart photo (fits Telegram's 1024 limit)."""
    pair = s["symbol"].replace("_", "/")
    long_ = s["side"] == "LONG"
    icon = "🟢" if long_ else "🔴"
    side_fa = "لانگ (خرید)" if long_ else "شورت (فروش)"
    trend = "صعودی" if long_ else "نزولی"
    adx = s.get("adx1h", 0)
    adx_fa = "خیلی قوی" if adx >= 40 else ("قوی" if adx >= 30 else "متوسط رو به قوی")
    v5 = s.get("ver") == 5
    btc_fa = ("، بیت‌کوین " + {1: "هم‌جهت", 0: "خنثی", -1: "مخالف"}[s.get("btc", 0) * (1 if long_ else -1)]) if v5 else ""
    ema_ok = (s["price"] > s.get("ema20", 0) > s.get("ema50", 0)) if long_ else (s["price"] < s.get("ema20", 1e18) < s.get("ema50", 1e18))
    pats = "، ".join(P.LABELS[p] for p in s.get("pats", []) if p in P.LABELS) or "-"
    mood = macro.mood_line()
    hull = s.get("setup") == "hull1h"
    tv_line = ""
    if s.get("tv") == "ut_bot":
        tv_line = (f"• {V6.TV_FA['ut_bot']}: قیمت {'بالای' if long_ else 'زیر'} حد ضرر متحرک UT Bot "
                   f"(ATR ۱۰، ضریب ۱) است؛ خط نارنجی روی چارت\n")
    elif hull:
        tv_line = (f"• {V6.TV_FA['hull']}: رنگ میانگین هال ۵۵ ساعتی به {'سبز (صعودی)' if long_ else 'قرمز (نزولی)'} "
                   f"برگشت؛ خط هال روی چارت ۱ ساعته\n")
    return (
        f"{icon} <b>{side_fa} {pair}</b> | KCEX فیوچرز، {'۱ ساعته' if hull else '۱۵ دقیقه'}\n"
        f"📌 {V6.NAMES.get(s.get('setup'), '')}" + (" + تأیید UT Bot" if s.get("tv") == "ut_bot" else "") + "\n\n"
        f"🧭 <b>تحلیل تکنیکال</b>\n"
        f"• روند: ۱ و ۴ ساعته {trend}، ADX ساعتی {fa(format(adx, '.0f'))} ({adx_fa}){btc_fa}"
        + ("، EMA20/50 هم‌جهت" if ema_ok else "") + "\n"
        + tv_line +
        (f"• ساختار: {'HH/HL' if long_ else 'LH/LL'} در ۱۵ دقیقه و ۱ ساعته | کندل: {pats}\n" if not hull else "") +
        f"• RSI ۱۵ دقیقه: {fa(format(s['rsi'], '.0f'))} ({rsi_fa(s['rsi'], s['side'])})\n"
        f"• حجم: {fa(format(s['vol_x'], '.1f'))} برابر میانگین ۲۰ کندل | ATR {fa(format(s['atr_pct'], '.2f'))}%\n\n"
        f"ورود: {fmt(s['price'])}\n"
        f"حد ضرر: {fmt(s['sl'])} ({fa(format(s['stop_pct'], '.2f'))}%)\n"
        f"تارگت ۱: {fmt(s['tp1'])} (۱R، نصف را ببند، حد ضرر به ورود)\n"
        + (f"تارگت ۲: {fmt(s['tp2'])} (۴R، بقیه با حد ضرر متحرک {fa(format(V5.TRAIL_ATR, 'g'))}×ATR"
           + ("، حداکثر ۴۸ ساعت" if hull else "") + ")\n" if v5 else
           f"تارگت ۲: {fmt(s['tp2'])} (۲R، قوانین نسخه ۴ برای طلا/نقره/سهام)\n") +
        f"اهرم حداکثر {fa(s['lev'])}x ایزوله | ریسک {fa(RISK_PCT)}% حساب | فاندینگ {fa(format(s['funding'], '+.3f'))}%\n"
        + (f"{mood}\n" if mood else "") +
        "این توصیه مالی نیست."
    )


def message(s):
    pair = s["symbol"].replace("_", "/")
    if s["type"] == "ALERT":
        arrow = "🚀 پامپ" if s["change"] > 0 else "🔻 دامپ"
        return (f"{arrow} <b>{pair}</b> (فیوچرز KCEX)\n"
                f"حرکت ۱۵ دقیقه: {fa(format(s['change'], '+.2f'))}%  |  "
                f"حجم {fa(format(s['vol_x'], '.1f'))} برابر\n"
                f"قیمت: {fmt(s['price'])}\n⚠️ فقط زیر نظر بگیر، هنوز ستاپ ورود نیست.")
    icon = "🟢" if s["side"] == "LONG" else "🔴"
    tag = {"XAU_USDT": "🥇 طلا ", "XAUT_USDT": "🥇 طلا ", "SILVER_USDT": "🥈 نقره "}.get(s["symbol"], "")
    mood = macro.mood_line()
    side_fa = "لانگ (خرید)" if s["side"] == "LONG" else "شورت (فروش)"
    trend = "صعودی" if s["side"] == "LONG" else "نزولی"
    pats = "، ".join(P.LABELS[p] for p in s.get("pats", []) if p in P.LABELS)
    return (f"{icon} {tag}<b>{side_fa} {pair}</b> (فیوچرز KCEX، تایم ۱۵ دقیقه)\n"
            f"📌 {V6.NAMES.get(s.get('setup'), '')} | روند ۱ و ۴ ساعته {trend} | ساختار {'HH/HL' if s['side'] == 'LONG' else 'LH/LL'}"
            + (f" | {pats}" if pats else "") +
            f" | حجم {fa(format(s['vol_x'], '.1f'))} برابر\n\n"
            f"ورود: {fmt(s['price'])}\n"
            f"حد ضرر: {fmt(s['sl'])} ({fa(format(s['stop_pct'], '.2f'))}%، "
            f"{fa(format(V.SL_ATR, 'g'))} برابر ATR)\n"
            f"تارگت ۱: {fmt(s['tp1'])} ({fa(format(V.TP1_R, 'g'))}R، نصف پوزیشن را ببند و حد ضرر را به نقطه ورود ببر)\n"
            + (f"تارگت ۲: {fmt(s['tp2'])} ({fa(format(V5.TP2_R, 'g'))}R، بقیه با حد ضرر متحرک {fa(format(V5.TRAIL_ATR, 'g'))}×ATR)\n\n"
               if s.get("ver") == 5 else f"تارگت ۲: {fmt(s['tp2'])} (۲R)\n\n") +
            f"اهرم: حداکثر {fa(s['lev'])}x، مارجین Isolated\n"
            f"ریسک: {fa(RISK_PCT)}% حساب در هر معامله\n"
            f"فاندینگ {fa(format(s['funding'], '+.4f'))}%\n"
            + (f"{mood}\n" if mood else "") +
            f"نتیجه این سیگنال خودکار ثبت و گزارش می‌شود. این توصیه مالی نیست.")


def result_message(s, rec):
    pair = s["symbol"].replace("_", "/")
    label = {"SL": "❌ حد ضرر خورد", "TP1": "✅ تارگت ۱ خورد (بقیه با حد ضرر متحرک / سر به سر بسته شد)",
             "TP2": "✅✅ تارگت ۲ خورد", "TIME": f"⏱ بعد از {fa((s.get('max_bars') or MAX_HOLD_BARS) // 4)} ساعت بسته شد"}[rec["result"]]
    hours = rec["bars"] * 15 / 60
    return (f"{label}\n<b>{pair}</b> {'لانگ' if s['side'] == 'LONG' else 'شورت'} از {fmt(s['price'])}\n"
            f"نتیجه: {fa(format(rec['R'], '+.2f'))}R (بعد از کارمزد)، بعد از {fa(format(hours, '.1f'))} ساعت")


def daily_report():
    st = stats(time.time() - 86400) or {"n": 0, "wins": 0, "losses": 0, "total_R": 0.0}
    send(f"📊 کارنامه ۲۴ ساعت گذشته\n"
         f"بسته‌شده: {fa(st['n'])}  |  سود: {fa(st['wins'])}  |  ضرر: {fa(st['losses'])}\n"
         f"جمع: {fa(format(st['total_R'], '+.2f'))}R  |  "
         f"باز: {fa(len(open_signals))}\n" + paper.summary_fa(fa))


# ---------------- main loop ----------------
def scan_once():
    syms = liquid_symbols()
    log.info("scanning %d symbols", len(syms))
    found = 0
    btc = btc_trend()
    for sym, funding in syms:
        if time.time() - last_signal.get(sym, 0) < COOLDOWN:
            continue
        try:
            s = analyze(sym, funding, btc)
        except Exception as e:
            log.warning("%s analyze error: %s", sym, e)
            continue
        if s:
            if s["type"] == "SIGNAL":
                if any(o["id"] == s["id"] for o in open_signals):
                    continue
                ok, why = macro.allow(sym, s["side"])
                if not ok:
                    journal("FILTERED", {"id": s["id"], "symbol": sym, "side": s["side"],
                                         "reason": why, "score": macro.state["score"]})
                    last_signal[sym] = time.time()
                    continue
                journal("SIGNAL", {k: s.get(k) for k in ("id", "symbol", "side", "price", "sl", "tp1",
                                                         "tp2", "stop_pct", "rsi", "vol_x", "ts", "setup",
                                                         "atr", "ver", "adx1h", "btc", "tv", "tf",
                                                         "max_bars")})
                s["risk_usd"] = paper.open_trade(s)
                with lock:
                    open_signals.append(s)
            if s["type"] == "SIGNAL":
                send_signal(s)
            else:
                send(message(s))
            last_signal[sym] = time.time()
            found += 1
        time.sleep(0.15)
    log.info("scan done, %d signals, %d open", found, len(open_signals))


def render_chart(m15, h1, s):
    """Chart with the TradingView indicator of the setup drawn on it."""
    name = V6.EN_NAMES.get(s.get("setup"), "")
    if s.get("setup") == "hull1h" and h1:
        d, hma = TV.hull(h1["close"], 55)
        cols = ["#00e676" if x == 1 else "#ff1744" for x in d]
        return chart.render(h1, s, "Hull Suite HMA55 (1h)", tf="1h",
                            extra=[{"label": "Hull 55", "y": hma, "colors": cols,
                                    "flip_text": "Hull turned " + ("UP" if d[-1] == 1 else "DOWN")}])
    if s.get("tv") == "ut_bot":
        _, line = V6.ut_state(m15)
        return chart.render(m15, s, name + " + UT Bot",
                            extra=[{"label": "UT Bot stop", "y": line, "color": "#ff9800"}])
    return chart.render(m15, s, name)


def send_signal(s):
    """Chart photo + Persian TA caption; plain text if the chart fails."""
    m15, h1 = s.pop("_m15", None), s.pop("_h1", None)
    try:
        png = render_chart(m15, h1, s) if m15 else None
    except Exception as e:
        log.warning("chart failed for %s: %s", s["symbol"], e)
        png = None
    if png:
        send_photo(png, caption_v5(s), message(s))
    else:
        send(message(s))


def scanner_loop():
    if not TOKEN or not CHAT_ID:
        log.error("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing: signals will only appear in logs!")
    load_journal()
    known = {o["id"] for o in open_signals}
    restored = [o for o in paper.load() if o["id"] not in known]
    open_signals.extend(restored)
    send("✅ اسکنر کریپتو نسخه ۶ شروع به کار کرد: ستاپ‌های نسخه ۵ (روند ساعتی قوی، بیت‌کوین مخالف نیست) "
         "فقط با تأیید اندیکاتور UT Bot از TradingView"
         + ("، به‌علاوه ستاپ Hull Suite ساعتی" if V6.HULL_ON else "") +
         "؛ خروج با تارگت ۱ و حد ضرر متحرک؛ هر سیگنال با تصویر چارت و خط اندیکاتور.\n" + paper.summary_fa(fa))
    last_day = datetime.now(timezone.utc).date()
    sent_brief = set()
    while True:
        start = time.time()
        try:
            follow_up()
            scan_once()
        except Exception as e:
            log.error("scan failed: %s", e)
        teh = datetime.now(TEHRAN)
        slot = (teh.date(), teh.hour)
        if teh.hour in BRIEF_HOURS and slot not in sent_brief and macro.state["updated"]:
            sent_brief.add(slot)
            text = macro.brief()
            if text:
                send(text)
        today = datetime.now(timezone.utc).date()
        if today != last_day:
            last_day = today
            daily_report()
        time.sleep(max(30, SCAN_INTERVAL - (time.time() - start)))


def keep_awake():
    """Ping our own public URL every 10 min so Render's free plan never spins down."""
    url = os.getenv("RENDER_EXTERNAL_URL")
    if not url:
        return
    while True:
        time.sleep(600)
        try:
            requests.get(url, timeout=20)
        except Exception as e:
            log.warning("keep-awake ping failed: %s", e)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=macro.loop, daemon=True).start()
    threading.Thread(target=scanner_loop, daemon=True).start()
    threading.Thread(target=keep_awake, daemon=True).start()
    port = int(os.getenv("PORT", "10000"))
    log.info("health server on port %d", port)
    HTTPServer(("0.0.0.0", port), Health).serve_forever()
