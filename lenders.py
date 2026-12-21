"""Summaries of bank (FDIC Call Report) and credit union (NCUA 5300) auto lending for the dashboard."""
import json, os
from collections import defaultdict

def _q(rep):  # "20260930" -> "2026-Q3"
    return f"{rep[:4]}-Q{(int(rep[4:6]) - 1) // 3 + 1}"

UPPER = {"NA", "N.A.", "FSB", "SSB", "USA", "TD", "BMO", "PNC", "USAA", "FCU", "CU", "II", "III", "BNC", "ACNB", "CNB",
         "FNB", "UMB", "BOK", "BMW", "BNY", "UBS", "RBC", "KS", "PR", "NE", "SB", "NB", "LLC", "MUFG", "HSBC", "CIBC", "PCU", "TCU", "ECU", "SECU", "CEFCU", "TTCU"}
SPECIAL = {"JPMORGAN": "JPMorgan", "BANCORPSOUTH": "BancorpSouth", "ASSN": "Association", "NATL": "National",
           "OF": "of", "AND": "and", "THE": "the", "AT": "at", "IN": "in"}
def _title(name):
    out = []
    for i, w in enumerate((name or "").split()):
        u = w.upper()
        if u in UPPER: out.append(u)
        elif u in SPECIAL: out.append(SPECIAL[u] if i or u not in ("THE",) else "The")
        else: out.append("-".join(x[:1].upper() + x[1:].lower() for x in w.split("-")))
    return " ".join(out)

def _r(x, n=5):
    return None if x is None else float(f"{x:.{n}g}")

def summarize_fdic(path):
    if not os.path.exists(path): return None
    d = json.load(open(path)); qs = d["quarters"]
    tot = defaultdict(lambda: defaultdict(float)); by = defaultdict(dict)
    for r in d["rows"]:
        q = r["REPDTE"]; by[r["CERT"]][q] = r
        t = tot[q]; t["n"] += 1
        for k in ("LNAUTO", "P3AUTO", "P9AUTO", "NAAUTO", "DRAUTOQ", "CRAUTOQ"): t[k] += r.get(k) or 0
    trend = []
    for q in qs:
        t = tot[q]; b = t["LNAUTO"]
        trend.append(dict(q=_q(q), banks=int(t["n"]), bal=b * 1000, p30=t["P3AUTO"] / b, p90=t["P9AUTO"] / b,
                          nonaccrual=t["NAAUTO"] / b, pd_all=(t["P3AUTO"] + t["P9AUTO"] + t["NAAUTO"]) / b,
                          gco=t["DRAUTOQ"] * 4 / b, nco=(t["DRAUTOQ"] - t["CRAUTOQ"]) * 4 / b,
                          recovery=t["CRAUTOQ"] / t["DRAUTOQ"] if t["DRAUTOQ"] else None))
    last, yago = qs[-1], qs[-5] if len(qs) >= 5 else qs[0]
    rows = []
    for cert, per in by.items():
        r = per.get(last)
        if not r or (r.get("LNAUTO") or 0) < 1000: continue  # $1M+ auto book (99.9% of balances)
        b = r["LNAUTO"]; p = per.get(yago)
        rows.append(dict(cert=cert, name=_title(r["NAME"]), st=(r.get("STNAME") or "").title(), city=(r.get("CITY") or "").title(),
                         bal=b * 1000, yoy=(b / p["LNAUTO"] - 1) if p and p.get("LNAUTO") else None,
                         p30=(r.get("P3AUTO") or 0) / b, p90=(r.get("P9AUTO") or 0) / b, nonaccrual=(r.get("NAAUTO") or 0) / b,
                         nco=((r.get("DRAUTOQ") or 0) - (r.get("CRAUTOQ") or 0)) * 4 / b,
                         share=b / r["ASSET"] if r.get("ASSET") else None,
                         spark=[(per[q]["LNAUTO"] * 1000 if q in per and per[q].get("LNAUTO") else None) for q in qs]))
    rows.sort(key=lambda x: -x["bal"])
    for i, x in enumerate(rows):
        for k in ("bal", "yoy", "p30", "p90", "nonaccrual", "nco", "share"): x[k] = _r(x[k])
        x["spark"] = [_r(v, 4) for v in x["spark"]] if i < 50 else None
    top10 = sum(r["bal"] for r in rows[:10]) / sum(r["bal"] for r in rows)
    return dict(quarters=[_q(q) for q in qs], latest=_q(last), yago=_q(yago), trend=trend, rows=rows, top10_share=top10,
                fetched=d.get("fetched"))

def summarize_ncua(path):
    if not os.path.exists(path): return None
    return json.load(open(path))  # already summarized by fetch_ncua.py
