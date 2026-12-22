"""Turn per-filing aggregates (data/agg/*.json) into one dashboard dataset (JSON).

Usage: python build_data.py data/agg data/dashboard.json data/filings.csv [history_abs.json]
"""
import json, glob, re, sys, os
from collections import defaultdict

# Issuer families (shelf) and credit segment. Order matters: first match wins.
ISSUERS = [
    (r"santander drive", "Santander Drive (SDART)", "Subprime"),
    (r"^drive auto", "Santander Drive Auto (DRIVE)", "Subprime"),
    (r"americredit", "GM Financial – AmeriCredit (AMCAR)", "Subprime"),
    (r"exeter select", "Exeter Select (ESART)", "Near-prime"),
    (r"exeter", "Exeter Finance (EART)", "Subprime"),
    (r"bridgecrest", "Bridgecrest / DriveTime (BLAST)", "Subprime"),
    (r"carvana.*-n\d", "Carvana non-prime (CRVNA N)", "Subprime"),
    (r"carvana", "Carvana prime (CRVNA P)", "Prime"),
    (r"carmax select", "CarMax Select (CMXS)", "Near-prime"),
    (r"carmax", "CarMax (CARMX)", "Prime"),
    (r"world omni select", "World Omni Select (WOSAT)", "Near-prime"),
    (r"world omni", "World Omni / JM Family (WOART)", "Prime"),
    (r"gm financial", "GM Financial (GMCAR)", "Prime"),
    (r"ford credit", "Ford Credit (FORDO)", "Prime"),
    (r"toyota", "Toyota (TAOT)", "Prime"),
    (r"honda", "Honda (HAROT)", "Prime"),
    (r"hyundai", "Hyundai (HART)", "Prime"),
    (r"nissan", "Nissan (NAROT)", "Prime"),
    (r"ally", "Ally (ALLYA)", "Prime"),
    (r"capital one", "Capital One (COPAR)", "Prime"),
    (r"volkswagen", "Volkswagen (VALET)", "Prime"),
    (r"mercedes", "Mercedes-Benz (MBART)", "Prime"),
    (r"bmw", "BMW (BMWOT)", "Prime"),
    (r"fifth third", "Fifth Third (FITAT)", "Prime"),
    (r"porsche", "Porsche (PFAST)", "Prime"),
    (r"harley", "Harley-Davidson (HDMOT)", "Motorcycle"),
    (r"usaa", "USAA (USAOT)", "Prime"),
    (r"california republic", "California Republic Bank (CRART)", "Prime"),
]
def issuer_of(trust):
    t = trust.lower()
    for pat, name, seg in ISSUERS:
        if re.search(pat, t): return name, seg
    return None, None

MAKE_FIX = {"Gmc": "GMC", "Bmw": "BMW", "Ram Trucks": "Ram", "Mini": "MINI", "Kia Motors": "Kia", "Mercedes Benz": "Mercedes-Benz",
            "Mercedes-Benz Light Trucks": "Mercedes-Benz", "Infiniti Trucks": "Infiniti", "Land Rover": "Land Rover"}
def norm_make(m):
    m = (m or "Unknown").strip().title()
    m = re.sub(r"\s+(Trucks?|Truck|Light Duty|Lt Trucks|Motor Company|Motors|Usa)$", "", m)
    return MAKE_FIX.get(m, m)

def ym(p):  # "10-31-2026" -> "2026-10"
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})", p or "")
    return f"{m.group(3)}-{m.group(1)}" if m else None

def prev_ym(s):
    y, m = map(int, s.split("-")); m -= 1
    if m == 0: y, m = y - 1, 12
    return f"{y}-{m:02d}"

def sec_url(f):
    d = os.path.dirname(f["path"]); return f"https://www.sec.gov/Archives/{d}/{f['acc'].replace('-', '')}/"

def main(aggdir, out, filings_csv, history="history_abs.json"):
    # only the most recent ~16 months are loaded here; older months come from the long-history file (hist_abs.py)
    import hist_abs
    idx = hist_abs.index(aggdir, aggdir.rstrip("/") + "_index.json")
    months_all = sorted({v[1] for v in idx.values() if v and v[1]})
    cutoff = months_all[-17] if len(months_all) > 17 else months_all[0]
    window_files = [os.path.join(aggdir, a + ".json") for a, v in idx.items() if v and v[1] and v[1] >= cutoff]
    by = {}  # (cik, ym) -> (accession, filed, trust): metadata only; files are opened one trust at a time below
    for acc, v in idx.items():
        if not v or not v[1] or v[1] < cutoff or v[2] == "autolease": continue  # lease trusts are summarized in leases.py
        cik, p, kind, trust, filed = v
        if not issuer_of(trust)[0]: continue
        if (cik, p) not in by or filed > by[(cik, p)][1]: by[(cik, p)] = (acc, filed, trust)
    trusts = defaultdict(dict)
    for (cik, p), m in by.items(): trusts[cik][p] = m

    months = sorted({p for (_, p) in by})
    # keep months with broad coverage (drop thin partial months at the edges)
    cnt = defaultdict(int)
    for (_, p) in by: cnt[p] += 1
    peak = max(cnt.values()); months = [m for m in months if cnt[m] >= 0.6 * peak]
    latest = months[-1]

    SUMS = ["n", "beg_bal", "end_bal", "dq30_bal", "dq60_bal", "dq90_bal", "dq30_n", "dq60_n", "gross_co", "recoveries",
            "fico_w", "fico_bal", "n_co", "n_mod"]
    iss = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))   # issuer -> ym -> sums
    seg = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    iss_seg = {}; iss_trusts = defaultdict(set); latest_filing = {}
    state = defaultdict(lambda: defaultdict(float)); make = defaultdict(lambda: defaultdict(float))
    fico = defaultdict(lambda: defaultdict(float)); my_repo = defaultdict(int)
    state_seg = defaultdict(lambda: defaultdict(float))
    trust_rows = []
    window3 = set(months[-3:])
    firsts = {}; flags = defaultdict(lambda: [0, 0])
    for cik, meta in trusts.items():
        # one trust at a time: load its window of filings, use them, let them go
        per = {}
        for p, (acc, filed, trust) in meta.items():
            d = json.load(open(os.path.join(aggdir, acc + ".json")))
            if d["totals"].get("n", 0) == 0: continue
            d["issuer"], d["seg"] = issuer_of(trust); d["ym"] = p; per[p] = d
        if not per: continue
        fp = min(per); firsts[cik] = (fp, dict(totals=per[fp]["totals"], filing=per[fp]["filing"], issuer=per[fp]["issuer"], seg=per[fp]["seg"]))
        # trust-level detection: servicers that repeat a loan's recovery (cumulative) or re-report old charge-offs
        cum_v = rep_v = n_v = 0
        for p, d in per.items():
            prevd = per.get(prev_ym(p))
            if not prevd: continue
            prv = {r[0]: r[1] for r in prevd.get("rec", []) if r[1] > 0}
            both = [(v, prv[a_]) for a_, v, _ in d.get("rec", []) if a_ in prv and v > 0]
            if len(both) >= 5:
                n_v += 1; cum_v += sum(1 for v, pv in both if abs(v - pv) < 0.01) / len(both) > 0.5
            if "co" in d and "co" in prevd and len(d["co"]) >= 10:
                pco = {a_: v for a_, v in prevd["co"]}
                rep_v += sum(1 for a_, v in d["co"] if a_ in pco and abs(pco[a_] - v) < 0.01) / len(d["co"]) > 0.05
        is_cum = bool(n_v and cum_v > n_v / 2); is_rep = bool(n_v and rep_v > n_v / 2)
        repos = hist_abs.repo_counts(per, 0.04 if next(iter(per.values()))["seg"] == "Subprime" else 0.01)   # same guards as the long history
        I0 = next(iter(per.values()))["issuer"]; flags[I0][0] += is_cum; flags[I0][1] += is_rep
        for p in sorted(per):
            if p not in months: continue
            d = per[p]; T = d["totals"]; I = d["issuer"]; S = d["seg"]
            iss_seg[I] = S
            prevd = per.get(prev_ym(p))
            new_repos = len(repos[p]) if repos.get(p) is not None else None
            # recoveries: some servicers (e.g. CarMax) repeat a loan's recovery every month (cumulative);
            # for those, take the month-over-month increase per loan. Needs the prior month.
            rec_ok, rec_amt, sold_n, sold_amt = False, 0.0, 0, 0.0
            # data-quality guard: a single auto loan can't recover >$500k (e.g. CarMax 2024-3, Sep 2026 lists $54.5M on one loan)
            cur = {r[0]: (r[1], r[2]) for r in d.get("rec", []) if abs(r[1]) <= 500_000}
            if is_cum:
                if prevd:
                    prv = {r[0]: (r[1], r[2]) for r in prevd.get("rec", []) if abs(r[1]) <= 500_000}
                    for a, (v, pr) in cur.items():
                        pv, pp = prv.get(a, (0.0, 0.0))
                        rec_amt += max(v - pv, 0)
                        if pr - pp > 0: sold_n += 1; sold_amt += pr - pp
                    rec_ok = True
            else:
                rec_amt = sum(v for v, _ in cur.values()); rec_ok = True
                for v, pr in cur.values():
                    if pr > 0: sold_n += 1; sold_amt += pr
            # charge-offs: some servicers (CarMax) keep re-reporting a charged-off loan's amount in later months.
            # Where detected, count only the change versus the same loan's prior-month amount.
            co_adj = T.get("gross_co", 0)
            if is_rep and prevd and "co" in d and "co" in prevd:
                pco = {a: v for a, v in prevd["co"]}
                co_adj = sum(v - pco.get(a, 0) for a, v in d["co"])
            T = dict(T, gross_co=co_adj)
            for tgt in (iss[I][p], seg[S][p], seg["All"][p] if S != "Motorcycle" else defaultdict(float)):
                for k in SUMS: tgt[k] += T.get(k, 0)
                tgt["trusts"] += 1
                if rec_ok:
                    tgt["rec_amt"] += rec_amt; tgt["rec_co"] += T.get("gross_co", 0); tgt["rec_beg"] += T.get("beg_bal", 0)
                    tgt["sold_n"] += sold_n; tgt["sold_amt"] += sold_amt
                if new_repos is not None:
                    tgt["new_repos"] += new_repos; tgt["repo_base_n"] += prevd["totals"]["n"]; tgt["repo_trusts"] += 1
            if p == latest:
                iss_trusts[I].add(cik)
                latest_filing.setdefault(I, []).append(d["filing"])
                for st, v in d["state"].items():
                    if S == "Motorcycle": continue
                    for k in ("n", "bal", "dq30_n", "dq60_n", "n_co"): state[st][k] += v.get(k, 0)
                    state_seg[(st, S)]["n"] += v.get("n", 0); state_seg[(st, S)]["dq60_n"] += v.get("dq60_n", 0)
                for b, v in d["fico"].items():
                    if S == "Motorcycle": continue
                    for k in ("n", "bal", "dq30_bal", "dq60_bal", "co", "beg_bal"): fico[b][k] += v.get(k, 0)
                for mk, v in d["make"].items():
                    if S == "Motorcycle": continue
                    mk = norm_make(mk)
                    make[mk]["n"] += v.get("n", 0); make[mk]["dq60_n"] += v.get("dq60_n", 0)
                trust_rows.append(dict(trust=d["filing"]["trust"], issuer=I, seg=S, n=T["n"], bal=T["end_bal"],
                                       fico=T["fico_w"] / T["fico_bal"] if T.get("fico_bal") else None,
                                       dq60=T.get("dq60_bal", 0) / T["end_bal"], url=sec_url(d["filing"]),
                                       filed=d["filing"]["filed"]))
            if p in window3 and repos.get(p) is not None and S != "Motorcycle":
                for r in repos[p]:
                    state[r[1]]["new_repos_3m"] += 1; make[norm_make(r[2])]["new_repos_3m"] += 1
                    try: my = int(r[3])
                    except (TypeError, ValueError): my = None
                    if my and 1990 < my < 2030: my_repo[my] += 1

    def series(src):
        out = []
        for j, p in enumerate(months):
            win = [src.get(q) for q in months[max(0, j - 2): j + 1]]
            r3co = sum(w["rec_co"] for w in win if w); r3amt = sum(w["rec_amt"] for w in win if w)
            v = src.get(p)
            if not v or not v["end_bal"]: out.append(None); continue
            out.append(dict(
                ym=p, trusts=int(v["trusts"]), n=int(v["n"]), bal=v["end_bal"],
                dq30=v["dq30_bal"] / v["end_bal"], dq60=v["dq60_bal"] / v["end_bal"], dq90=v["dq90_bal"] / v["end_bal"],
                gross_loss=v["gross_co"] * 12 / v["beg_bal"] if v["beg_bal"] else None,
                net_loss=(v["rec_co"] - v["rec_amt"]) * 12 / v["rec_beg"] if v["rec_beg"] else None,
                recovery=v["rec_amt"] / v["rec_co"] if v["rec_co"] else None,
                recovery_3m=r3amt / r3co if r3co else None,
                gross_co=v["gross_co"], recoveries=v["rec_amt"],
                fico=v["fico_w"] / v["fico_bal"] if v["fico_bal"] else None,
                new_repos=int(v["new_repos"]) if v["repo_trusts"] else None,
                repo_rate=v["new_repos"] * 12 / v["repo_base_n"] if v["repo_base_n"] else None,
                avg_proceeds=v["sold_amt"] / v["sold_n"] if v["sold_n"] else None, sold_n=int(v["sold_n"]),
                n_co=int(v["n_co"]), mod_rate=v["n_mod"] / v["n"] if v["n"] else None))
        return out

    # new deals: a trust's first ABS-EE in the index window (indexes start Oct 2025)
    # new deals: trusts whose first-ever ABS-EE in the EDGAR index is >35 days after the index starts
    import csv, datetime
    first_seen = {}
    for r in csv.DictReader(open(filings_csv)):
        first_seen[r["cik"]] = min(first_seen.get(r["cik"], "9999"), r["filed"])
    idx_start = min(first_seen.values())
    cutoff = (datetime.date.fromisoformat(idx_start) + datetime.timedelta(days=35)).isoformat()
    print("trusts with cumulative recoveries / repeated charge-offs, by issuer:", {I: v for I, v in flags.items() if v[0] or v[1]})
    deals = []
    window_start = months[0]
    for cik, (first_p, d) in firsts.items():
        # a new deal: the trust's first-ever ABS-EE (EDGAR index) is inside this window
        if first_seen.get(cik, "0000") <= cutoff or first_seen.get(cik, "0000")[:7] < window_start: continue
        T = d["totals"]
        deals.append(dict(trust=d["filing"]["trust"], issuer=d["issuer"], seg=d["seg"], filed=d["filing"]["filed"],
                          cutoff=first_p, n=int(T["n"]), bal=T["end_bal"],
                          fico=T["fico_w"] / T["fico_bal"] if T.get("fico_bal") else None,
                          apr=T["rate_w"] / T["end_bal"], term=T["term_w"] / T["end_bal"],
                          ltv=T["ltv_w"] / T["ltv_bal"] if T.get("ltv_bal") else None,
                          pti=T["pti_w"] / T["pti_bal"] if T.get("pti_bal") else None,
                          new_pct=T.get("new_bal", 0) / T["end_bal"], avg_amt=T["orig_amt"] / T["n"], url=sec_url(d["filing"])))
    deals.sort(key=lambda x: x["filed"], reverse=True)

    issuers = []
    for I, s in iss.items():
        ser = series(s)
        issuers.append(dict(name=I, seg=iss_seg[I], series=ser, trusts_latest=len(iss_trusts.get(I, ())),
                            filings=[dict(trust=f["trust"], url=sec_url(f), filed=f["filed"]) for f in
                                     sorted(latest_filing.get(I, []), key=lambda f: f["trust"])]))
    issuers.sort(key=lambda x: -(x["series"][-1]["bal"] if x["series"][-1] else 0))
    data = dict(
        generated=None, months=months, latest=latest,
        segments={k: series(v) for k, v in seg.items()}, issuers=issuers, deals=deals,
        state=[dict(st=k, **{kk: round(vv, 2) for kk, vv in v.items()}) for k, v in state.items() if re.match(r"^[A-Z]{2}$", k)],
        state_seg=[dict(st=k[0], seg=k[1], n=v["n"], dq60_n=v["dq60_n"]) for k, v in state_seg.items()],
        make=sorted([dict(make=k, **v) for k, v in make.items()], key=lambda x: -x.get("new_repos_3m", 0))[:40],
        model_year=[dict(year=k, repos=v) for k, v in sorted(my_repo.items())],
        fico=[dict(band=k, **v) for k, v in fico.items()],
        trusts=sorted(trust_rows, key=lambda x: -x["bal"]),
        repo_months=months[-3:],
    )
    import lenders
    base = os.path.dirname(out)
    data["banks"] = lenders.summarize_fdic(os.path.join(base, "fdic.json"), hist_dir=os.path.join(base, "hist", "bank"))
    data["cus"] = lenders.summarize_ncua(os.path.join(base, "ncua_summary.json"))
    import leases
    data["leases"] = leases.summarize(aggdir, files=window_files)
    data["abs_long"] = hist_abs.for_page(history)
    import equipment
    data["equipment"] = equipment.summarize(os.path.join(os.path.dirname(history) or ".", "history_equipment.json"))
    for k in ("banks", "cus"):  # the industry long series stays; per-institution history is in separate files
        pass
    import datetime
    data["generated"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes")
    json.dump(data, open(out, "w"), separators=(",", ":"), default=float)
    print("months", months[0], "→", latest, "| issuers", len(issuers), "| deals", len(deals), "| trusts latest", len(trust_rows))
    for k, v in data["segments"].items():
        L = v[-1]
        if L: print(f"{k:11s} bal ${L['bal']/1e9:6.1f}B loans {L['n']:>9,} dq60 {L['dq60']*100:5.2f}% netloss {L['net_loss']*100 if L['net_loss'] else 0:5.2f}% fico {L['fico']:.0f} newrepos {L['new_repos']} rec {L['recovery']}")

if __name__ == "__main__":
    main(*sys.argv[1:5])
