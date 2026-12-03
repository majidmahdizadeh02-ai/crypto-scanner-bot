"""
v7 = v6 setups (unchanged) + Fibonacci levels + position sizing + risk rules.

Round 2 of TradingView scripts (Range Filter, QQE MOD, HalfTrend, AlphaTrend,
OTT, Trend Magic, Nadaraya-Watson RQ kernel, Pivot Point SuperTrend, Coral
Trend, LuxAlgo fractal structure) did not beat v6 out of sample, so the entry
logic is still v6 (v5 setups + UT Bot confirmation). See REPORT_TV2.md.

Every signal now carries:
  fib    : last impulse swing, retracement / extension levels, 0.5-0.618 zone (fib.py)
  plan   : FIB_MODE=info (default) -> v6 entry/stop/targets, Fib levels for reference
           FIB_MODE=trade          -> Fib entry (limit at 0.5 or market), stop beyond
                                      the swing + 0.25 ATR, TP1 1.618 / TP2 2.0 extension,
                                      skipped if reward:risk to TP1 < MIN_RR_TP1 (1.5),
                                      limit cancelled after LIMIT_FILL_BARS (8 x 15m)
  sizing : size in USDT and coins, leverage, margin (sizing.py)
Management in both modes: TP1 closes half, stop to entry, runner trails 2 x ATR,
hard TP2; 24h max hold (48h for the optional Hull setup).
"""
import fib as F
import sizing as Z
import strategy6 as V6

NAMES, EN_NAMES, TV_FA = V6.NAMES, V6.EN_NAMES, V6.TV_FA
TRAIL_ATR = V6.TRAIL_ATR
ut_state, is_crypto, btc_bias, HULL_ON = V6.ut_state, V6.is_crypto, V6.btc_bias, V6.HULL_ON


def setup_at(m15, h1, h4, btc=0, symbol="", hull=None, mode=None):
    sig = V6.setup_at(m15, h1, h4, btc, symbol, hull)
    if not sig:
        return None
    mode = mode or F.FIB_MODE
    g = 1 if sig["side"] == "LONG" else -1
    a15 = sig.get("atr") if sig.get("tf", "15m") == "15m" else sig["atr_pct"] * sig["price"] / 100
    fb = F.levels(m15, sig["side"], a15)
    sig["fib"] = fb
    sig["plan_mode"] = "v6"
    if mode == "trade" and sig.get("ver") == 5:
        p, why = F.plan(fb, sig["price"], a15)
        if not p:
            sig["skip_reason"] = why
            return sig                     # caller skips it (journaled as FILTERED)
        sig.update(signal_price=sig["price"], price=p["entry"], sl=p["stop"], tp1=p["tp1"], tp2=p["tp2"],
                   limit=p["limit"], rr_tp1=p["rr"], plan_mode="fib",
                   stop_pct=abs(p["entry"] - p["stop"]) / p["entry"] * 100)
    else:
        sig["rr_tp1"] = abs(sig["tp1"] - sig["price"]) / abs(sig["price"] - sig["sl"])
    sig["rr_tp2"] = abs(sig["tp2"] - sig["price"]) / abs(sig["price"] - sig["sl"])
    sig["sizing"] = Z.size(sig["price"], sig["sl"])
    sig["risk_pct"] = sig["sizing"]["risk_pct"] if sig["sizing"] else Z.RISK_PCT
    return sig


def resolve(sig, highs, lows, closes, fee_pct=0.12, max_bars=96):
    """Like V5.resolve but with R taken from the actual levels (Fib targets are not
    1R/4R) and a pending limit order: (result, R, bars, stop_now).
    Extra results: PENDING (limit not filled yet), UNFILLED, MISSED (ran to TP1 first)."""
    if sig.get("ver") != 5 or not sig.get("atr"):
        return V6.resolve(sig, highs, lows, closes, fee_pct, max_bars)
    g = 1 if sig["side"] == "LONG" else -1
    e, a = sig["price"], sig["atr"]
    stop, t1, t2 = sig["sl"], sig["tp1"], sig["tp2"]
    off = 0
    if sig.get("limit") and not sig.get("filled"):
        for n, (h, l) in enumerate(zip(highs, lows)):
            if n >= F.FILL_BARS:
                return "UNFILLED", 0.0, n, stop
            touch = (l <= e) if g == 1 else (h >= e)
            if not touch and ((h >= t1) if g == 1 else (l <= t1)):
                return "MISSED", 0.0, n + 1, stop
            if touch:
                off = n
                break
        else:
            return "PENDING", 0.0, len(highs), stop
        sig["filled"] = True
        sig["fill_offset"] = off
    elif sig.get("filled"):
        off = sig.get("fill_offset", 0)
    risk = abs(e - stop)
    fee_r = fee_pct / 100 * e / risk
    r1, r2 = abs(t1 - e) / risk, abs(t2 - e) / risk
    half, n = False, 0
    H, L, C = highs[off:], lows[off:], closes[off:]
    for n, (h, l, c) in enumerate(zip(H, L, C), 1):
        if n > max_bars:
            n = max_bars
            break
        hit = (l <= stop) if g == 1 else (h >= stop)
        if not half:
            if hit:
                return "SL", -1 - fee_r, n + off, stop
            if (h >= t1) if g == 1 else (l <= t1):
                half, stop = True, e
                if (h >= t2) if g == 1 else (l <= t2):
                    return "TP2", 0.5 * r1 + 0.5 * r2 - fee_r, n + off, stop
                stop = max(stop, c - TRAIL_ATR * a) if g == 1 else min(stop, c + TRAIL_ATR * a)
            continue
        if hit:
            return "TP1", 0.5 * r1 + 0.5 * (stop - e) * g / risk - fee_r, n + off, stop
        if (h >= t2) if g == 1 else (l <= t2):
            return "TP2", 0.5 * r1 + 0.5 * r2 - fee_r, n + off, stop
        stop = max(stop, c - TRAIL_ATR * a) if g == 1 else min(stop, c + TRAIL_ATR * a)
    if len(C) < max_bars:
        return ("OPEN_TP1" if half else "OPEN"), 0.0, n + off, stop
    mv = (C[max_bars - 1] - e) * g / risk
    return ("TP1" if half else "TIME"), (0.5 * r1 + 0.5 * mv if half else mv) - fee_r, max_bars + off, stop
