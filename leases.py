"""Summarize auto lease trusts (ABS-EE, Schedule AL Item 4) for the dashboard.

Termination and charge-off events are matched lease by lease against the trust's prior-month
filing, so each payoff, turn-in, repossession and vehicle sale is counted once, in the month it
first appears.
"""
import json, glob, os, re
from collections import defaultdict

SHELVES = [(r"gm financial", "GM Financial (GMALT)"), (r"ford credit", "Ford Credit (FORDL)"), (r"nissan", "Nissan (NALT)"),
           (r"merced", "Mercedes-Benz (MBALT)"), (r"bmw", "BMW (BMWLT)"), (r"volkswagen", "Volkswagen (VWALT)"),
           (r"world omni", "World Omni (WOLS)"), (r"porsche", "Porsche (PILOT)"), (r"hyundai", "Hyundai (HALST)")]

def shelf_of(trust):
    t = trust.lower()
    for pat, name in SHELVES:
        if re.search(pat, t): return name
    return "Other"

def ym(p):
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})", p or "")
    return f"{m.group(3)}-{m.group(1)}" if m else None

def prev_ym(s):
    y, m = map(int, s.split("-")); m -= 1
    if m == 0: y, m = y - 1, 12
    return f"{y}-{m:02d}"

def norm_make(m):
    m = re.sub(r"\s+(Trucks?|Usa|Motors?)$", "", (m or "Unknown").strip().title())
    return {"Gmc": "GMC", "Bmw": "BMW", "Mini": "MINI", "Mercedes Benz": "Mercedes-Benz"}.get(m, m)

SUMS = ["n", "beg_val", "end_val", "dq30_val", "dq60_val", "fico_w", "fico_bal", "base_res", "acq", "new_val"]

def summarize(aggdir, files=None):
    by = {}
    for fn in (files if files is not None else glob.glob(os.path.join(aggdir, "*.json"))):
        try: d = json.load(open(fn))
        except Exception: continue
        if "skip" in d or (d.get("meta") or {}).get("kind") != "autolease": continue
        p = ym(d["meta"]["period_end"])
        if not p: continue
        d["ym"] = p; d["shelf"] = shelf_of(d["filing"]["trust"])
        key = (d["filing"]["cik"], p)
        if key not in by or d["filing"]["filed"] > by[key]["filing"]["filed"]: by[key] = d
    if not by: return None
    trusts = defaultdict(dict)
    for (cik, p), d in by.items(): trusts[cik][p] = d
    cnt = defaultdict(int)
    for (_, p) in by: cnt[p] += 1
    peak = max(cnt.values()); months = sorted(m for m in cnt if cnt[m] >= 0.6 * peak)
    last3 = set(months[-3:])

    agg = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))   # group -> month -> sums
    state = defaultdict(lambda: defaultdict(float)); make = defaultdict(lambda: defaultdict(float))
    my = defaultdict(int); trusts_latest = defaultdict(set)
    for cik, per in trusts.items():
        have = sorted(per)
        # a trust that skipped a month: carry its balances forward (no events) so totals don't dip
        for a_, b_ in zip(have, have[1:]):
            m = prev_ym(b_)
            while m > a_:
                if m not in per: per[m] = dict(per[a_], events=None, filled=True)
                m = prev_ym(m)
        seen_term, sold, charged = set(), set(), set()
        first = True
        for p in sorted(per):
            d = per[p]; T = d["totals"]; S = d["shelf"]
            in_window = p in months
            if in_window:
                for g in (S, "All"):
                    A = agg[g][p]
                    for k in SUMS: A[k] += T.get(k, 0)
                    A["trusts"] += 1
                if p == months[-1]: trusts_latest[S].add(cik)
                if p in last3 and not d.get("filled"):
                    for st, v in d["state"].items(): state[st]["n"] += v.get("n", 0) / len(last3); state[st]["dq60_n"] += v.get("dq60_n", 0) / len(last3)
                    for mk, v in d["make"].items(): make[norm_make(mk)]["n"] += v.get("n", 0) / len(last3)
            if d.get("events") is None: continue
            count = in_window and not first   # events need history: a trust's first month only seeds memory
            if count:
                for g in (S, "All"): agg[g][p]["ev_trusts"] += 1; agg[g][p]["ev_base_n"] += T.get("n", 0)
            for e in d["events"]:
                a, term, zb, proc, base, contract, co, fee, st, mk, year, beg = e
                new_term = term and (a, term) not in seen_term
                # a sale = first month the vehicle's proceeds reach half its residual; later trickles are ignored
                is_sale = proc > 0 and a not in sold and (term != "return" or (base > 0 and proc >= 0.5 * base))
                new_co = co > 0 and a not in charged
                if new_term: seen_term.add((a, term))
                if is_sale: sold.add(a)
                if new_co: charged.add(a)
                if not count: continue
                for g in (S, "All"):
                    A = agg[g][p]
                    if new_term: A["t_" + term] += 1
                    if is_sale and term == "return":
                        A["ret_sold"] += 1; A["ret_proc"] += proc; A["ret_base"] += base; A["ret_contract"] += contract; A["ret_fee"] += fee
                    if is_sale and term == "repo": A["repo_sold"] += 1; A["repo_proc"] += proc
                    if new_co: A["co"] += co; A["co_n"] += 1
                if new_term and term == "repo" and p in last3:
                    state[st]["repos_3m"] += 1; make[norm_make(mk)]["repos_3m"] += 1
                    try:
                        y = int(year)
                        if 1990 < y < 2035: my[y] += 1
                    except (TypeError, ValueError): pass
            first = False

    def series(g):
        out = []
        for p in months:
            A = agg[g].get(p)
            if not A or not A["end_val"]: out.append(None); continue
            has_ev = A["ev_trusts"] >= 0.8 * A["trusts"]
            ends = A["t_payoff"] + A["t_return"]
            out.append(dict(
                ym=p, trusts=int(A["trusts"]), n=int(A["n"]), val=A["end_val"],
                dq30=A["dq30_val"] / A["end_val"], dq60=A["dq60_val"] / A["end_val"],
                fico=A["fico_w"] / A["fico_bal"] if A["fico_bal"] else None,
                residual_pct=A["base_res"] / A["acq"] if A["acq"] else None,
                payoffs=int(A["t_payoff"]) if has_ev else None, returns=int(A["t_return"]) if has_ev else None,
                repos=int(A["t_repo"]) if has_ev else None,
                turn_in=A["t_return"] / ends if has_ev and ends and A["t_return"] else None,  # shelves that never code "return" show no rate
                repo_rate=A["t_repo"] * 12 / A["ev_base_n"] if has_ev and A["ev_base_n"] else None,
                ret_sold=(int(A["ret_sold"])) if has_ev else None, ret_gain=((A["ret_proc"] - A["ret_base"]) / A["ret_base"] if A["ret_base"] else None) if has_ev else None,
                ret_proc_avg=(A["ret_proc"] / A["ret_sold"] if A["ret_sold"] else None) if has_ev else None,
                ret_gain_unit=((A["ret_proc"] - A["ret_base"]) / A["ret_sold"] if A["ret_sold"] else None) if has_ev else None,
                ret_fee_avg=(A["ret_fee"] / A["ret_sold"] if A["ret_sold"] else None) if has_ev else None,
                repo_proc_avg=(A["repo_proc"] / A["repo_sold"] if A["repo_sold"] else None) if has_ev else None,
                gross_credit_loss=A["co"] * 12 / A["beg_val"] if has_ev and A["beg_val"] else None,
                ret_vs_contract=((A["ret_proc"] - A["ret_contract"]) / A["ret_contract"] if A["ret_contract"] else None) if has_ev else None))
        return out

    shelves = []
    for S in sorted(k for k in agg if k != "All"):
        ser = series(S)
        shelves.append(dict(name=S, series=ser, trusts_latest=len(trusts_latest.get(S, ()))))
    shelves.sort(key=lambda x: -((x["series"][-1] or {}).get("val") or 0))
    return dict(months=months, latest=months[-1], all=series("All"), shelves=shelves,
                state=[dict(st=k, **v) for k, v in state.items() if re.match(r"^[A-Z]{2}$", k)],
                make=sorted([dict(make=k, **v) for k, v in make.items()], key=lambda x: -x.get("repos_3m", 0))[:25],
                model_year=[dict(year=k, repos=v) for k, v in sorted(my.items())], repo_months=months[-3:])
