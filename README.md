# Auto Lending & Repossession Monitor

A dashboard of U.S. auto loan credit performance built only from official sources:

- **SEC EDGAR, Form ABS-EE (Exhibit 102):** loan-level data every public auto loan trust files monthly. Covers delinquency, losses, repossessions, auction recoveries, credit scores, new deals, states and vehicles.
- **SEC EDGAR, auto lease trusts:** the same monthly ABS-EE report for public lease trusts (GM Financial, Ford, Nissan, Mercedes-Benz, BMW, Volkswagen, World Omni, Porsche). Covers turn-ins, buyouts, lease repossessions, auction results vs residual values and credit losses.
- **FDIC Call Reports** (BankFind Suite API, `api.fdic.gov`): auto loans, past dues, nonaccrual, charge-offs and recoveries for every FDIC-insured bank, quarterly.
- **NCUA 5300 Call Reports** (quarterly data files, `ncua.gov`): new and used vehicle loans, delinquency, charge-offs, indirect lending and repossessed vehicles held, for every federally insured credit union.

## What runs

| Step | File | What it does |
|---|---|---|
| 1 | `run.sh` | Downloads EDGAR's quarterly form indexes (`/Archives/edgar/full-index/YYYY/QTRn/form.idx`) |
| 2 | `filings.py` | Picks out every ABS-EE filed by an auto loan trust (names matched; lease, CMBS and card trusts excluded) |
| 3 | `ingest.py` | For each new filing, downloads the filing `.zip` from sec.gov and streams the Exhibit 102 XML. It skips anything that isn't the auto-loan schema and writes one compact JSON of aggregates per filing to `data/agg/`. Filings already done are skipped, so daily runs only fetch what's new. |
| 3a | `ingest.py` (leases) | Lease trusts use the `absee/autolease` schema; `aggregate_lease` reads them and `leases.py` summarizes them |
| 3b | `fetch_fdic.py` | Pulls the last 8 quarters of bank auto loan data from the FDIC API → `data/fdic.json` |
| 3c | `fetch_ncua.py` | Downloads the last 9 NCUA quarterly zip files and summarizes credit union vehicle loans → `data/ncua_summary.json` |
| 4 | `build_data.py` | Combines filings into monthly issuer and credit-tier series, new repossessions (loan-by-loan month-over-month match), recoveries, new deals, and state, credit-score-band and vehicle breakdowns |
| 5 | `build_site.py` | Embeds the dataset in `template.html` → `site/index.html`, a single self-contained page with no external libraries or calls |

Python 3.9+ standard library only. No database needed.

## Run it yourself

```bash
export SEC_USER_AGENT="Your Name your@email.com"   # SEC requires a real contact
./run.sh                                          # first run: ~40 min, ~3,000 filings
open site/index.html
```

Later runs take a few minutes, because only new filings download.
`MONTHS_BACK` (default 15) sets how much history is kept.

## Publish it as a public website (free, refreshes daily)

1. Create a GitHub repository and put this folder in it, including `.github/workflows/refresh.yml`.
2. In the repository, go to **Settings → Secrets and variables → Actions** and add the secret `SEC_USER_AGENT` (for example `Jane Doe jane@example.com`).
3. In **Settings → Pages**, set *Source* to **GitHub Actions**.
4. Under **Actions → Refresh auto ABS dashboard**, choose **Run workflow** once. After that it runs every morning on its own. The site is served at `https://<user>.github.io/<repo>/`; you can point a custom domain at it in the Pages settings.

The workflow keeps `data/agg/` in the Actions cache between runs. If the cache is
ever cleared, the next run simply rebuilds history (about 40 minutes).

## SEC fair-access rules

- Send a `User-Agent` that names you and gives a contact email (enforced by SEC).
- Stay under 10 requests per second. `ingest.py` spaces requests at least 0.15 s apart and uses 3 workers.
- EDGAR data is public; no API key is needed.

## Definitions and known limits

- **Coverage:** public (SEC-registered) auto *loan* trusts only. Excluded:
  - 144A/private deals, which aren't on EDGAR
  - lease trusts, which use a different schema
  - loans that lenders keep on balance sheet
- **Delinquency:** balance of active loans 31+/61+/91+ days past due ÷ ending balance, matching servicer-report buckets.
- **Net loss:** charge-offs − recoveries, monthly × 12 ÷ beginning balance. Some servicers (e.g. CarMax) report a loan's recovery cumulatively every month. `build_data.py` detects this and uses the month-over-month increase.
- **New repossessions:** a loan's `repossessedIndicator` flips to true versus the prior month. This runs slightly below the servicer's "vehicles repossessed" unit count, which also re-counts reinstated vehicles that are repossessed again.
- **Credit tier:** set by issuer shelf in `build_data.py` (`ISSUERS`). Edit that list to add or regroup issuers.

- **Leases:** termination codes from the SEC lease schema (1 payoff, 2 return, 3 repossession, 4 repurchase, 98 other). Events are counted once, in the first month they appear (matched against all of a trust's earlier filings). A turned-in vehicle counts as sold when net proceeds first reach half its base residual; smaller amounts are post-sale collections. BMW's zero-balance code 99 ("unavailable") is treated as active. Summarized in `leases.py`.
- **Banks:** FDIC field codes LNAUTO (RC-C 6.c), P3AUTO / P9AUTO / NAAUTO (RC-N), DRAUTOQ / CRAUTOQ (RI-B 5.b, quarter). Checked: Q4 2025 total $536.3B, the FDIC's published figure.
- **Credit unions:** NCUA accounts 385/370 (new/used), 020C–023C (delinquency), 550C/551C (YTD charge-offs/recoveries), IN0002 (indirect), AS0024 (repossessed vehicles held). Federally insured only (CU_TYPE 1–2). Checked: Q3 2026 $495.4B, NCUA's published figure.

## Long-term history

- **Securitizations and leases (since 2017):** `history_abs.json` in the repository holds monthly totals for every issuer shelf, credit tier and lease shelf, built once from every ABS-EE filing since late 2016 by `hist_abs.py`. Each daily run recomputes the most recent months from the saved filings and keeps the older months from this file. The workflow then saves the updated file back to the repository ("Save updated history" step, which is why the workflow has `contents: write`). Don't delete this file: rebuilding it means re-downloading about 23,000 filings.
- **Banks (since Q1 2011)** and **credit unions (since Q1 2011; delinquency and charge-offs from Q4 2013)** are rebuilt from the FDIC and NCUA on every run. Each bank and credit union also gets a long-history file, bundled into `site/hist/bank/*.json` and `site/hist/cu/*.json`. The page loads one only when someone clicks "Chart".
- Loan-level ABS-EE filing began with trusts created after November 2016, so 2017–2018 totals cover fewer trusts than later years. Rates such as delinquency and losses are still comparable.

## Ideas for the next layer

- Lease trusts (`absee/autolease` schema): residual losses and turn-ins.
- Non-bank lenders' originations and charge-offs from 10-K/10-Q XBRL (`data.sec.gov/api/xbrl/companyfacts/`), e.g. Credit Acceptance, Carvana, CarMax.
- Check each trust against its 10-D servicer report (Exhibit 99.1) automatically, flagging gaps of more than 5%.
- Email alerts when an issuer's 60+ delinquency or repo rate jumps month over month.

## Equipment and heavy trucks

`fetch_equipment.py` reads the monthly servicer report (Form 10-D, Exhibit 99.1) of every public equipment and heavy-truck loan securitization on EDGAR:

- **CNH Equipment Trust**: CNH Industrial Capital (Case IH, New Holland farm and construction equipment)
- **John Deere Owner Trust**: John Deere Capital (farm, construction, forestry and turf equipment)
- **Daimler Trucks Retail Trust**: Daimler Truck Financial (Freightliner and Western Star trucks), since 2020

These trusts don't file loan-level ABS-EE data (the SEC requires it only for auto loans, auto leases and mortgages), so each report gives pool totals: balance, delinquency buckets, net losses and (CNH only) repossessed equipment not yet sold. Each report is read once and saved in `history_equipment.json`, which the daily job commits back to the repository. `equipment.py` turns that file into the page's charts. A trust missing one month's report has its prior month's balances carried forward, without losses.

Not covered, because no official public source exists: captive lenders' on-balance-sheet books month by month (their 10-K/10-Q filings are quarterly and tag loan data inconsistently), Caterpillar, Kubota, AGCO and PACCAR (no public securitizations), and RVs, boats and powersports.
