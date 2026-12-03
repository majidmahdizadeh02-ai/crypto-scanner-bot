"""
v6 = v5 + two popular public TradingView scripts, kept only because they passed
the same walk-forward test as v5 (31 liquid MEXC crypto perps, fees 0.12% round
trip, stop wins ties, 2h cooldown; training 2026-08-05 .. 11-04 in 3 folds,
unseen 2026-11-05 .. 12-03 run once).

8 scripts were ported and tested (tvind.py): SuperTrend, UT Bot Alerts, Squeeze
Momentum, SSL channel, Chandelier Exit, Hull Suite, WaveTrend, Turtle/Donchian;
on 15m and 1h; raw, with the 1h/4h trend filter, and with v5's filters; with
v5's exit and with the script's own exit. As stand-alone strategies 94 of 96
variants lost money in at least one training fold.

1. UT Bot confirmation (QuantNomad "UT Bot Alerts", key 1, ATR 10, on 15m):
   a crypto v5 setup is only sent when price is on the trade's side of the
   UT Bot ATR trailing stop. Better in every training fold
   (+0.33/+0.31/+0.32R -> +0.50/+0.43/+0.39R per trade).
   Unseen: v5 67 trades +0.388R PF 2.11 total +26.0R DD 8.1R
        -> v6 48 trades +0.563R PF 2.95 total +27.0R DD 7.1R.

2. Hull Suite 1h setup (InSilico "Hull Suite", HMA 55 on 1h): a new setup when
   the 1h Hull turns (HMA > HMA 2 bars ago flips), with the 1h/4h trend, 1h
   ADX >= 25, BTC not against and 15m ATR >= 0.5%; v5 exit on 2 x 1h-ATR,
   48h max hold. Positive in every training fold (+0.42/+0.13/+0.03R) but weak
   on the unseen weeks alone (51 trades +0.07R PF 1.14). Added to v6 it raises
   total R (+27.0 -> +30.2R) but lowers R per trade (+0.56 -> +0.31) and raises
   drawdown (7.1 -> 9.0R). So it is OFF unless the env var HULL_1H=1.

Non-crypto contracts (metals, oil, indices, stocks) keep the plain v4 rules.
"""
import os

import strategy as S
import strategy5 as V5
import tvind as T

HULL_ON = os.getenv("HULL_1H", "0") == "1"
HULL_MAX_BARS = 192          # 48h of 15m candles
NAMES = dict(V5.NAMES, hull1h="Hull Suite (میانگین هال ۵۵، ۱ ساعته)")
EN_NAMES = dict(V5.EN_NAMES, hull1h="Hull Suite HMA55 (1h) trend flip")
TV_FA = {"ut_bot": "تأیید UT Bot (QuantNomad)", "hull": "Hull Suite (InSilico)"}


def ut_state(m15):
    """UT Bot direction (1/-1) on the last closed 15m candle and its stop line."""
    d, line = T.ut_bot(m15["high"], m15["low"], m15["close"], key=1.0, period=10)
    return d[-1], line


def hull_setup(m15, h1, h4, btc=0, symbol=""):
    """Hull Suite 1h trend flip on the 1h candle that closed with the last 15m candle."""
    if not V5.is_crypto(symbol) or len(h1["close"]) < 210 or len(m15["close"]) < 30:
        return None
    if h1["time"][-1] + 3600 != m15["time"][-1] + 900:
        return None                              # only right after a 1h close
    d, hma = T.hull(h1["close"], 55)
    if not (d[-1] and d[-2] and d[-1] != d[-2]):
        return None
    g = d[-1]
    H = S.prep_htf(h1, h4)
    if S.htf_bias(H, len(h1["close"]) - 1, len(h4["close"]) - 1) != g:
        return None
    a1 = V5.adx(h1["high"], h1["low"], h1["close"])[-1]
    if a1 < V5.MIN_ADX_1H or btc * g < 0:
        return None
    price = m15["close"][-1]
    a15 = T.atr(m15["high"], m15["low"], m15["close"], 14)[-1]
    atr_pct = a15 / price * 100
    if atr_pct < V5.MIN_ATR_PCT:
        return None
    a = T.atr(h1["high"], h1["low"], h1["close"], 14)[-1]
    risk = V5.SL_ATR * a
    E = S.prep_entry(m15)
    i = len(m15["close"]) - 1
    return {"side": "LONG" if g == 1 else "SHORT", "price": price, "sl": price - g * risk,
            "tp1": price + g * risk * V5.TP1_R, "tp2": price + g * risk * V5.TP2_R,
            "stop_pct": risk / price * 100, "rsi": E["rsi"][i], "vol_x": E["v"][i] / (E["vavg"][i] or 1e-12),
            "atr_pct": atr_pct, "setup": "hull1h", "pats": [], "st1h": 1, "atr": a, "adx1h": a1,
            "btc": btc, "ema20": E["ema_f"][i], "ema50": E["ema_s"][i], "ver": 5, "tv": "hull",
            "tf": "1h", "max_bars": HULL_MAX_BARS, "hma": hma[-1]}


def setup_at(m15, h1, h4, btc=0, symbol="", hull=None):
    """v5 setup (+ UT Bot confirmation for crypto), else the Hull 1h setup if enabled."""
    sig = V5.setup_at(m15, h1, h4, btc, symbol)
    if sig and sig.get("ver") == 5:              # crypto: needs UT Bot agreement
        g = 1 if sig["side"] == "LONG" else -1
        ut, _ = ut_state(m15)
        if ut == g:
            sig.update(tv="ut_bot", tf="15m")
            return sig
        sig = None
    if sig:                                      # non-crypto v4 rules, unchanged
        return sig
    if HULL_ON if hull is None else hull:
        return hull_setup(m15, h1, h4, btc, symbol)
    return None


resolve = V5.resolve
TRAIL_ATR, TP1_R, TP2_R = V5.TRAIL_ATR, V5.TP1_R, V5.TP2_R
btc_bias, is_crypto = V5.btc_bias, V5.is_crypto
