"""Long monthly history for auto loan and lease securitizations (ABS-EE, since 2017).

Works through the saved per-filing aggregates one trust at a time, so ten years of filings never
sit in memory together. Uses the same rules as build_data.py / leases.py:
  - delinquency 31+/61+/91+ days; credit score excludes commercial-bureau scores
  - recoveries: per loan, larger of recoveredAmount and repossessedProceedsAmount; trusts that repeat a
    loan's recovery every month (cumulative) count only the month-over-month increase
  - charge-offs: trusts that re-report old charge-offs count only the change per loan
  - single-loan recoveries above $500k dropped as keying errors
  - new repossessions = repossession flag newly on vs the prior month
The result (history_abs.json, kept in the repository) holds monthly sums by issuer shelf and credit tier, so the
daily job can recompute recent months and keep older ones.

Usage: python hist_abs.py data/agg history_abs.json
"""
import json, os, re, sys, glob
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_data import issuer_of, ym, prev_ym
import leases

def index(aggdir, cache_path):
    """accession -> [cik, month, kind, trust, filed]; only files not seen before are opened."""
    idx = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    idx = {a: v for a, v in idx.items() if os.path.exists(os.path.join(aggdir, a + ".json"))}  # drop files no longer saved
    for fn in glob.glob(os.path.join(aggdir, "*.json")):
        acc = os.path.basename(fn)[:-5]
        if acc in idx: continue
        try: d = json.load(open(fn))
        except Exception: continue
        if "skip" in d or not d.get("meta"): idx[acc] = None; continue
        f = d["filing"]; idx[acc] = [f["cik"], ym(d["meta"].get("period_end")), d["meta"].get("kind", "autoloan"), f["trust"], f["filed"]]
    json.dump(idx, open(cache_path, "w"), separators=(",", ":"))
    return idx

def repo_counts(files, max_rate=0.04):
    """New repossessions per month for one trust, with guards against record-keeping artifacts:
    - loan IDs renumbered (under half of last month's flagged loans still match), e.g. Drive Auto 2021-1/-2, July 2024
    - a servicer starting to fill in the flag, dumping a backlog at once (more than 8x both neighbouring months
      and over 0.5% of active loans), e.g. Ally trusts in January 2020
    - an implausible rate: more than max_rate of active loans repossessed in one month (1% for prime and
      near-prime trusts, 4% for subprime), e.g. Ally's filings for January-September 2020 show 3-4.5% a month
      against a usual 0.1%
    Such months return None (no count) rather than a false spike."""
    out = {}
    for p in sorted(files):
        prev = files.get(prev_ym(p))
        if not prev or prev.get("events") is not None and "repo" not in prev: continue
        pids = {r[0] for r in prev.get("repo", [])}; cur = [r for r in files[p].get("repo", [])]
        new = [r for r in cur if r[0] not in pids]
        if len(pids) >= 50 and sum(1 for r in cur if r[0] in pids) < 0.5 * len(pids): out[p] = None; continue
        out[p] = new
    # a backlog dump is a one-month jump: compare with the neighbouring months, not the trust's whole life
    ms = sorted(out)
    for i, p in enumerate(ms):
        v = out[p]
        if v is None: continue
        nb = [len(out[q]) for q in ms[max(0, i - 1): i] + ms[i + 1: i + 2] if out.get(q) is not None]
        ref = max(nb + [5])
        n_act = files[p]["totals"].get("n", 0)
        if len(v) > 8 * ref and len(v) > 0.005 * n_act: out[p] = None
        elif n_act and len(v) > max_rate * n_act: out[p] = None
    return out

LOAN_SUMS = ["n", "beg_bal", "end_bal", "dq30_bal", "dq60_bal", "dq90_bal", "gross_co", "fico_w", "fico_bal", "n_co"]

def loan_trust(files, max_rate=0.04):
    """files: {month: agg dict} for one trust, months sorted. Yields (month, contribution dict)."""
    months = sorted(files)
    # trust-level detection of cumulative recoveries and repeated charge-offs
    cum_votes = rep_votes = n_votes = 0
    for p in months:
        prev = files.get(prev_ym(p))
        if not prev: continue
        prv = {r[0]: r[1] for r in prev.get("rec", []) if r[1] > 0}
        both = [(v, prv[a]) for a, v, _ in files[p].get("rec", []) if a in prv and v > 0]
        if len(both) >= 5:
            n_votes += 1; cum_votes += sum(1 for v, pv in both if abs(v - pv) < 0.01) / len(both) > 0.5
        if "co" in files[p] and "co" in prev and len(files[p]["co"]) >= 10:
            pco = {a: v for a, v in prev["co"]}
            rep_votes += sum(1 for a, v in files[p]["co"] if a in pco and abs(pco[a] - v) < 0.01) / len(files[p]["co"]) > 0.05
    repos = repo_counts(files, max_rate)
    cumulative = n_votes and cum_votes > n_votes / 2
    repeat_co = n_votes and rep_votes > n_votes / 2
    for p in months:
        d = files[p]; T = d["totals"]; prev = files.get(prev_ym(p)); c = defaultdict(float)
        for k in LOAN_SUMS: c[k] += T.get(k, 0)
        c["trusts"] = 1
        co = T.get("gross_co", 0)
        if repeat_co and prev and "co" in d and "co" in prev:
            pco = {a: v for a, v in prev["co"]}; co = sum(v - pco.get(a, 0) for a, v in d["co"])
        c["gross_co"] = co
        cur = {r[0]: (r[1], r[2]) for r in d.get("rec", []) if abs(r[1]) <= 500_000}
        ok = True; rec = 0.0; sold_n = 0; sold_amt = 0.0
        if cumulative:
            if prev:
                prv = {r[0]: (r[1], r[2]) for r in prev.get("rec", []) if abs(r[1]) <= 500_000}
                for a, (v, pr) in cur.items():
                    pv, pp = prv.get(a, (0.0, 0.0)); rec += max(v - pv, 0)
                    if pr - pp > 0: sold_n += 1; sold_amt += pr - pp
            else: ok = False
        else:
            for v, pr in cur.values():
                rec += v
                if pr > 0: sold_n += 1; sold_amt += pr
        if ok: c["rec_amt"] = rec; c["rec_co"] = co; c["rec_beg"] = T.get("beg_bal", 0); c["sold_n"] = sold_n; c["sold_amt"] = sold_amt
        if prev and repos.get(p) is not None:
            c["new_repos"] = len(repos[p]); c["repo_base_n"] = prev["totals"].get("n", 0); c["repo_trusts"] = 1
        yield p, c

def lease_trust(files, shelf):
    months = sorted(files)
    # fill a skipped month with the prior month's balances (no events)
    for a_, b_ in zip(months, months[1:]):
        m = prev_ym(b_)
        while m > a_:
            if m not in files: files[m] = dict(files[a_], events=None, filled=True)
            m = prev_ym(m)
    seen, sold, charged = set(), set(), set(); first = True
    for p in sorted(files):
        d = files[p]; T = d["totals"]; c = defaultdict(float)
        for k in leases.SUMS: c[k] += T.get(k, 0)
        c["trusts"] = 1
        if d.get("events") is not None:
            count = not first
            if count: c["ev_trusts"] = 1; c["ev_base_n"] = T.get("n", 0)
            for e in d["events"]:
                a, term, zb, proc, base, contract, co, fee = e[:8]
                new_term = term and (a, term) not in seen
                is_sale = proc > 0 and a not in sold and (term != "return" or (base > 0 and proc >= 0.5 * base))
                new_co = co > 0 and a not in charged
                if new_term: seen.add((a, term))
                if is_sale: sold.add(a)
                if new_co: charged.add(a)
                if not count: continue
                if new_term: c["t_" + term] += 1
                if is_sale and term == "return": c["ret_sold"] += 1; c["ret_proc"] += proc; c["ret_base"] += base
                if new_co: c["co"] += co
            first = False
        yield p, c

def _g(v, n=4): return None if v is None else float(f"{v:.{n}g}")

def loan_series(m, months):
    """Monthly metrics from summed contributions (same definitions as the current-window charts)."""
    out = {k: [] for k in ("bal", "n", "trusts", "dq30", "dq60", "net_loss", "gross_loss", "recovery_3m", "fico", "new_repos", "repo_rate", "avg_proceeds")}
    for j, p in enumerate(months):
        v = m.get(p)
        win = [m.get(q) for q in months[max(0, j - 2): j + 1]]
        r3co = sum(w.get("rec_co", 0) for w in win if w); r3 = sum(w.get("rec_amt", 0) for w in win if w)
        if not v or not v.get("end_bal"):
            for k in out: out[k].append(None)
            continue
        b = v["end_bal"]; bb = v.get("beg_bal", 0)
        out["bal"].append(_g(b, 5)); out["n"].append(int(v.get("n", 0))); out["trusts"].append(int(v.get("trusts", 0)))
        out["dq30"].append(_g(v.get("dq30_bal", 0) / b)); out["dq60"].append(_g(v.get("dq60_bal", 0) / b))
        out["gross_loss"].append(_g(v.get("gross_co", 0) * 12 / bb) if bb else None)
        out["net_loss"].append(_g((v.get("rec_co", 0) - v.get("rec_amt", 0)) * 12 / v["rec_beg"]) if v.get("rec_beg") else None)
        out["recovery_3m"].append(_g(r3 / r3co) if r3co else None)
        out["fico"].append(_g(v["fico_w"] / v["fico_bal"]) if v.get("fico_bal") else None)
        out["new_repos"].append(int(v["new_repos"]) if v.get("repo_trusts") else None)
        out["repo_rate"].append(_g(v.get("new_repos", 0) * 12 / v["repo_base_n"]) if v.get("repo_base_n") else None)
        out["avg_proceeds"].append(_g(v["sold_amt"] / v["sold_n"]) if v.get("sold_n") else None)
    return out

def lease_series(m, months):
    out = {k: [] for k in ("val", "n", "dq60", "turn_in", "ret_gain", "ret_proc_avg", "repos", "repo_rate")}
    for p in months:
        v = m.get(p)
        if not v or not v.get("end_val"):
            for k in out: out[k].append(None)
            continue
        ev = v.get("ev_trusts", 0) >= 0.8 * v.get("trusts", 1); ends = v.get("t_payoff", 0) + v.get("t_return", 0)
        out["val"].append(_g(v["end_val"], 5)); out["n"].append(int(v.get("n", 0))); out["dq60"].append(_g(v.get("dq60_val", 0) / v["end_val"]))
        out["turn_in"].append(_g(v["t_return"] / ends) if ev and ends and v.get("t_return") else None)
        out["ret_gain"].append(_g((v["ret_proc"] - v["ret_base"]) / v["ret_base"]) if ev and v.get("ret_base") else None)
        out["ret_proc_avg"].append(_g(v["ret_proc"] / v["ret_sold"]) if ev and v.get("ret_sold") else None)
        out["repos"].append(int(v.get("t_repo", 0)) if ev else None)
        out["repo_rate"].append(_g(v.get("t_repo", 0) * 12 / v["ev_base_n"]) if ev and v.get("ev_base_n") else None)
    return out

def for_page(path):
    """Compact long-history block for data.json."""
    if not os.path.exists(path): return None
    h = json.load(open(path)); lm = h["loan_months"]; sm = h["lease_months"]
    segs = {g: loan_series(h["loans"][g], lm) for g in ("All", "Subprime", "Near-prime", "Prime") if g in h["loans"]}
    iss = {g: loan_series(m, lm) for g, m in h["loans"].items() if g not in ("All", "Subprime", "Near-prime", "Prime", "Motorcycle")}
    ls = {g: lease_series(m, sm) for g, m in h["leases"].items()}
    return dict(months=lm, segments=segs, issuers=iss, seg_of=h.get("seg_of", {}), lease_months=sm, leases=ls)

def main(aggdir, out):
    idx = index(aggdir, aggdir.rstrip("/") + "_index.json")
    by_cik = defaultdict(dict)
    for acc, v in idx.items():
        if not v or not v[1]: continue
        cik, p, kind, trust, filed = v
        cur = by_cik[(cik, kind)].get(p)
        if not cur or filed > cur[1]: by_cik[(cik, kind)][p] = (acc, filed, trust)
    loans = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))   # group -> month -> sums
    lease = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    seg_of = {}
    for (cik, kind), per in by_cik.items():
        trust = next(iter(per.values()))[2]
        files = {p: json.load(open(os.path.join(aggdir, acc + ".json"))) for p, (acc, _, _) in per.items()}
        if kind == "autolease":
            shelf = leases.shelf_of(trust)
            for p, c in lease_trust(files, shelf):
                for g in (shelf, "All"):
                    for k, v in c.items(): lease[g][p][k] += v
        else:
            name, seg = issuer_of(trust)
            if not name: continue
            seg_of[name] = seg
            for p, c in loan_trust(files, 0.04 if seg == "Subprime" else 0.01):
                for g in ([name, seg, "All"] if seg != "Motorcycle" else [name, seg]):
                    for k, v in c.items(): loans[g][p][k] += v
        del files
    def months_of(groups, min_trusts=20):
        cnt = {p: v["trusts"] for p, v in groups["All"].items()}
        ms = sorted(p for p in cnt if cnt[p] >= min_trusts)   # 2017 starts with a handful of new trusts
        while len(ms) > 2 and cnt[ms[-1]] < 0.6 * cnt[ms[-2]]: ms.pop()   # newest month still filling in
        return ms
    new_l = {g: {p: dict(v) for p, v in m.items()} for g, m in loans.items()}
    new_s = {g: {p: dict(v) for p, v in m.items()} for g, m in lease.items()}
    if os.path.exists(out):
        # keep months older than what the saved filings can recompute; a window's first two months lack the
        # prior-month comparisons, so those also come from the saved history
        old = json.load(open(out))
        for key, new in (("loans", new_l), ("leases", new_s)):
            allp = sorted({p for m in new.values() for p in m})
            if not allp: continue
            keep_before = allp[min(2, len(allp) - 1)]
            for g, m in old.get(key, {}).items():
                tgt = new.setdefault(g, {})
                for p, v in m.items():
                    if p < keep_before: tgt[p] = v
        seg_of = {**old.get("seg_of", {}), **seg_of}
    loans = {g: {p: defaultdict(float, v) for p, v in m.items()} for g, m in new_l.items()}
    lease = {g: {p: defaultdict(float, v) for p, v in m.items()} for g, m in new_s.items()}
    res = dict(loan_months=months_of(loans), lease_months=months_of(lease, 10), seg_of=seg_of, loans=new_l, leases=new_s)
    if os.path.dirname(out): os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(res, open(out, "w"), separators=(",", ":"))
    print("loan months", res["loan_months"][0], "→", res["loan_months"][-1], "| lease months", res["lease_months"][0], "→", res["lease_months"][-1],
          "| groups", len(loans), len(lease))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
