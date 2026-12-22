"""Summarize equipment and truck securitization servicer reports (from fetch_equipment.py) for the page."""
import json, re
from collections import defaultdict

ORDER = ["John Deere (JDOT)", "CNH Industrial Capital (CNH)", "Daimler Truck (DTRT)"]
SEGMENT = {"John Deere (JDOT)": "Farm & construction", "CNH Industrial Capital (CNH)": "Farm & construction",
           "Daimler Truck (DTRT)": "Heavy trucks"}

def _dq(r, buckets):
    vals = [r.get(b) for b in buckets]
    return None if any(v is None for v in vals) else sum(vals)

def summarize(path):
    try: rows = json.load(open(path))["rows"]
    except Exception: return None
    # one report per trust and month (an amended 10-D replaces the earlier one)
    by = {}
    for r in rows.values():
        if r.get("failed") or not r.get("ym") or not r.get("end_bal"): continue
        k = (r["trust"].upper().replace("TRUCK RETAIL", "TRUCKS RETAIL"), r["ym"])
        if k not in by or r["filed"] > by[k]["filed"]: by[k] = r
    rows = list(by.values())
    # a trust with no 10-D for a month in the middle of its life (filed late, never filed, or unreadable): carry its
    # prior month's balances forward so issuer totals don't dip; its losses for that month are left out
    def nxt(ym): y, m = map(int, ym.split("-")); return f"{y + m // 12}-{m % 12 + 1:02d}"
    have = defaultdict(dict)
    for r in rows: have[r["trust"].upper()][r["ym"]] = r
    for tk, mm in have.items():
        ms_ = sorted(mm); m = ms_[0]
        while m < ms_[-1]:
            n_ = nxt(m)
            if n_ not in mm:
                f = dict(mm[m], ym=n_, filled=True, net_loss=None, nl_rate_ann=None, repo_new_bal=None)
                mm[n_] = f; rows.append(f)
            m = n_
    months = sorted({r["ym"] for r in rows})
    groups = defaultdict(lambda: defaultdict(list))
    for r in rows:
        groups[r["shelf"]][r["ym"]].append(r); groups["All"][r["ym"]].append(r)
        groups[SEGMENT[r["shelf"]]][r["ym"]].append(r)

    def month_stats(rs):
        bal = sum(r["end_bal"] for r in rs)
        o = dict(bal=bal, trusts=len(rs), n=sum(r.get("n") or 0 for r in rs) or None)
        # delinquency: only reports that give principal amounts by bucket (Deere before 2017 reported scheduled payments only)
        d = [r for r in rs if r.get("d61") is not None]
        db = sum(r["end_bal"] for r in d)
        d3 = [r for r in d if r.get("d31") is not None]
        if d3 and sum(r["end_bal"] for r in d3) > 0.5 * bal:
            o["dq31"] = sum(sum(r.get(k) or 0 for k in ("d31", "d61", "d91", "d121", "d151", "d181")) for r in d3) / sum(r["end_bal"] for r in d3)
        if db > 0.5 * bal:
            o["dq61"] = sum(sum(r.get(k) or 0 for k in ("d61", "d91", "d121", "d151", "d181")) for r in d) / db
            d91 = [r for r in d if r.get("d91") is not None and not r.get("short")]
            o["dq91"] = sum(sum(r.get(k) or 0 for k in ("d91", "d121", "d151", "d181")) for r in d91) / max(1, sum(r["end_bal"] for r in d91))
            d181 = [r for r in d if r.get("d181") is not None and not r.get("short")]
            if d181: o["dq181_amt"] = sum(r["d181"] for r in d181)
        # net losses, annualized on beginning balance (Deere, CNH); Daimler reports its own annualized rate
        nl = [r for r in rs if r.get("net_loss") is not None and r.get("beg_bal")]
        if nl and sum(r["beg_bal"] for r in nl) > 0.5 * bal:
            o["net_loss_amt"] = sum(r["net_loss"] for r in nl)
            o["net_loss"] = o["net_loss_amt"] * 12 / sum(r["beg_bal"] for r in nl)
        else:
            dl = [r for r in rs if r.get("nl_rate_ann") is not None]
            if dl and sum(r["end_bal"] for r in dl) > 0.5 * bal:
                o["net_loss"] = sum(r["nl_rate_ann"] * r["end_bal"] for r in dl) / sum(r["end_bal"] for r in dl)
        inv = [r for r in rs if r.get("repo_inv") is not None]
        if inv: o["repo_inv"] = sum(r["repo_inv"] for r in inv); o["repo_inv_pct"] = o["repo_inv"] / sum(r["end_bal"] for r in inv)
        rp = [r for r in rs if r.get("repo_new_bal") is not None]
        if rp: o["repo_chg"] = sum(r["repo_new_bal"] for r in rp)
        return o

    # drop a trailing month whose reports aren't all in yet
    def complete(g):
        ms = sorted(g)
        while len(ms) >= 2 and len(g[ms[-1]]) < 0.6 * len(g[ms[-2]]): ms.pop()
        return ms
    out_series = {}; latest = {}
    for name, g in groups.items():
        ms = complete(g); latest[name] = ms[-1] if ms else None
        # leave a month blank for an issuer when one of its active trusts has no readable report that month
        keepm = ms
        if name in ORDER:
            span = {}
            for m in ms:
                for r in g[m]: tk = r["trust"].upper(); a, b = span.get(tk, (m, m)); span[tk] = (min(a, m), max(b, m))
            keepm = [m for m in ms if all(not (a < m < b) or any(r["trust"].upper() == tk for r in g[m]) for tk, (a, b) in span.items())]
        out_series[name] = {m: month_stats(g[m]) for m in keepm}
    allm = [m for m in months if m <= (latest["All"] or "")]
    allm = allm[next((i for i, m in enumerate(allm) if len(groups["All"][m]) >= 5), 0):]

    def series(name, key):
        s = out_series.get(name, {}); return [s.get(m, {}).get(key) if m in s else None for m in allm]
    keys = ["bal", "trusts", "dq31", "dq61", "dq91", "net_loss", "repo_inv", "repo_inv_pct", "repo_chg", "dq181_amt"]
    seriesmap = {name: {k: series(name, k) for k in keys} for name in ["All"] + ORDER + ["Farm & construction", "Heavy trucks"] if name in out_series}

    # trusts in their latest report
    last_by_trust = {}
    for r in rows:
        if r["trust"] not in last_by_trust or r["ym"] > last_by_trust[r["trust"]]["ym"]: last_by_trust[r["trust"]] = r
    cutoff = allm[-3] if len(allm) >= 3 else allm[0]
    trusts = []
    for t, r in last_by_trust.items():
        if r["ym"] < cutoff: continue
        dq61 = _dq(r, ["d61", "d91"]); dq61 = None if dq61 is None else (dq61 + sum(r.get(k) or 0 for k in ("d121", "d151", "d181"))) / r["end_bal"]
        nl = r["net_loss"] * 12 / r["beg_bal"] if r.get("net_loss") is not None and r.get("beg_bal") else r.get("nl_rate_ann")
        trusts.append(dict(trust=re.sub(r"\s+", " ", t.strip()), shelf=r["shelf"], ym=r["ym"], bal=r["end_bal"], n=r.get("n"), dq61=dq61,
                           d181=r.get("d181"), net_loss=nl, repo_inv=r.get("repo_inv"), cik=r["cik"], acc=r["acc"]))
    trusts.sort(key=lambda x: -x["bal"])
    shelves = []
    for name in ORDER:
        s = out_series.get(name)
        if not s: continue
        lm = latest[name]; L = s[lm]
        shelves.append(dict(name=name, segment=SEGMENT[name], ym=lm, first=min(s), **L))
    return dict(months=allm, latest=latest["All"], series=seriesmap, shelves=shelves, trusts=trusts)

if __name__ == "__main__":
    import sys
    d = summarize(sys.argv[1])
    print(d["months"][0], "→", d["latest"], len(d["trusts"]), "trusts")
    for s in d["shelves"]: print(s)
