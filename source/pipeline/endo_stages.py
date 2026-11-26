"""Endocytic sites through their cycle (2026-11-19; the endocytosis use case of the structural model).

A snapshot of a cell catches its endocytic sites at all stages, each stage in proportion to the time it lasts. Here every
site gets an age t (seconds relative to scission, t = 0) drawn uniformly over the site's lifetime, as a steady state with
a constant initiation rate gives, and everything at the site follows from t through measured average trajectories:
  Picco et al. 2015 eLife 4:e04535, Supplementary file 1: molecule numbers n(t) and centroid positions x(t) of Sla2,
  Sla1, End3, Las17, Myo5, Arc18 (Arp2/3), Abp1, Act1 (GFP-Act1 reporter) and Rvs167, aligned to scission.
  - invagination depth = the coat's inward movement since before actin arrived (Sla1 centroid, x(t) - x(T_FLAT));
    flat before that. Kukulski et al. 2012 relate coat movement to invagination length (assumption: equal)
  - actin subunits = Act1 reporter n(t) scaled to ACTIN_PEAK total actin at the peak (Picco 2015: ~3,000)
  - Arp2/3 complexes = Arc18 n(t); capping protein from the patch's filaments (actin_patches)
  - Sla2, Sla1, End3, Las17, Myo5 = their n(t); Rvs161/Rvs167 heterodimers = Rvs167 n(t)
Released vesicles (t > 0, until Abp1 leaves at T_POST): a sphere of radius VES_R in the cytosol at the coat's centroid
depth (Sla1 x(t) - x0), carrying the coat and inside the actin network that stays rooted at the plasma-membrane site
(its patch grows from the flat site there); Rvs is gone with the tube. Snapshot counts of Sla1 and Abp1 include them.
Sites younger than the late coat (before Sla2 arrives, T_LATE) carry only the early coat (2026-11-19): Ede1 and Syp1,
EARLY_PER_SITE each, in a disk of radius 61 nm on the flat membrane (Ede1 outer radius 60.8 nm early; Mund et al. 2018);
they stay on late sites until actin arrives (T_FLAT; assumption). The per-site numbers are derived (unchecked): the
model's copies minus the free cytoplasmic pool (FCS, Boeke et al. 2014: Ede1 138 nM, Syp1 45 nM, in 18.4 um3 of cytosol),
over the ~48 sites that carry them. Boeke 2014 is also a test (validation/literature_checks.py): Ede1 and Syp1 are taken
out of that test while this module is on.
Numbers of sites: RATE_PER_UM2 x plasma-membrane area x lifetime (see SITES_NOTE).
"""
import os, functools
import numpy as np
import pandas as pd

from config import DATA, WORK

PICCO_XLS = f"{DATA}/validation/literature/endocytosis/picco2015/supplement/elife04535s001.xls"
T_LATE = -25.0          # s: Sla2 (C-terminal tag) first point of its average trajectory (Picco 2015: -25.01 s)
T_POST = 5.8           # s: last point of the Abp1 trajectory (actin network gone): the vesicle stage ends
VES_R = 22.5           # nm, released vesicle (6,400 nm2 of membrane = a 45 nm sphere; cell3d ENDO notes)
T_FLAT = -8.0           # s: before this the coat has not moved (actin arrives ~ -7.4 s, Abp1 first point -7.36 s)
T_EARLY = 28.0          # s of early phase before T_LATE (Ede1 mean lifetime 52.7 s, Peng 2015, minus the ~25 s it overlaps
                        # the late coat; assumption until site_counts/ is checked)
ACTIN_PEAK = 3000       # actin subunits at the peak (Picco 2015, total actin estimated from the GFP-Act1 reporter)
RATE_PER_UM2 = 0.541 / 23.2   # endocytic events per s per um2 of plasma membrane: Sla1 site density in unbudded cells
                        # (0.541 per um2, 95% CI 0.47-0.61; Kozak & Kaksonen 2022 eLife, doi 10.7554/elife.72865, Fig 6C source
                        # data) over the Sla1 lifetime in the same data (23.2 s); 24 C, SD-Trp, not BY4741/YPD. ~1.1 events/s
                        # for 47 um2 (published estimates ~1/s, Day 2018; 1.67/s, Layton 2011). An input: the Sla1 site count
                        # is therefore not a test; other markers (Abp1/Sla1 0.56-0.63, Pedersen 2020; actin patches 17-22 per
                        # cell, Karpova 1998, Planade 2019) are (site_counts/site_counts.tsv)
SITES_NOTE = "Kozak & Kaksonen 2022 density / Sla1 lifetime"
ON = True                 # switch: sites at stages of the cycle (False: build-W behaviour, equal patches, uniform depths)
SITES_F = f"{WORK}/results/inventory/endocytic_sites.csv"   # written in s1, read in s2 and s3
ACTIN_MIN = 100           # sites with fewer actin subunits get no patch (and no ribosome exclusion zone)
EARLY_PER_SITE = {"EDE1": 130.0, "SYP1": 53.0}
RVS_BY_DEPTH = (1.2, 30.0)   # 2026-11-20: Rvs161/167 dimers per nm of depth beyond 30 nm, from the coupled cycle of the
                             # endocytosis sub-project (16 runs at 200 and 280 membrane segments: Rvs peak ~1.2 per nm,
                             # 125 at ~130 nm; README result 8). Replaces the Picco Rvs167 time curve, which asks for Rvs on
                             # tubes too short to hold it (ES8: 141 of 433 placed). A use of the simulation in the snapshot.
PROTEINS = {"SLA2": "Sla2 Cterm", "SLA1": "Sla1", "END3": "End3", "LAS17": "Las17", "MYO5": "Myo5", "ARC18": "Arc18",
            "ABP1": "Abp1", "ACT1": "Act1", "RVS167": "Rvs167"}


@functools.lru_cache(maxsize=1)
def trajectories():
    """{protein name as in the supplement: DataFrame(t, x, n)} from Picco 2015 Supplementary file 1"""
    d = pd.read_excel(PICCO_XLS, header=None)
    num = lambda v: pd.to_numeric(v, errors="coerce")
    rows, cur = [], None
    for _, r in d.iterrows():
        a = r[0]
        if isinstance(a, str) and a.strip() and a.strip()[0].isalpha() and not a.startswith("t ("):
            cur = a.strip(); continue
        if cur is None or (isinstance(a, str) and a.startswith("t (")) or pd.isna(num(a)):
            continue
        rows.append(dict(protein=cur, t=float(num(r[0])), x=float(num(r[2])), n=float(num(r[4]))))
    t = pd.DataFrame(rows)
    return {p: g.sort_values("t").reset_index(drop=True) for p, g in t.groupby("protein")}


def _curve(key):
    tr = trajectories()
    names = [k for k in tr if k.lower().replace("-", " ").startswith(key.lower().split()[0])]
    if key.lower().endswith("cterm"):
        names = [k for k in names if "c" in k.lower().split()[-1] or "terminal" not in k.lower()] or names
    return tr[sorted(names, key=len)[0]] if names else None


def n_at(gene, t):
    """molecules of a protein at a site of age t (0 outside its measured window); Rvs167 from the depth at t"""
    if gene == "RVS167" and RVS_BY_DEPTH:
        return 0.0 if t > 0 else max(0.0, RVS_BY_DEPTH[0] * (depth_at(t) - RVS_BY_DEPTH[1]))
    if gene in EARLY_PER_SITE:
        return EARLY_PER_SITE[gene] if t < T_FLAT else 0.0
    c = _curve(PROTEINS[gene])
    if c is None:
        return 0.0
    v = np.interp(t, c.t, c.n.clip(lower=0), left=0.0, right=0.0)
    if gene == "ACT1":
        v = v * ACTIN_PEAK / max(c.n.max(), 1e-9)
    return float(v)


def depth_at(t):
    """invagination depth (nm) at age t: the Sla1 centroid's inward movement since T_FLAT"""
    c = _curve("Sla1")
    x0 = float(np.interp(T_FLAT, c.t, c.x))
    return float(max(0.0, np.interp(min(t, c.t.max()), c.t, c.x) - x0)) if t > T_FLAT else 0.0


def sample(area_um2, seed=7):
    """ages of the sites of a cell with this plasma-membrane area: late sites (T_LATE..0) and early sites"""
    rng = np.random.default_rng(seed)
    lam_late = RATE_PER_UM2 * area_um2 * (-T_LATE); lam_early = RATE_PER_UM2 * area_um2 * T_EARLY
    n_late = int(round(lam_late)); n_early = int(round(lam_early))       # expected numbers (no Poisson noise: one cell)
    n_late = int(round(RATE_PER_UM2 * area_um2 * (T_POST - T_LATE)))        # late coat to the end of the vesicle stage
    late = np.sort(rng.uniform(T_LATE, T_POST, n_late))[::-1]
    early = rng.uniform(T_LATE - T_EARLY, T_LATE, n_early)
    return late, early


def site_table(area_um2, seed=7):
    late, early = sample(area_um2, seed)
    rows = [dict(t=float(t), stage="vesicle" if t > 0 else "late", depth=depth_at(t),
                 **{g: (0.0 if (g == "RVS167" and t > 0) else n_at(g, t)) for g in PROTEINS}) for t in late]
    rows += [dict(t=float(t), stage="early", depth=0.0, **{g: 0.0 for g in PROTEINS}) for t in early]
    for r in rows:
        r.update({g: n_at(g, r["t"]) for g in EARLY_PER_SITE})
    return pd.DataFrame(rows)


def write(area_um2, log=print):
    s = site_table(area_um2)
    os.makedirs(os.path.dirname(SITES_F), exist_ok=True); s.to_csv(SITES_F, index=False)
    late = s[s.stage != "early"]
    log(f"endocytic sites (endo_stages): {len(s)} in a {area_um2:.1f} um2 plasma membrane at {RATE_PER_UM2 * area_um2:.2f} "
        f"events/s ({SITES_NOTE}): {len(late)} with the late coat, {(late.ACT1 >= ACTIN_MIN).sum()} with actin, "
        f"{(late.depth > 10).sum()} invaginated > 10 nm (deepest {late.depth.max():.0f} nm), {(late.RVS167 >= 1).sum()} with Rvs; "
        f"{(s.stage == 'vesicle').sum()} released vesicles; {(s.stage == 'early').sum()} early (Ede1/Syp1 only); "
        f"{(s.EDE1 > 0).sum()} with the early coat; actin in patches {late.ACT1.sum():.0f}")
    return s


def read():
    return pd.read_csv(SITES_F)


if __name__ == "__main__":
    tr = trajectories()
    print({k: (round(v.t.min(), 1), round(v.t.max(), 1), round(v.n.max())) for k, v in tr.items()})
    s = site_table(47.4)
    pd.set_option("display.width", 200)
    print(s.round(1).to_string(index=False))
    print("sites:", len(s), "late", (s.stage == "late").sum(), "with actin", (s.ACT1 > 50).sum(), "invaginated (>10 nm)", (s.depth > 10).sum(),
          "| actin total", round(s.ACT1.sum()), "| Rvs167 total", round(s.RVS167.sum()))
