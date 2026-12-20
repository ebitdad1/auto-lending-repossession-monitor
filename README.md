# Auto ABS Credit Monitor

A dashboard of U.S. auto loan credit performance built only from source filings on
SEC EDGAR. It covers delinquency, losses, repossessions, auction recoveries, credit
scores, new deals, states and vehicles. Every number is computed from the loan-level
data that each public auto loan trust files monthly on **Form ABS-EE (Exhibit 102)**.

## What runs

| Step | File | What it does |
|---|---|---|
| 1 | `run.sh` | Downloads EDGAR's quarterly form indexes (`/Archives/edgar/full-index/YYYY/QTRn/form.idx`) |
| 2 | `filings.py` | Picks out every ABS-EE filed by an auto loan trust (names matched; lease, CMBS and card trusts excluded) |
| 3 | `ingest.py` | For each new filing, downloads the filing `.zip` from sec.gov and streams the Exhibit 102 XML. It skips anything that isn't the auto-loan schema and writes one compact JSON of aggregates per filing to `data/agg/`. Filings already done are skipped, so daily runs only fetch what's new. |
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

## Ideas for the next layer

- Lease trusts (`absee/autolease` schema): residual losses and turn-ins.
- Lender-level originations and charge-offs from 10-K/10-Q XBRL (`data.sec.gov/api/xbrl/companyfacts/`) for public lenders.
- Check each trust against its 10-D servicer report (Exhibit 99.1) automatically, flagging gaps of more than 5%.
- Email alerts when an issuer's 60+ delinquency or repo rate jumps month over month.
