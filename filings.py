"""Build the list of ABS-EE filings for auto loan trusts from EDGAR quarterly form indexes."""
import re, glob, csv, sys
INCLUDE = re.compile(r"lease trust|leasing trust|lease securitization|lease owner trust|auto|automobile|drive|carmax|carvana|bridgecrest|vehicle owner|harley|owner trust|receivables trust|world omni|exeter|americredit|gm financial|capital one prime", re.I)
EXCLUDE = re.compile(r"mortgage|commercial|\bBANK5?\b|BBCMS|JPM|card|equipment|deere|verizon|student|LLC|funding|corp\.?$|Co II|assets", re.I)
rows = {}
for f in sorted(glob.glob(sys.argv[1] + "/*.idx")):
    for line in open(f, encoding="latin-1"):
        if not line.startswith("ABS-EE "): continue
        m = re.match(r"ABS-EE\S*\s+(.+?)\s{2,}(\d+)\s+(\d{4}-\d{2}-\d{2})\s+(\S+)", line)
        if not m: continue
        name, cik, date, path = m.groups()
        if not INCLUDE.search(name) or EXCLUDE.search(name): continue
        acc = path.split("/")[-1][:-4]
        rows[acc] = dict(acc=acc, cik=cik, trust=name.strip(), filed=date, path=path)
w = csv.DictWriter(open(sys.argv[2], "w", newline=""), fieldnames=["acc","cik","trust","filed","path"])
w.writeheader(); [w.writerow(r) for r in sorted(rows.values(), key=lambda r: (r["trust"], r["filed"]))]
print(len(rows), "filings,", len({r['cik'] for r in rows.values()}), "trusts")
