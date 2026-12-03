"""Popular public TradingView indicators, ported from their Pine source to plain
Python (lists in, lists out; no pandas). Every value at bar i uses bars <= i only,
so a signal on a CLOSED candle never repaints.

Sources (open-source scripts on tradingview.com):
  supertrend  KivancOzbilgic "SuperTrend"            tradingview.com/script/r6dAP7yi
  ut_bot      QuantNomad "UT Bot Alerts"             tradingview.com/script/n8ss8BID-UT-Bot-Alerts
  squeeze     LazyBear "Squeeze Momentum Indicator"  tradingview.com/script/nqQ1DT5a-Squeeze-Momentum-Indicator-LazyBear
  ssl         ErwinBeckers "SSL channel"             tradingview.com/script/xzIoaIJC-SSL-channel
  chandelier  everget "Chandelier Exit"              tradingview.com/script/AqXxNS7j-Chandelier-Exit
  hull        InSilico "Hull Suite" (HMA 55)         tradingview.com/script/hg92pFwS-Hull-Suite
  wavetrend   LazyBear "WaveTrend Oscillator [WT]"   tradingview.com/script/2KE8wTuF-Indicator-WaveTrend-Oscillator-WT
  donchian    Turtle 20/10 Donchian breakout         tradingview.com/script/gbxblhGl (jeanobrega), pB5nv16J (Kivanc TUTCI)

Each *_dir() returns a direction series (1 / -1 / 0) and, where the script
draws a line, that line; flips of the direction are the script's Buy / Sell
signals.
"""
import math


def _rma(x, n):
    out = [math.nan] * len(x)
    if len(x) < n:
        return out
    v = sum(x[:n]) / n
    out[n - 1] = v
    for i in range(n, len(x)):
        v = (v * (n - 1) + x[i]) / n
        out[i] = v
    return out


def _ema(x, n):
    out, k, v = [], 2 / (n + 1), None
    for val in x:
        v = val if v is None else val * k + v * (1 - k)
        out.append(v)
    return out


def _sma(x, n):
    out, s = [math.nan] * len(x), 0.0
    for i, val in enumerate(x):
        s += val
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def _wma(x, n):
    out = [math.nan] * len(x)
    den = n * (n + 1) / 2
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        if any(v != v for v in w):
            continue
        out[i] = sum((k + 1) * v for k, v in enumerate(w)) / den
    return out


def _tr(h, l, c):
    return [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]


def atr(h, l, c, n=14):
    return _rma(_tr(h, l, c), n)


def _hh(x, n):
    return [max(x[max(0, i - n + 1):i + 1]) for i in range(len(x))]


def _ll(x, n):
    return [min(x[max(0, i - n + 1):i + 1]) for i in range(len(x))]


def supertrend(h, l, c, period=10, mult=3.0):
    """KivancOzbilgic SuperTrend: src=hl2, ATR(10) RMA, x3. Returns (dir, line)."""
    a = atr(h, l, c, period)
    n = len(c)
    up, dn, tr, line = [0.0] * n, [0.0] * n, [0] * n, [math.nan] * n
    t = 1
    for i in range(n):
        if a[i] != a[i]:
            continue
        src = (h[i] + l[i]) / 2
        u, d = src - mult * a[i], src + mult * a[i]
        if i > 0 and up[i - 1]:
            u = max(u, up[i - 1]) if c[i - 1] > up[i - 1] else u
            d = min(d, dn[i - 1]) if c[i - 1] < dn[i - 1] else d
            if t == -1 and c[i] > dn[i - 1]:
                t = 1
            elif t == 1 and c[i] < up[i - 1]:
                t = -1
        up[i], dn[i], tr[i] = u, d, t
        line[i] = u if t == 1 else d
    return tr, line


def ut_bot(h, l, c, key=1.0, period=10):
    """QuantNomad UT Bot Alerts: ATR trailing stop; Buy = close crosses above it."""
    a = atr(h, l, c, period)
    n = len(c)
    stop, d = [math.nan] * n, [0] * n
    prev = 0.0
    for i in range(n):
        if a[i] != a[i]:
            continue
        loss = key * a[i]
        pc = c[i - 1] if i else c[i]
        if c[i] > prev and pc > prev:
            s = max(prev, c[i] - loss)
        elif c[i] < prev and pc < prev:
            s = min(prev, c[i] + loss)
        elif c[i] > prev:
            s = c[i] - loss
        else:
            s = c[i] + loss
        stop[i] = s
        d[i] = 1 if c[i] > s else -1
        prev = s
    return d, stop


def squeeze(h, l, c, length=20, mult=2.0, kc_len=20, kc_mult=1.5):
    """LazyBear Squeeze Momentum (fixed source, BB mult 2.0, KC 1.5 with true range).
    Returns (on, off, val): on = BB inside KC, off = BB outside KC, val = momentum histogram."""
    n = len(c)
    basis = _sma(c, length)
    dev = [math.nan] * n
    for i in range(length - 1, n):
        w = c[i - length + 1:i + 1]
        m = basis[i]
        dev[i] = mult * math.sqrt(sum((x - m) ** 2 for x in w) / length)
    ma = _sma(c, kc_len)
    rng = _sma(_tr(h, l, c), kc_len)
    on, off = [False] * n, [False] * n
    for i in range(n):
        if dev[i] != dev[i] or rng[i] != rng[i]:
            continue
        ub, lb = basis[i] + dev[i], basis[i] - dev[i]
        uk, lk = ma[i] + rng[i] * kc_mult, ma[i] - rng[i] * kc_mult
        on[i] = lb > lk and ub < uk
        off[i] = lb < lk and ub > uk
    hh, ll = _hh(h, kc_len), _ll(l, kc_len)
    x = [c[i] - ((hh[i] + ll[i]) / 2 + ma[i]) / 2 if ma[i] == ma[i] else math.nan for i in range(n)]
    val = [math.nan] * n
    L = kc_len
    xm = (L - 1) / 2
    sxx = sum((k - xm) ** 2 for k in range(L))
    for i in range(2 * L, n):
        w = x[i - L + 1:i + 1]
        ym = sum(w) / L
        slope = sum((k - xm) * (w[k] - ym) for k in range(L)) / sxx
        val[i] = ym + slope * (L - 1 - xm)      # linreg(x, L, 0)
    return on, off, val


def ssl(h, l, c, length=10):
    """ErwinBeckers SSL channel. Returns (dir, ssl_up, ssl_down)."""
    sh, sl = _sma(h, length), _sma(l, length)
    n = len(c)
    d, up, dn = [0] * n, [math.nan] * n, [math.nan] * n
    hlv = 0
    for i in range(n):
        if sh[i] != sh[i]:
            continue
        hlv = 1 if c[i] > sh[i] else (-1 if c[i] < sl[i] else hlv)
        d[i] = hlv
        dn[i] = sh[i] if hlv < 0 else sl[i]
        up[i] = sl[i] if hlv < 0 else sh[i]
    return d, up, dn


def chandelier(h, l, c, period=22, mult=3.0, use_close=True):
    """everget Chandelier Exit (defaults: ATR 22, x3, use close for extremes).
    Returns (dir, long_stop, short_stop)."""
    a = atr(h, l, c, period)
    hi_src = c if use_close else h
    lo_src = c if use_close else l
    hh, ll = _hh(hi_src, period), _ll(lo_src, period)
    n = len(c)
    ls, ss, d = [math.nan] * n, [math.nan] * n, [0] * n
    dr = 1
    for i in range(n):
        if a[i] != a[i]:
            continue
        lsv, ssv = hh[i] - mult * a[i], ll[i] + mult * a[i]
        lp = ls[i - 1] if i and ls[i - 1] == ls[i - 1] else lsv
        sp = ss[i - 1] if i and ss[i - 1] == ss[i - 1] else ssv
        if i and c[i - 1] > lp:
            lsv = max(lsv, lp)
        if i and c[i - 1] < sp:
            ssv = min(ssv, sp)
        dr = 1 if c[i] > sp else (-1 if c[i] < lp else dr)
        ls[i], ss[i], d[i] = lsv, ssv, dr
    return d, ls, ss


def hull(c, length=55):
    """InSilico Hull Suite, HMA mode: HMA(55); trend up while HMA > HMA[2]."""
    half = _wma(c, length // 2)
    full = _wma(c, length)
    raw = [2 * a - b if a == a and b == b else math.nan for a, b in zip(half, full)]
    hma = _wma(raw, int(round(math.sqrt(length))))
    d = [0] * len(c)
    for i in range(2, len(c)):
        if hma[i] == hma[i] and hma[i - 2] == hma[i - 2]:
            d[i] = 1 if hma[i] > hma[i - 2] else -1
    return d, hma


def wavetrend(h, l, c, n1=10, n2=21):
    """LazyBear WaveTrend: returns (wt1, wt2)."""
    ap = [(a + b + x) / 3 for a, b, x in zip(h, l, c)]
    esa = _ema(ap, n1)
    d = _ema([abs(a - e) for a, e in zip(ap, esa)], n1)
    ci = [(a - e) / (0.015 * dd) if dd else 0.0 for a, e, dd in zip(ap, esa, d)]
    wt1 = _ema(ci, n2)
    wt2 = _sma(wt1, 4)
    return wt1, wt2


def donchian(h, l, entry=20, exit_=10):
    """Turtle System 1 channels from PREVIOUS bars: (upper20, lower20, upper10, lower10)."""
    n = len(h)
    u, lo, ux, lx = ([math.nan] * n for _ in range(4))
    for i in range(entry, n):
        u[i] = max(h[i - entry:i]); lo[i] = min(l[i - entry:i])
    for i in range(exit_, n):
        ux[i] = max(h[i - exit_:i]); lx[i] = min(l[i - exit_:i])
    return u, lo, ux, lx


# ---------------------------------------------------------------- signals
def signals(name, k):
    """Buy/Sell signal series for candle dict k (open/high/low/close).
    Returns (sig, state): sig[i] = 1 Buy / -1 Sell / 0 on closed bar i (the
    script's own entry rule); state[i] = the script's current direction, used
    for the 'native' exit (exit when it turns against the trade)."""
    h, l, c = k["high"], k["low"], k["close"]
    n = len(c)
    sig = [0] * n
    if name in ("supertrend", "ut_bot", "ssl", "chandelier", "hull"):
        d = {"supertrend": lambda: supertrend(h, l, c)[0], "ut_bot": lambda: ut_bot(h, l, c)[0],
             "ssl": lambda: ssl(h, l, c)[0], "chandelier": lambda: chandelier(h, l, c)[0],
             "hull": lambda: hull(c)[0]}[name]()
        for i in range(1, n):
            if d[i] and d[i - 1] and d[i] != d[i - 1]:
                sig[i] = d[i]
        return sig, d
    if name == "squeeze":
        on, off, val = squeeze(h, l, c)
        st = [0] * n
        for i in range(1, n):
            if val[i] == val[i] and val[i - 1] == val[i - 1]:
                st[i] = 1 if val[i] > val[i - 1] else -1   # histogram colour change = exit
            if off[i] and on[i - 1] and val[i] == val[i]:     # first bar of squeeze release
                sig[i] = 1 if val[i] > 0 else -1
        return sig, st
    if name == "wavetrend":
        w1, w2 = wavetrend(h, l, c)
        st = [0] * n
        for i in range(4, n):
            st[i] = 1 if w1[i] > w2[i] else -1
            if w1[i - 1] <= w2[i - 1] and w1[i] > w2[i] and w1[i] < -53:
                sig[i] = 1
            elif w1[i - 1] >= w2[i - 1] and w1[i] < w2[i] and w1[i] > 53:
                sig[i] = -1
        return sig, st
    if name == "donchian":
        u, lo, ux, lx = donchian(h, l)
        st, s = [0] * n, 0
        for i in range(20, n):
            if c[i] > u[i]:
                sig[i] = 1
            elif c[i] < lo[i]:
                sig[i] = -1
            # turtle exit: long exits on a close below the 10-bar low (short: above 10-bar high)
            st[i] = -1 if c[i] < lx[i] else (1 if c[i] > ux[i] else 0)
        return sig, st
    raise ValueError(name)


NAMES = ["supertrend", "ut_bot", "squeeze", "ssl", "chandelier", "hull", "wavetrend", "donchian"]
