"""Fibonacci levels for a signal (v7).

Swing structure uses pa.pivots (3 bars each side). A pivot is only used once it
is confirmed (3 closed bars after it), so the levels never repaint.

For a LONG: the impulse runs from the last confirmed 15m swing LOW to the
highest high since then (up to the signal candle). For a SHORT: from the last
confirmed swing HIGH to the lowest low since then.
  retracement x  -> ext - g * x * range      (0.382, 0.5, 0.618, 0.786, 1.0)
  extension  X   -> ext + g * (X - 1) * range (1.272, 1.618, 2.0)

Walk-forward test on the v6 setups (2026-12-03, /workspace/work/csb_v5/fibtest.py):
none of 12 Fib entry/stop/target variants beat the v6 plan in every training
fold, and all were worse than v6 on the unseen weeks (best: limit 0.5 / stop
beyond the swing / TP 1.618-2.0: 25 trades +0.25R, total +6.4R, vs v6 48 trades
+0.56R, +27.0R). Limit orders missed 40-50% of setups, mostly the winners that
never pulled back. So by default (FIB_MODE=info) the levels are shown for
reference and the trade plan stays v6's. FIB_MODE=trade uses the Fib plan below.
"""
import os

import pa as P

FIB_MODE = os.getenv("FIB_MODE", "info")             # info | trade
ENTRY = os.getenv("FIB_ENTRY", "limit")              # limit | market (trade mode)
LIMIT_LVL = float(os.getenv("FIB_LIMIT_LEVEL", "0.5"))
STOP_LVL = float(os.getenv("FIB_STOP_LEVEL", "1.0"))  # 1.0 = beyond the swing, or 0.786
STOP_BUF_ATR = float(os.getenv("FIB_STOP_BUFFER_ATR", "0.25"))
TP1_EXT = float(os.getenv("FIB_TP1", "1.618"))
TP2_EXT = float(os.getenv("FIB_TP2", "2.0"))
MIN_RR_TP1 = float(os.getenv("MIN_RR_TP1", "1.5"))
FILL_BARS = int(os.getenv("LIMIT_FILL_BARS", "8"))   # 15m bars = 2h
MIN_RANGE_ATR = 1.0
RETR = (0.382, 0.5, 0.618, 0.786, 1.0)
EXT = (1.272, 1.618, 2.0)


def levels(m15, side, atr):
    """Fib structure on closed 15m candles ending at the signal candle, or None."""
    h, l = m15["high"], m15["low"]
    i = len(h) - 1
    g = 1 if side == "LONG" else -1
    sh, sl = P.pivots(h, l)
    piv = [(p, v) for p, v in (sl if g == 1 else sh) if p + P.PIVOT <= i]
    if not piv:
        return None
    p0, v0 = piv[-1]
    if g == 1:
        k = max(range(p0, i + 1), key=lambda j: h[j]); ext = h[k]
    else:
        k = min(range(p0, i + 1), key=lambda j: l[j]); ext = l[k]
    rng = abs(ext - v0)
    if atr and rng < MIN_RANGE_ATR * atr:
        return None
    lv = {f"{x:g}": ext - g * x * rng for x in RETR}
    lv.update({f"{x:g}": ext + g * (x - 1) * rng for x in EXT})
    return {"g": g, "swing_idx": p0, "swing": v0, "ext_idx": k, "ext": ext, "range": rng,
            "levels": lv, "zone": (lv["0.5"], lv["0.618"]), "bars_back": i - p0}


def plan(fb, close, atr):
    """Fib trade plan (entry, stop, tp1, tp2, limit?, rr) or (None, reason)."""
    if not fb:
        return None, "no_swing"
    g, lv, rng, ext = fb["g"], fb["levels"], fb["range"], fb["ext"]
    stop = ext - g * STOP_LVL * rng - g * STOP_BUF_ATR * atr
    tp1 = ext + g * (TP1_EXT - 1) * rng
    tp2 = ext + g * (TP2_EXT - 1) * rng
    limit = False
    entry = close
    if ENTRY == "limit":
        e_l = ext - g * LIMIT_LVL * rng
        if (close - e_l) * g > 0:
            entry, limit = e_l, True
    if (entry - stop) * g <= 0:
        return None, "stop_wrong_side"
    rr = (tp1 - entry) * g / ((entry - stop) * g)
    if rr < MIN_RR_TP1:
        return None, f"rr<{MIN_RR_TP1:g}"
    return {"entry": entry, "stop": stop, "tp1": tp1, "tp2": tp2, "limit": limit, "rr": rr}, "ok"
