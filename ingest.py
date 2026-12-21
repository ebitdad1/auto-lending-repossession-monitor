"""Download ABS-EE auto loan filings from SEC EDGAR and aggregate the loan-level data.

For each filing: stream the EX-102 XML out of the filing's .zip, parse each <assets>
record, and write one compact JSON of aggregates to data/agg/<accession>.json.
Repossessed loans are kept at loan level (id, state, make, model year, balance) so
new repossessions can be found month over month.

Usage: python ingest.py data/filings.csv data/agg [--since 2025-12-01] [--workers 3]
"""
import csv, json, os, re, sys, time, zipfile, io, argparse, threading, random
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import urllib.request

UA = os.environ.get("SEC_USER_AGENT", "")
FIELD = re.compile(r"<(\w+)>([^<]*)</\1>")
_lock = threading.Lock(); _last = [0.0]

def get(url, tries=5):
    for i in range(tries):
        with _lock:  # stay well under SEC's 10 requests/second
            wait = 0.15 - (time.time() - _last[0])
            if wait > 0: time.sleep(wait)
            _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(2 * (i + 1) + random.random())

def num(x):
    try: return float(x)
    except (TypeError, ValueError): return 0.0

FICO_BANDS = [(0, "No score"), (1, "<500"), (500, "500-549"), (550, "550-599"), (600, "600-649"),
              (650, "650-699"), (700, "700-749"), (750, "750+")]
def fico_band(s):
    if s <= 0: return "No score"
    lab = "<500"
    for lo, l in FICO_BANDS[1:]:
        if s >= lo: lab = l
    return lab

def records(zf, name):
    buf = ""
    with zf.open(name) as fh:
        stream = io.TextIOWrapper(fh, encoding="utf-8", errors="replace")
        while True:
            chunk = stream.read(1 << 23)
            if not chunk: break
            buf += chunk
            parts = buf.split("</assets>")
            buf = parts.pop()
            for p in parts:
                yield dict(FIELD.findall(p))

def blank(): return defaultdict(float)

def aggregate(zf, name):
    T = blank(); fico = defaultdict(blank); state = defaultdict(blank); make = defaultdict(blank)
    repo = []; recl = []; col = []; meta = {}; zb = defaultdict(int); vint = defaultdict(blank)
    for d in records(zf, name):
        if "assetNumber" not in d: continue
        if not meta:
            meta = dict(period_end=d.get("reportingPeriodEndingDate"), originator=d.get("originatorName"),
                        servicer=d.get("primaryLoanServicerName"), asset_type=d.get("assetTypeNumber"))
        T["records"] += 1
        beg = num(d.get("reportingPeriodBeginningLoanBalanceAmount")); end = num(d.get("reportingPeriodActualEndBalanceAmount"))
        co = num(d.get("chargedoffPrincipalAmount")); rec = num(d.get("recoveredAmount")); proc = num(d.get("repossessedProceedsAmount"))
        dq = int(num(d.get("currentDelinquencyStatus"))); score = int(num(d.get("obligorCreditScore")))
        if "commercial" in (d.get("obligorCreditScoreType") or "").lower() or not 300 <= score <= 900:
            if "commercial" in (d.get("obligorCreditScoreType") or "").lower(): T["n_commercial"] += 1
            score = 0  # business borrowers / non-consumer scales are not comparable
        st = (d.get("obligorGeographicLocation") or "NA").strip().upper()[:2]
        mk = (d.get("vehicleManufacturerName") or "Unknown").strip().title()
        zcode = d.get("zeroBalanceCode"); rflag = d.get("repossessedIndicator", "").lower() == "true"
        orig = num(d.get("originalLoanAmount")); band = fico_band(score)
        T["beg_bal"] += beg; T["gross_co"] += co; T["recoveries"] += max(rec, proc); T["proceeds"] += proc
        if proc > 0: T["n_sold"] += 1
        if rec or proc: recl.append([d["assetNumber"], round(max(rec, proc), 2), round(proc, 2)])
        if co > 0: T["n_co"] += 1
        if co: col.append([d["assetNumber"], round(co, 2)])
        if zcode: zb[zcode] += 1
        active = end > 0 and not zcode
        F = fico[band]; F["co"] += co; F["beg_bal"] += beg
        S = state[st]; S["co"] += co; S["n_co"] += co > 0
        M = make[mk]; M["n_co"] += co > 0
        if rflag:
            T["n_repo_flag"] += 1
            repo.append([d["assetNumber"], st, mk, d.get("vehicleModelYear"), round(beg, 2), round(proc, 2), score])
        if not active: continue
        T["n"] += 1; T["end_bal"] += end
        if d.get("reportingPeriodModificationIndicator", "").lower() == "true": T["n_mod"] += 1
        for k, lim in (("dq30", 31), ("dq60", 61), ("dq90", 91), ("dq120", 121)):  # servicer-report convention: 31+ days
            if dq >= lim: T[k + "_bal"] += end; T[k + "_n"] += 1
        if score > 0: T["fico_w"] += score * end; T["fico_bal"] += end
        rate = num(d.get("originalInterestRatePercentage")); rate = rate * 100 if rate < 1 else rate
        T["rate_w"] += rate * end; T["term_w"] += num(d.get("originalLoanTerm")) * end; T["orig_amt"] += orig
        vv = num(d.get("vehicleValueAmount"))
        if vv > 0 and orig > 0: T["ltv_w"] += min(orig / vv, 3) * end; T["ltv_bal"] += end
        pti = num(d.get("paymentToIncomePercentage")); pti = pti * 100 if pti < 1 else pti
        if 0 < pti < 100: T["pti_w"] += pti * end; T["pti_bal"] += end
        if d.get("vehicleNewUsedCode") == "1": T["new_bal"] += end
        F["n"] += 1; F["bal"] += end; F["dq60_bal"] += end if dq >= 61 else 0; F["dq30_bal"] += end if dq >= 31 else 0
        S["n"] += 1; S["bal"] += end; S["dq30_n"] += dq >= 31; S["dq60_n"] += dq >= 61
        M["n"] += 1; M["dq60_n"] += dq >= 61
        od = d.get("originationDate", "")[-4:]
        if od.isdigit(): V = vint[od]; V["n"] += 1; V["bal"] += end; V["dq60_bal"] += end if dq >= 61 else 0
    out = dict(meta=meta, totals=T, zero_balance=zb, fico=fico, state=state, make=make, vintage=vint, repo=repo, rec=recl, co=col)
    return json.loads(json.dumps(out))


TERM = {"1": "payoff", "2": "return", "3": "repo", "4": "repurchase", "98": "other"}  # Schedule AL Item 4(k)(1)

def aggregate_lease(zf, name):
    """Auto lease trusts (Schedule AL Item 4). Codes from the SEC's eis_ABS_AutoLeaseAssetData.xsd:
    terminationIndicator 1 payoff, 2 return, 3 repossession, 4 repurchase, 98 other;
    zeroBalanceCode 1 terminated, 2 repurchased/replaced, 3 charged-off."""
    T = blank(); meta = {}; state = defaultdict(blank); make = defaultdict(blank); events = []
    for d in records(zf, name):
        if "assetNumber" not in d: continue
        if not meta:
            meta = dict(period_end=d.get("reportingPeriodEndDate"), originator=d.get("originatorName"),
                        servicer=d.get("primaryLeaseServicerName"), kind="autolease")
        T["records"] += 1
        beg = num(d.get("reportingPeriodSecuritizationValueAmount")); end = num(d.get("reportingPeriodEndActualSecuritizationAmount"))
        dq = int(num(d.get("currentDelinquencyStatus"))); score = int(num(d.get("lesseeCreditScore")))
        st = (d.get("lesseeGeographicLocation") or "NA").strip().upper()[:2]
        mk = (d.get("vehicleManufacturerName") or "Unknown").strip().title()
        term = TERM.get((d.get("terminationIndicator") or "").strip()); zb = (d.get("zeroBalanceCode") or "").strip()
        if zb == "99": zb = ""  # 99 = "unavailable" (BMW uses it on every active lease)
        co = num(d.get("chargedOffAmount")); proc = num(d.get("liquidationProceedsAmount")); fee = num(d.get("excessFeeAmount"))
        base = num(d.get("baseResidualValue")); contract = num(d.get("contractResidualValue"))
        T["beg_val"] += beg
        if term or zb or co or proc:
            events.append([d["assetNumber"], term or "", zb or "", round(proc, 2), round(base, 2), round(contract, 2),
                           round(co, 2), round(fee, 2), st, mk, d.get("vehicleModelYear"), round(beg, 2)])
        active = end > 0 and not zb and not term
        if not active: continue
        T["n"] += 1; T["end_val"] += end; T["base_res"] += base; T["acq"] += num(d.get("acquisitionCost"))
        for k, lim in (("dq30", 31), ("dq60", 61), ("dq90", 91)):
            if dq >= lim: T[k + "_val"] += end; T[k + "_n"] += 1
        if 300 <= score <= 900: T["fico_w"] += score * end; T["fico_bal"] += end
        T["term_w"] += num(d.get("originalLeaseTermNumber")) * end
        if d.get("vehicleNewUsedCode") == "1": T["new_val"] += end
        S = state[st]; S["n"] += 1; S["dq60_n"] += dq >= 61
        M = make[mk]; M["n"] += 1
    return json.loads(json.dumps(dict(meta=meta, totals=T, state=state, make=make, events=events)))

def xml_member(zf):
    names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
    for n in names:
        with zf.open(n) as fh:
            head = fh.read(400).decode("utf-8", "replace")
        if "absee/autoloan/assetdata" in head: return n, "autoloan"
        if "absee/autolease" in head: return n, "autolease"
    return None, None

def process(row, outdir):
    out = os.path.join(outdir, row["acc"] + ".json")
    if os.path.exists(out): return row["acc"], "cached"
    d = os.path.dirname(row["path"]); url = f"https://www.sec.gov/Archives/{d}/{row['acc'].replace('-', '')}/{row['acc']}.zip"
    try:
        zf = zipfile.ZipFile(io.BytesIO(get(url, tries=2)))
    except Exception:
        # some filings have no .zip: fetch the XML exhibits from the filing folder instead
        base = url.rsplit("/", 1)[0]
        mem = io.BytesIO()
        try:
            items = json.loads(get(base + "/index.json"))["directory"]["item"]
            with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as w:
                for it in items:
                    if it["name"].lower().endswith(".xml"): w.writestr(it["name"], get(base + "/" + it["name"], tries=2))
        except Exception:
            # last resort: the full submission .txt holds every document between <XML> tags
            txt = get(f"https://www.sec.gov/Archives/{d}/{row['acc']}.txt").decode("utf-8", "replace")
            mem = io.BytesIO()
            with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as w:
                for i, m in enumerate(re.finditer(r"<XML>\s*(.*?)\s*</XML>", txt, re.S)):
                    w.writestr(f"doc{i}.xml", m.group(1))
        zf = zipfile.ZipFile(mem)
    name, kind = xml_member(zf)
    if kind == "autolease":
        res = aggregate_lease(zf, name); res["filing"] = row
        tmp = out + ".tmp"; json.dump(res, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, out)
        return row["acc"], f"{int(res['totals'].get('records', 0))} leases"
    if kind != "autoloan":
        json.dump(dict(skip=kind or "no-autoloan-xml", **row), open(out, "w")); return row["acc"], "skip"
    res = aggregate(zf, name); res["filing"] = row
    tmp = out + ".tmp"; json.dump(res, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, out)
    return row["acc"], f"{int(res['totals'].get('records', 0))} loans"

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("filings"); ap.add_argument("outdir")
    ap.add_argument("--since", default="2025-12-01"); ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0); ap.add_argument("--match", default="")
    a = ap.parse_args(); os.makedirs(a.outdir, exist_ok=True)
    if not UA.strip(): sys.exit("Set SEC_USER_AGENT to your name and email (the SEC requires it), e.g. 'Jane Doe jane@example.com'")
    rows = [r for r in csv.DictReader(open(a.filings)) if r["filed"] >= a.since and a.match.lower() in r["trust"].lower()]
    rows.sort(key=lambda r: r["filed"], reverse=True)
    if a.limit: rows = rows[:a.limit]
    t0 = time.time(); done = 0
    with ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(process, r, a.outdir): r for r in rows}
        for f in as_completed(futs):
            done += 1; r = futs[f]
            try: acc, msg = f.result()
            except Exception as e: acc, msg = r["acc"], f"ERROR {e}"
            print(f"[{done}/{len(rows)} {time.time()-t0:.0f}s] {r['trust']} {r['filed']} {msg}", flush=True)
