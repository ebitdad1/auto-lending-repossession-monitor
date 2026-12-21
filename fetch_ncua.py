"""Pull credit union auto loan data from NCUA 5300 Call Report quarterly files (ncua.gov).

Downloads the quarterly zip for the last N quarters (+1 for year-to-date math), reads the
vehicle-loan accounts for every federally insured credit union, and writes a summary JSON
for the dashboard. Dollar amounts in the files are whole dollars.

Accounts used (5300 Call Report):
  385 / 370      new / used vehicle loans outstanding (FS220A)
  958 / 968      number of new / used vehicle loans
  020C1/2        delinquent 30-59 days     021C1/2  60-179 days
  022C1/2        180-359 days              023C1/2  360+ days          (FS220I)
  550C1/2        YTD charge-offs           551C1/2  YTD recoveries     (FS220I)
  IN0002         indirect (dealer-originated) new + used vehicle loans  (FS220P)
  AS0024         consumer vehicle foreclosed and repossessed assets     (FS220P)
  523 / 524      average rate, new / used vehicle loans                 (FS220)
  010            total assets                                           (FS220)
Federally insured credit unions only (CU_TYPE 1 federal, 2 federally insured state), matching NCUA's published totals.

Usage: python fetch_ncua.py data/ncua_summary.json [--since 2011-03] [--cache data/ncua] [--hist data/hist/cu]
"""
import csv, io, json, os, re, sys, time, zipfile, datetime, argparse, urllib.request
from collections import defaultdict

BASE = "https://ncua.gov/files/publications/analysis/call-report-data-{y}-{m:02d}.zip"
INDEX = "https://ncua.gov/analysis/credit-union-corporate-call-report-data/quarterly-data"

def file_index():
    """Quarter ("2013-12") -> zip URL, read from NCUA's quarterly-data page (older files use other names)."""
    html = get(INDEX).decode("utf-8", "replace"); out = {}
    for href in re.findall(r'href="([^"]+\.zip)"', html, re.I):
        m = re.search(r"(\d{4})-?(\d{2})\.zip$", href, re.I)
        if m and m.group(2) in ("03", "06", "09", "12"):
            out[f"{m.group(1)}-{m.group(2)}"] = href if href.startswith("http") else "https://ncua.gov" + href
    return out
WANT = {"FS220": ["ACCT_010", "ACCT_523", "ACCT_524", "ACCT_968"], "FS220A": ["ACCT_370", "ACCT_385"],
        "FS220B": ["ACCT_958"],
        "FS220I": ["ACCT_020C1", "ACCT_020C2", "ACCT_021C1", "ACCT_021C2", "ACCT_022C1", "ACCT_022C2",
                   "ACCT_023C1", "ACCT_023C2", "ACCT_550C1", "ACCT_550C2", "ACCT_551C1", "ACCT_551C2"],
        "FS220P": ["ACCT_IN0002", "ACCT_AS0024"]}

def get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "auto-abs-monitor"}), timeout=300) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            if i == tries - 1: raise
        except Exception:
            if i == tries - 1: raise
        time.sleep(5 * (i + 1))

def quarters_back(n):
    d = datetime.date.today(); y, q = d.year, (d.month - 1) // 3
    if q == 0: y, q = y - 1, 4
    out = []
    for _ in range(n + 3):
        out.append((y, q * 3)); q -= 1
        if q == 0: y, q = y - 1, 4
    return out

def num(x):
    try: return float(x)
    except (TypeError, ValueError): return 0.0

def read_quarter(raw):
    zf = zipfile.ZipFile(io.BytesIO(raw)); names = {n.upper(): n for n in zf.namelist()}
    cu = defaultdict(dict)
    with zf.open(names["FOICU.TXT"]) as fh:
        for r in csv.DictReader(io.TextIOWrapper(fh, "latin-1")):
            r = {k.strip().strip('"').upper(): v for k, v in r.items() if k}
            if (r.get("CU_TYPE") or "").strip() not in ("1", "2"): continue  # 3 = privately insured state CU, not in NCUA totals
            cu[r["CU_NUMBER"]].update(name=r.get("CU_NAME", "").strip(), st=r.get("STATE", "").strip(), city=r.get("CITY", "").strip())
    wanted = {a for accts in WANT.values() for a in accts}
    for uname, n in names.items():  # older files arrange accounts in other tables, so look in every FS220* table
        if not (uname.startswith("FS220") and uname.endswith(".TXT")): continue
        with zf.open(n) as fh:
            head = [h.strip().strip('"').upper() for h in fh.readline().decode("latin-1").split(",")]
        have = [a for a in head if a in wanted]
        if not have: continue
        with zf.open(n) as fh:
            for r in csv.DictReader(io.TextIOWrapper(fh, "latin-1")):
                r = {k.strip().strip('"').upper(): v for k, v in r.items() if k}
                if r.get("CU_NUMBER") not in cu: continue
                d = cu[r["CU_NUMBER"]]
                for a in have: d[a] = num(r.get(a))
    return cu

def _r(x, n=5): return None if x is None else float(f"{x:.{n}g}")

UPPER = {"FCU", "CU", "FSB", "USA", "II", "III", "SECU", "TTCU", "AFCU", "ECU", "PCU", "TCU", "CEFCU", "NASA", "USAA", "GECU", "BCU",
         "DFCU", "SAFE", "VA", "IBM", "ESL", "OSU", "MSU", "LGE", "VACU", "UFCU", "TDECU", "IH", "SRP", "AT&T", "APCI", "CCU"}
def title(name):
    out = []
    for w in name.split():
        u = w.upper()
        out.append(u if u in UPPER else ("of" if u == "OF" else "and" if u == "AND" else "-".join(x[:1].upper() + x[1:].lower() for x in w.split("-"))))
    return " ".join(out)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--quarters", type=int, default=8)
    ap.add_argument("--since", default="2011-03"); ap.add_argument("--cache", default="data/ncua")
    ap.add_argument("--hist", default=None, help="folder for one long-history file per credit union")
    a = ap.parse_args(); os.makedirs(a.cache, exist_ok=True)
    idx = file_index()
    want = sorted(k for k in idx if k >= a.since)
    recent = set(want[-3:])  # newest files may still be revised
    data = {}
    for key in want:
        path = os.path.join(a.cache, key + ".json")
        if os.path.exists(path) and key not in recent:
            data[key] = json.load(open(path)); continue
        raw = get(idx[key])
        if raw is None: print(key, "missing"); continue
        cu = read_quarter(raw); json.dump(cu, open(path, "w")); data[key] = cu
        print(key, len(cu), "credit unions", flush=True)
    keys = sorted(data)
    show = keys[-a.quarters:]

    def qlabel(k): y, m = k.split("-"); return f"{y}-Q{int(m)//3}"
    def prev_ytd(k):  # YTD figures reset each January
        y, m = k.split("-")
        if m == "03": return None
        return data.get(f"{y}-{int(m)-3:02d}")
    def has(cu, acct): return any(acct in d for d in list(cu.values())[:50])

    trend = []; per_cu = defaultdict(dict)
    for k in keys:
        cu = data[k]; P = prev_ytd(k); t = defaultdict(float)
        dq_ok = has(cu, "ACCT_020C1"); co_ok = has(cu, "ACCT_550C1") and (k.endswith("-03") or (P is not None and has(P, "ACCT_550C1")))
        ind_ok = has(cu, "ACCT_IN0002"); repo_ok = has(cu, "ACCT_AS0024")
        for n, d in cu.items():
            bal = d.get("ACCT_385", 0) + d.get("ACCT_370", 0)
            if bal <= 0: continue
            dq30 = d.get("ACCT_020C1", 0) + d.get("ACCT_020C2", 0)
            dq60 = sum(d.get(f"ACCT_0{b}C{s}", 0) for b in (21, 22, 23) for s in (1, 2))
            co = d.get("ACCT_550C1", 0) + d.get("ACCT_550C2", 0); rec = d.get("ACCT_551C1", 0) + d.get("ACCT_551C2", 0)
            if P is not None:
                p = P.get(n, {}); co -= p.get("ACCT_550C1", 0) + p.get("ACCT_550C2", 0); rec -= p.get("ACCT_551C1", 0) + p.get("ACCT_551C2", 0)
            t["n"] += 1; t["bal"] += bal; t["new"] += d.get("ACCT_385", 0); t["used"] += d.get("ACCT_370", 0)
            t["cnt"] += d.get("ACCT_958", 0) + d.get("ACCT_968", 0); t["dq30"] += dq30; t["dq60"] += dq60
            t["co"] += co; t["rec"] += rec; t["indirect"] += d.get("ACCT_IN0002", 0); t["repo"] += d.get("ACCT_AS0024", 0)
            per_cu[n][k] = dict(bal=bal, new=d.get("ACCT_385", 0), dq30=dq30 if dq_ok else None, dq60=dq60 if dq_ok else None,
                                co=co if co_ok else None, rec=rec if co_ok else None,
                                indirect=d.get("ACCT_IN0002", 0) if ind_ok else None, repo=d.get("ACCT_AS0024", 0) if repo_ok else None,
                                assets=d.get("ACCT_010", 0), rate_used=d.get("ACCT_524", 0), name=d.get("name", ""), st=d.get("st", ""))
        b = t["bal"]
        trend.append(dict(q=qlabel(k), cus=int(t["n"]), bal=b, new=t["new"], used=t["used"], loans=int(t["cnt"]),
                          dq30=t["dq30"] / b if dq_ok else None, dq60=t["dq60"] / b if dq_ok else None,
                          gco=t["co"] * 4 / b if co_ok else None, nco=(t["co"] - t["rec"]) * 4 / b if co_ok else None,
                          recovery=t["rec"] / t["co"] if co_ok and t["co"] else None,
                          indirect=t["indirect"] / b if ind_ok else None, repo_assets=t["repo"] if repo_ok else None))
    long = trend; trend = [x for x in long if x["q"] in {qlabel(k) for k in show}]
    last, yago = show[-1], show[-5] if len(show) >= 5 else show[0]
    rows = []
    if a.hist: os.makedirs(a.hist, exist_ok=True)
    for n, per in per_cu.items():
        r = per.get(last)
        if not r or r["bal"] < 1_000_000: continue
        p = per.get(yago); b = r["bal"]
        rows.append(dict(id=n, name=title(r["name"]), st=r["st"], bal=_r(b), yoy=_r(b / p["bal"] - 1) if p and p["bal"] else None,
                         new_share=_r(r["new"] / b), dq30=_r(r["dq30"] / b) if r["dq30"] is not None else None,
                         dq60=_r(r["dq60"] / b) if r["dq60"] is not None else None,
                         nco=_r((r["co"] - r["rec"]) * 4 / b) if r["co"] is not None else None,
                         indirect=_r(r["indirect"] / b) if r["indirect"] is not None else None,
                         repo=_r(r["repo"]) if r["repo"] is not None else None, share=_r(b / r["assets"]) if r["assets"] else None,
                         rate_used=_r(r["rate_used"]), spark=[_r(per[k]["bal"], 4) if k in per else None for k in show]))
        if a.hist:  # long history for this credit union, loaded by the page only when someone picks it
            h = {"name": rows[-1]["name"], "q": [qlabel(k) for k in keys], "bal": [], "used": [], "dq30": [], "dq60": [], "nco": []}
            for k in keys:
                x = per.get(k); bb = x["bal"] if x else 0
                h["bal"].append(_r(bb) if bb else None); h["used"].append(_r((bb - x["new"]) / bb, 3) if bb else None)
                h["dq30"].append(_r(x["dq30"] / bb, 4) if bb and x["dq30"] is not None else None)
                h["dq60"].append(_r(x["dq60"] / bb, 4) if bb and x["dq60"] is not None else None)
                h["nco"].append(_r((x["co"] - x["rec"]) * 4 / bb, 4) if bb and x["co"] is not None else None)
            json.dump(h, open(os.path.join(a.hist, f"{n}.json"), "w"), separators=(",", ":"))
    rows.sort(key=lambda x: -x["bal"])
    for i, x in enumerate(rows):
        if i >= 50: x["spark"] = None
    top10 = sum(r["bal"] for r in rows[:10]) / sum(r["bal"] for r in rows)
    out = dict(source=INDEX, quarters=[qlabel(k) for k in show], latest=qlabel(last), yago=qlabel(yago), trend=trend, long=long,
               rows=rows, top10_share=top10, fetched=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"))
    json.dump(out, open(a.out, "w"), separators=(",", ":"))
    for L in (long[0], long[-1]):
        print(f"{L['q']}: {L['cus']} CUs, vehicle loans ${L['bal']/1e9:.1f}B (new ${L['new']/1e9:.1f}B, used ${L['used']/1e9:.1f}B), "
              f"60+ {L['dq60'] and round(L['dq60']*100,2)}%, NCO {L['nco'] and round(L['nco']*100,2)}%, rows {len(rows)}")

if __name__ == "__main__":
    main()
