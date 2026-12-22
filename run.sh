#!/usr/bin/env bash
# Daily refresh: pull EDGAR form indexes, ingest any new ABS-EE filings, rebuild the site.
# Requires Python 3.9+ (standard library only). Set SEC_USER_AGENT to "Your Name your@email" (SEC requires it).
set -euo pipefail
cd "$(dirname "$0")"
: "${SEC_USER_AGENT:?Set SEC_USER_AGENT, e.g. 'Jane Doe jane@example.com'}"
MONTHS_BACK="${MONTHS_BACK:-15}"
mkdir -p data/idx data/agg site
# last 6 calendar quarters of EDGAR form indexes (current quarter is always re-downloaded)
python3 - <<'PY'
import datetime, os, urllib.request, time
ua = os.environ["SEC_USER_AGENT"]; today = datetime.date.today()
q = (today.month - 1) // 3 + 1; y = today.year
for i in range(6):
    path = f"data/idx/{y}Q{q}.idx"
    if i == 0 or not os.path.exists(path):
        req = urllib.request.Request(f"https://www.sec.gov/Archives/edgar/full-index/{y}/QTR{q}/form.idx", headers={"User-Agent": ua})
        open(path, "wb").write(urllib.request.urlopen(req, timeout=120).read()); time.sleep(0.3)
    q -= 1
    if q == 0: q, y = 4, y - 1
PY
SINCE=$(python3 -c "import datetime;d=datetime.date.today().replace(day=1);m=d.month-int('$MONTHS_BACK');y=d.year+(m-1)//12;m=(m-1)%12+1;print(f'{y}-{m:02d}-01')")
python3 filings.py data/idx data/filings.csv
python3 ingest.py data/filings.csv data/agg --since "$SINCE" --workers 3
# banks (FDIC Call Reports) — quarterly; a failed pull just leaves the bank section out of this build
python3 fetch_fdic.py data/fdic.json --since 2011-01-01 || echo "FDIC pull failed; continuing"
# credit unions (NCUA 5300 Call Reports) — quarterly zip files from ncua.gov
python3 fetch_ncua.py data/ncua_summary.json --since 2011-03 --cache data/ncua --hist data/hist/cu || echo "NCUA pull failed; continuing"
# equipment and heavy-truck securitizations (10-D servicer reports); new reports are added to history_equipment.json
python3 fetch_equipment.py data/idx history_equipment.json || echo "Equipment pull failed; continuing"
# long ABS history: recompute recent months from saved filings, keep older months from history_abs.json
python3 hist_abs.py data/agg history_abs.json
python3 build_data.py data/agg data/dashboard.json data/filings.csv history_abs.json
python3 build_site.py data/dashboard.json template.html site
