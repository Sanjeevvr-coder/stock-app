"""Nifty 100 scalping screener.

For each stock: average daily range, how often it rose 1% above the open,
average traded value, and a backtest of the rule
"enter at 9:30, target +1%, stop-loss -0.5%, exit at 3:00 if neither"
on 5-minute bars of the last ~60 trading days, net of Groww intraday charges
on a Rs 2 lakh position. Writes screener.json next to this file.

Run:  python screener.py
"""
import io, json, sys, datetime as dt, urllib.request
from pathlib import Path
import pandas as pd
import yfinance as yf

CAP = 200000
TP, SL = 0.01, 0.005
OUT = Path(__file__).with_name("screener.json")


def charges(bv, sv):
    br = lambda v: min(20, max(5, v * 0.001)) if v > 0 else 0
    brk = br(bv) + br(sv)
    exc, sebi = (bv + sv) * 0.0000297, (bv + sv) * 0.000001
    return brk + sv * 0.00025 + exc + sebi + bv * 0.00003 + 0.18 * (brk + exc + sebi)


def nifty100():
    req = urllib.request.Request(
        "https://www.niftyindices.com/IndexConstituent/ind_nifty100list.csv",
        headers={"User-Agent": "Mozilla/5.0"})
    df = pd.read_csv(io.BytesIO(urllib.request.urlopen(req, timeout=30).read()))
    return df[["Symbol", "Company Name", "Industry"]].values.tolist()


def daily_stats(d):
    d = d.dropna().tail(61)
    prev = d["Close"].shift(1)
    d = d.iloc[1:]
    prev = prev.iloc[1:]
    rng = ((d["High"] - d["Low"]) / prev * 100)
    up1 = (d["High"] >= d["Open"] * 1.01).mean() * 100
    tv = (d["Close"] * d["Volume"]).mean() / 1e7  # Rs crore
    return dict(rng=round(rng.mean(), 2), up1=round(up1), tv=round(tv),
                price=round(float(d["Close"].iloc[-1]), 2), days=len(d))


def backtest(m):
    m = m.dropna()
    res = []
    for day, g in m.groupby(m.index.date):
        g = g.between_time("09:15", "15:25")
        entry_bar = g.between_time("09:25", "09:25")
        if entry_bar.empty:
            continue
        e = float(entry_bar["Close"].iloc[0])
        q = int(CAP // e)
        if q < 1:
            continue
        tgt, sl = e * (1 + TP), e * (1 - SL)
        exit_p = None
        for _, b in g.between_time("09:30", "14:55").iterrows():
            hit_sl, hit_tg = b["Low"] <= sl, b["High"] >= tgt
            if hit_sl:            # both in one bar -> assume stop-loss first
                exit_p = sl; break
            if hit_tg:
                exit_p = tgt; break
        if exit_p is None:
            last = g.between_time("14:55", "14:55")
            exit_p = float(last["Close"].iloc[0]) if not last.empty else float(g["Close"].iloc[-1])
        net = (exit_p - e) * q - charges(e * q, exit_p * q)
        res.append(net)
    if not res:
        return None
    s = pd.Series(res)
    return dict(n=len(s), win=round((s > 0).mean() * 100), avg=round(s.mean()),
                tot=round(s.sum()), aw=round(s[s > 0].mean()) if (s > 0).any() else 0,
                al=round(s[s <= 0].mean()) if (s <= 0).any() else 0)


def main():
    lst = nifty100()
    syms = [s + ".NS" for s, _, _ in lst]
    print(f"{len(syms)} stocks: downloading daily data...", file=sys.stderr)
    D = yf.download(syms, period="6mo", interval="1d", group_by="ticker",
                    auto_adjust=False, progress=False, threads=True)
    print("downloading 5-minute data...", file=sys.stderr)
    M = yf.download(syms, period="60d", interval="5m", group_by="ticker",
                    auto_adjust=False, progress=False, threads=True)
    rows = []
    for (sym, name, ind), ys in zip(lst, syms):
        try:
            ds = daily_stats(D[ys])
            m = M[ys]
            if m.index.tz is not None:
                m = m.tz_convert("Asia/Kolkata")
            bt = backtest(m)
        except Exception as ex:  # missing data for a symbol
            print(f"skip {sym}: {ex}", file=sys.stderr)
            continue
        rows.append(dict(s=sym, n=name, i=ind, **ds, bt=bt))
    if sum(1 for r in rows if r["bt"]) < 80:
        print(f"only {len(rows)} usable rows: keeping the old data", file=sys.stderr)
        sys.exit(1)
    out = dict(asof=dt.date.today().isoformat(), tp=TP * 100, sl=SL * 100, cap=CAP, rows=rows)
    data = json.dumps(out, ensure_ascii=False)
    OUT.write_text(data, encoding="utf-8")
    print(f"wrote {len(rows)} rows to {OUT}", file=sys.stderr)
    build(data)


def build(data):
    """Put the data into the page template: index-build.html and mobile/index.html."""
    tpl = OUT.with_name("scalping-helper.html")
    if tpl.exists():
        html = tpl.read_text(encoding="utf-8")
        assert html.count("__SDATA__") == 1, "template placeholder missing"
        page = html.replace("__SDATA__", data.replace("</", "<\\/"))
        OUT.with_name("index-build.html").write_text(page, encoding="utf-8")
        print("built index-build.html", file=sys.stderr)
        mob = OUT.with_name("mobile")
        if mob.is_dir():
            pwa = ('<link rel="manifest" href="manifest.webmanifest">\n'
                   '<meta name="theme-color" content="#121212">\n'
                   '<meta name="mobile-web-app-capable" content="yes">\n'
                   '<meta name="apple-mobile-web-app-capable" content="yes">\n'
                   '<meta name="apple-mobile-web-app-status-bar-style" content="black">\n'
                   '<meta name="apple-mobile-web-app-title" content="Stock App">\n'
                   '<link rel="apple-touch-icon" href="apple-touch-icon.png">\n'
                   '<link rel="icon" type="image/png" href="icon-192.png">')
            assert page.count("<!--PWA-->") == 1, "PWA marker missing"
            (mob / "index.html").write_text(page.replace("<!--PWA-->", pwa), encoding="utf-8")
            print("built mobile/index.html", file=sys.stderr)


if __name__ == "__main__":
    if "--build-only" in sys.argv:   # rebuild pages from the saved screener.json
        build(OUT.read_text(encoding="utf-8"))
    else:
        main()
