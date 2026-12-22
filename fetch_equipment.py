"""Equipment and truck securitizations: monthly servicer reports (Form 10-D, Exhibit 99.1) on SEC EDGAR.

Equipment trusts don't file loan-level ABS-EE data (SEC rules require it only for auto loans, auto leases
and mortgages), so this reads each trust's monthly servicer report instead:
  - CNH Equipment Trust          (CNH Industrial Capital: Case IH / New Holland farm and construction equipment)
  - John Deere Owner Trust       (John Deere Capital: farm, construction, forestry, turf equipment)
  - Daimler Trucks Retail Trust  (Daimler Truck Financial: Freightliner / Western Star heavy trucks, since 2024)
Each report is reduced to one row of numbers (pool balance, delinquency, losses, repossessions).
Rows are kept in history_equipment.json (in the repository), so a daily run only reads new reports.

Usage: python fetch_equipment.py data/idx history_equipment.json
"""
import json, os, re, sys, time, html as htmlmod, urllib.request, threading, datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = os.environ.get("SEC_USER_AGENT", "")
SHELVES = [(r"^CNH Equipment Trust", "CNH Industrial Capital (CNH)", "cnh"),
           (r"^John Deere Owner Trust", "John Deere (JDOT)", "deere"),
           (r"^Daimler Trucks? Retail Trust", "Daimler Truck (DTRT)", "daimler")]
_lock = threading.Lock(); _last = [0.0]

def get(url, tries=4):
    for i in range(tries):
        with _lock:
            w = 0.15 - (time.time() - _last[0])
            if w > 0: time.sleep(w)
            _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or i == tries - 1: raise
        except Exception:
            if i == tries - 1: raise
        time.sleep(2 * (i + 1))

def text(raw):
    t = re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "replace"))
    t = htmlmod.unescape(t).replace("\u200b", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", t)

NUM = r"\(?\$?\s?\(?-?[\d,]+\.?\d*\s?\)?"
def money(s):
    if s is None: return None
    s = s.strip(); neg = "(" in s or "-" in s
    v = float(re.sub(r"[^\d.]", "", s) or 0)
    return -v if neg else v
def find(t, pat):
    m = re.search(pat, t)
    return m.group(1) if m else None

MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

def parse_cnh(t):
    r = {}
    d = find(t, r"Cutoff Date\s+(\d{1,2}/\d{1,2}/\d{4})")
    if d: m, _, y = d.split("/"); r["ym"] = f"{y}-{int(m):02d}"
    r["end_bal"] = money(find(t, r"Total Ending Balance \(Pool Balance[^)]*\)\s+(" + NUM + ")"))
    r["beg_bal"] = money(find(t, r"Pool Balance as of end of last day of preceding Collection Period\s+(" + NUM + ")"))
    r["n"] = money(find(t, r"Number of Receivables at End of Period\s+([\d,]+)"))
    for k, lab in (("d31", "31-60"), ("d61", "61-90"), ("d91", "91-120"), ("d121", "121-150"), ("d151", "151-180"), ("d181", r"181 \+")):
        m = re.search(lab + r" Days delinquent\s+([\d,]+)\s+[\d.]+%\s+(" + NUM + ")", t)
        if m: r[k + "_n"] = money(m.group(1)); r[k] = money(m.group(2))
    m = re.search(r"Net Losses \(\d\)\s+(" + NUM + r")\s+([\d,]+)", t)
    if m: r["net_loss"] = money(m.group(1)); r["loss_n"] = money(m.group(2))
    r["writedown180"] = money(find(t, r"Write Down Amount on 180 Day Receivables\s+(" + NUM + ")"))
    r["repo_inv"] = money(find(t, r"Repossessed Equipment not Sold or Reassigned \(End\)\s+(" + NUM + ")"))
    r["repo_inv_beg"] = money(find(t, r"Repossessed Equipment not Sold or Reassigned \(Beginning\)(?: \(\d\))?\s+(" + NUM + ")"))
    return r

def parse_deere(t):
    r = {}
    d = find(t, r"Payment Date(?: \(30/360\))?:?\s*(\d{1,2}-[A-Za-z]{3}-\d{2,4})")
    if d:  # the collection period is the month before the payment date
        dd, mon, yy = d.split("-"); y = int(yy) + (2000 if len(yy) == 2 else 0); m = MONTHS[mon[:3].title()] - 1
        if m == 0: y, m = y - 1, 12
        r["ym"] = f"{y}-{m:02d}"
    r["beg_bal"] = money(find(t, r"Pool Balance \(excluding accrued interest\):\s*\(i\) at beginning of related Collection Period:\s*(" + NUM + ")"))
    r["end_bal"] = money(find(t, r"Pool Balance \(excluding accrued interest\):.*?\(ii\) at end of related Collection Period:\s*(" + NUM + ")"))
    for k, lab in (("d31", "30-59"), ("d61", "60-89"), ("d91", "90-119"), ("d121", "120-149"), ("d151", "150-179"), ("d181", "180 or more")):
        r[k] = money(find(t, r"Payoff Amount " + lab + r" days past due as of the end of the period:\s*(" + NUM + ")"))
        r[k + "_n"] = money(find(t, r"Number of Receivables " + lab + r" days past due as of the end of the period:\s*\$?([\d,]+)"))
    r["gross_loss"] = money(find(t, r"\(Gross Losses\):\s*(" + NUM + ")"))
    r["recoveries"] = money(find(t, r"\(Recoveries\):\s*(" + NUM + ")"))
    r["net_loss"] = money(find(t, r"Aggregate amount of Net Losses \(i\+ii\+iii\)[^:$]{0,6}:\s*(" + NUM + ")"))
    r["repo_new_bal"] = money(find(t, r"repossessed liquidated and unliquidated equipment:\s*(" + NUM + ")"))
    r["loss_n"] = money(find(t, r"Change in number of Receivables with Net Losses[^:$]{0,6}:\s*([\d,]+)"))
    if r["end_bal"] is None:  # short statement layout used for a few months in 2023: 60+ ratio and net losses only
        r["end_bal"] = money(find(t, r"Pool Balance \(excluding Accrued Interest\) as of close of business on the last day of the related Collection Period:\s*(" + NUM + ")"))
        p60 = find(t, r"Payoff Amount of Receivables 60 days or more past due as a % of the Pool Balance:\s*([\d.]+)\s?%")
        if r["end_bal"] and p60 is not None:
            r.update(d61=float(p60) / 100 * r["end_bal"], d91=0, d121=0, d151=0, d181=None, short=True)
        r["net_loss"] = money(find(t, r"Aggregate amount of net losses for the collection period:\s*(" + NUM + ")"))
        r["beg_bal"] = r["end_bal"]
        r["n"] = money(find(t, r"Number of loans at the end of the period:\s*([\d,]+)"))
    return r

def parse_daimler(t):
    # Daimler's reports are PDF conversions whose table order changes between trusts, so read by label.
    r = {}
    d = find(t, r"Collection Period Ended\s+(\d{1,2}-[A-Za-z]{3}-\d{4})") or find(t, r"Collection Period Ended Page 1 of \d+ Amounts in USD (\d{1,2}-[A-Za-z]{3}-\d{4})")
    if d: dd, mon, y = d.split("-"); r["ym"] = f"{y}-{MONTHS[mon[:3].title()]:02d}"
    m = re.search(r"Delinquency Profile \(1\) Current 31-60 Days Delinquent 61-90 Days Delinquent 91-120 Days Delinquent T ?otal Amount\s+"
                  r"(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+Number of Receivables\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)", t)
    if m:
        g = [money(x) for x in m.groups()]
        r.update(d31=g[1], d61=g[2], d91=g[3], end_bal=g[4], d31_n=g[6], d61_n=g[7], d91_n=g[8], n=g[9])
    else:
        m = re.search(r"Delinquency Profile \(1\) A receivable.*?Total ([\d,]+\.\d\d) ([\d,]+) 100\.00%", t)
        if m:
            r["end_bal"] = money(m.group(1)); r["n"] = money(m.group(2)); seg = t[m.end():m.end() + 400]
            for k, lab in (("d31", "31-60"), ("d61", "61-90"), ("d91", "91-120")):
                b = re.search(lab + r" Days Delinquent ([\d,]+) [\d.]+% ([\d,]+\.\d\d)", seg)
                if b: r[k + "_n"] = money(b.group(1)); r[k] = money(b.group(2))
        else:  # 2023-25 layouts: amounts listed as current, 31-60, 61-90, 91-120, total; counts in the same order
            k = t.find("Delinquency Profile (1) A receivable")
            w = t[k:k + 900] if k >= 0 else ""
            a = [money(x) for x in re.findall(r"\d{1,3}(?:,\d{3})+\.\d\d|\d{1,3}\.\d\d(?!%)", w)]
            ints = [money(x) for x in re.findall(r"(?<![\d.,])\d{1,3}(?:,\d{3})*(?![\d.,%])", w)]
            for q in range(len(a) - 4):
                if a[q + 4] > 0 and abs(sum(a[q:q + 4]) - a[q + 4]) < 1:
                    r.update(end_bal=a[q + 4], d31=a[q + 1], d61=a[q + 2], d91=a[q + 3]); break
            for q in range(len(ints) - 3):
                tot = sum(ints[q:q + 4])
                if tot in ints and ints[q] > 0.8 * tot:
                    r.update(n=tot, d31_n=ints[q + 1], d61_n=ints[q + 2], d91_n=ints[q + 3]); break
    return r

PARSERS = {"cnh": parse_cnh, "deere": parse_deere, "daimler": parse_daimler}

def list_filings(idxdir):
    out = {}
    for f in sorted(os.listdir(idxdir)):
        if not f.endswith(".idx"): continue
        for line in open(os.path.join(idxdir, f), encoding="latin-1"):
            if not line.startswith("10-D"): continue
            m = re.match(r"10-D\S*\s+(.+?)\s{2,}(\d+)\s+(\d{4}-\d{2}-\d{2})\s+(\S+)", line)
            if not m: continue
            name, cik, filed, path = m.groups()
            for pat, shelf, kind in SHELVES:
                if re.search(pat, name, re.I):
                    acc = path.split("/")[-1][:-4]
                    out[acc] = dict(acc=acc, cik=cik, trust=name.strip(), filed=filed, path=path, shelf=shelf, kind=kind)
    return out

def process(f):
    d = os.path.dirname(f["path"]); base = f"https://www.sec.gov/Archives/{d}/{f['acc'].replace('-', '')}"
    items = json.loads(get(base + "/index.json"))["directory"]["item"]
    htm = [i for i in items if i["name"].lower().endswith((".htm", ".html")) and "index" not in i["name"].lower()
           and "10d" not in i["name"].lower().replace("-", "").replace("_", "")]
    if not htm: return None
    pick = sorted(htm, key=lambda i: (0 if re.search(r"99[._d-]?0?1|ex99\.?1|ex991", i["name"].lower()) else 1, -int(i.get("size") or 0)))[0]
    r = PARSERS[f["kind"]](text(get(base + "/" + pick["name"])))
    if not r.get("ym") or not r.get("end_bal"): return dict(acc=f["acc"], failed=True)
    r.update(acc=f["acc"], cik=f["cik"], trust=f["trust"], shelf=f["shelf"], filed=f["filed"])
    return r

def main(idxdir, out, workers=4):
    if not UA.strip(): sys.exit("Set SEC_USER_AGENT to your name and email (the SEC requires it)")
    hist = json.load(open(out)) if os.path.exists(out) else {"rows": {}}
    rows = hist["rows"]
    todo = [f for a, f in list_filings(idxdir).items() if a not in rows and f["filed"] >= "2016-01-01"]
    print(len(todo), "new servicer reports to read", flush=True)
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(process, f): f for f in todo}
        for fu in as_completed(futs):
            f = futs[fu]; done += 1
            try: r = fu.result()
            except Exception as e: print("ERROR", f["trust"], f["filed"], e, flush=True); continue
            if r: rows[f["acc"]] = r
            if done % 100 == 0:
                print(done, "/", len(todo), flush=True)
                json.dump(hist, open(out, "w"), separators=(",", ":"))
    hist["updated"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes")
    json.dump(hist, open(out, "w"), separators=(",", ":"))
    bad = sum(1 for r in rows.values() if r.get("failed"))
    print("saved", len(rows), "reports;", bad, "could not be read")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
