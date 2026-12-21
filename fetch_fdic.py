"""Pull bank auto loan data from FDIC Call Reports (BankFind Suite API, api.fdic.gov).

Every FDIC-insured bank, last N quarters. Dollar amounts in the API are in $ thousands.
Call Report sources: RC-C item 6.c (LNAUTO), RC-N (P3AUTO, P9AUTO, NAAUTO),
RI-B item 5.b (DRAUTOQ, CRAUTOQ = quarterly charge-offs and recoveries).

Usage: python fetch_fdic.py data/fdic.json [--since 2011-01-01]
"""
import json, sys, time, datetime, argparse, urllib.request, urllib.parse

FIELDS = "CERT,NAME,REPDTE,STNAME,CITY,ASSET,LNAUTO,P3AUTO,P9AUTO,NAAUTO,DRAUTOQ,CRAUTOQ,NTAUTOQ"
API = "https://api.fdic.gov/banks/financials"

def get(params, tries=5):
    url = API + "?" + urllib.parse.urlencode(params)
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "auto-abs-monitor"}), timeout=120) as r:
                return json.load(r)
        except Exception:
            if i == tries - 1: raise
            time.sleep(3 * (i + 1))

def quarter_ends(since="2011-01-01"):
    """Every quarter-end from `since` to the last completed quarter (newest first)."""
    d = datetime.date.today(); out = []
    y, q = d.year, (d.month - 1) // 3  # last completed quarter
    if q == 0: y, q = y - 1, 4
    while f"{y}-{q*3:02d}" >= since[:7]:
        out.append(f"{y}{q*3:02d}{[0,31,30,30,31][q]:02d}")
        q -= 1
        if q == 0: y, q = y - 1, 4
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out")
    ap.add_argument("--since", default="2011-01-01", help="auto loans have their own Call Report line from Q1 2011")
    a = ap.parse_args()
    rows = []
    for rep in quarter_ends(a.since):
        got, offset = [], 0
        while True:
            d = get({"filters": f"REPDTE:{rep} AND LNAUTO:[1 TO *]", "fields": FIELDS, "limit": 10000,
                     "offset": offset, "format": "json", "sort_by": "CERT", "sort_order": "ASC"})
            batch = [x["data"] for x in d.get("data", [])]
            got += batch; offset += len(batch)
            if not batch or offset >= d.get("meta", {}).get("total", 0): break
        print(rep, len(got), "banks with auto loans", flush=True)
        rows += got
    quarters = sorted({r["REPDTE"] for r in rows})
    json.dump({"source": API, "quarters": quarters, "rows": rows,
               "fetched": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes")},
              open(a.out, "w"), separators=(",", ":"))
    print("wrote", a.out, len(rows), "rows", quarters[0], "→", quarters[-1])

if __name__ == "__main__":
    main()
