"""
v5 = the v4 setups (liquidity sweep + structure, Bollinger squeeze breakout)
with three trend-quality filters and a trailing exit, chosen by walk-forward
testing on 120 days of MEXC futures data (31 liquid crypto pairs).

Entry filters added on top of v4 (all must pass):
  - 1h ADX(14) >= 25: the 1h trend is actually trending. v4 trades taken with
    1h ADX < 20 lost about -0.22R each in every test window.
  - BTC 1h/4h trend is not against the trade (same EMA rule as the coin's own
    filter). Trades against BTC lost in both halves of the training data.
  - ATR(14) on 15m >= 0.5% of price: skip quiet, choppy coins where fees eat R.

Exit: stop 2 x ATR. TP1 = 1R: close half, move the stop to entry. The other
half trails 2 x ATR (entry ATR) behind the best 15m close, with a hard TP2 at
4R. Closed after 24h if neither stop nor TP2 is hit.

Walk-forward result (fees 0.12% round trip, stop wins ties):
  training 2026-08-05 .. 11-04 (3 folds, each positive):  137 trades, 66% win, +0.32R, PF 1.9
  unseen   2026-11-05 .. 12-03:  v4 181 trades, 58% win, +0.12R, PF 1.26, max DD 12.7R
                                 v5  67 trades, 67% win, +0.39R, PF 2.11, max DD  8.1R
Most unseen trades were shorts (falling market); longs are few and unproven.

Non-crypto contracts (gold, silver, oil, indices, tokenized stocks/ETFs) keep
the plain v4 rules and exits: on 12 of them the v5 filters lost in training
(22 trades, -0.24R) while v4 rules were slightly positive (90 trades, +0.07R),
and a BTC filter makes no sense there.
"""
import strategy as S
import strategy4 as V4

SL_ATR, TP1_R, TP2_R, TRAIL_ATR = 2.0, 1.0, 4.0, 2.0
MIN_ADX_1H, MIN_ATR_PCT = 25.0, 0.5
NAMES = V4.NAMES
EN_NAMES = {"sweep": "Liquidity sweep + reclaim", "bb_break": "Bollinger squeeze breakout"}


def adx(h, l, c, n=14):
    """Wilder ADX series."""
    tr, pdm, ndm = [0.0], [0.0], [0.0]
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        ndm.append(dn if dn > up and dn > 0 else 0.0)
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))

    def rma(x):
        out = [0.0] * len(x)
        if len(x) <= n:
            return out
        v = sum(x[1:n + 1]) / n
        for i in range(n, len(x)):
            v = v if i == n else (v * (n - 1) + x[i]) / n
            out[i] = v
        return out

    at, p, m = rma(tr), rma(pdm), rma(ndm)
    dx = [0.0] * len(c)
    for i in range(len(c)):
        if at[i] > 0:
            pi, mi = 100 * p[i] / at[i], 100 * m[i] / at[i]
            dx[i] = 100 * abs(pi - mi) / (pi + mi) if pi + mi else 0
    return rma(dx)


def btc_bias(h1, h4):
    """BTC's own 1h/4h trend (1 up, -1 down, 0 mixed) from closed candles."""
    H = S.prep_htf(h1, h4)
    return S.htf_bias(H, len(h1["close"]) - 1, len(h4["close"]) - 1)


NON_CRYPTO = ("STOCK", "XAU", "SILVER", "GOLD", "PAXG", "OIL", "SPX", "NAS100", "SPY", "QQQ",
              "SOXL", "SOXS", "NVIDIA", "TESLA", "ANTHROPIC", "OPENAI", "KORU", "SNXX", "MUU",
              "DRAM", "COPPER", "NATGAS", "PLATINUM", "PALLADIUM")


def is_crypto(symbol):
    return not any(k in symbol for k in NON_CRYPTO)


def setup_at(m15, h1, h4, btc=0, symbol=""):
    """Evaluate the last closed 15m candle. btc = BTC bias from btc_bias()."""
    sig = V4.setup_at(m15, h1, h4)
    if not sig:
        return None
    g = 1 if sig["side"] == "LONG" else -1
    a1 = adx(h1["high"], h1["low"], h1["close"])[-1]
    crypto = is_crypto(symbol)
    if crypto and (a1 < MIN_ADX_1H or btc * g < 0 or sig["atr_pct"] < MIN_ATR_PCT):
        return None
    price = sig["price"]
    d = sig["price"] - sig["sl"] if g == 1 else sig["sl"] - sig["price"]  # = 2 x ATR
    E = S.prep_entry(m15)
    i = len(m15["close"]) - 1
    sig.update(atr=d / SL_ATR, adx1h=a1, btc=btc if crypto else 0, ema20=E["ema_f"][i],
               ema50=E["ema_s"][i], ver=5 if crypto else 4)
    if crypto:
        sig.update(tp1=price + g * d * TP1_R, tp2=price + g * d * TP2_R)
    return sig


def resolve(sig, highs, lows, closes, fee_pct=0.12, max_bars=96):
    """v5 exit on the candles after entry. Returns (result, R after fees, bars, stop_now).
    result: SL / BE / TP1 (runner trailed out) / TP2 / TIME / OPEN.
    stop_now is the current stop for an OPEN trade (entry or trailed level)."""
    if sig.get("ver") != 5 or not sig.get("atr"):   # v4 trade still open from before the upgrade
        out, r, n = S.resolve(sig, highs, lows, closes, fee_pct, max_bars)
        return out, r, n, sig["sl"]
    g = 1 if sig["side"] == "LONG" else -1
    e, a = sig["price"], sig["atr"]
    risk = abs(e - sig["sl"])
    stop, t1, t2 = sig["sl"], sig["tp1"], sig["tp2"]
    fee_r = fee_pct / 100 * e / risk
    half = False
    n = 0
    for n, (h, l, c) in enumerate(zip(highs, lows, closes), 1):
        if n > max_bars:
            n = max_bars
            break
        hit_sl = (l <= stop) if g == 1 else (h >= stop)
        if not half:
            if hit_sl:
                return "SL", -1 - fee_r, n, stop
            if (h >= t1) if g == 1 else (l <= t1):
                half, stop = True, e
                if (h >= t2) if g == 1 else (l <= t2):
                    return "TP2", 0.5 * TP1_R + 0.5 * TP2_R - fee_r, n, stop
                stop = max(stop, c - TRAIL_ATR * a) if g == 1 else min(stop, c + TRAIL_ATR * a)
            continue
        if hit_sl:
            return "TP1", 0.5 * TP1_R + 0.5 * (stop - e) * g / risk - fee_r, n, stop
        if (h >= t2) if g == 1 else (l <= t2):
            return "TP2", 0.5 * TP1_R + 0.5 * TP2_R - fee_r, n, stop
        stop = max(stop, c - TRAIL_ATR * a) if g == 1 else min(stop, c + TRAIL_ATR * a)
    if len(closes) < max_bars:
        return ("OPEN_TP1" if half else "OPEN"), 0.0, n, stop
    last = closes[max_bars - 1]
    mv = (last - e) * g / risk
    if half:
        return "TP1", 0.5 * TP1_R + 0.5 * mv - fee_r, max_bars, stop
    return "TIME", mv - fee_r, max_bars, stop
