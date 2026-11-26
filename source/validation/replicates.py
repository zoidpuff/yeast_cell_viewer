"""Compare the validation results of replicate builds (same commit, different YC_SEED).

  python validation/replicates.py RUN_A RUN_B RUN_C [...]   (run folders under runs/)
Flattens every numeric leaf of work/validation/*.json, work/results/wholecell3d_validation.json and work/yc3d/*.json,
reports how many are identical across seeds, and writes all varying ones with mean, SD and CV to
<first run>/../replicates_<names>.tsv; prints the largest relative spreads and a fixed list of headline keys.
"""
import os, sys, json, glob
import numpy as np
import pandas as pd

RUNS = os.environ.get("YC_RUNS", os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../runs")))


def flat(o, pre=""):
    out = {}
    if isinstance(o, dict):
        for k, v in o.items():
            out.update(flat(v, f"{pre}.{k}" if pre else str(k)))
    elif isinstance(o, list):
        if len(o) <= 50:
            for i, v in enumerate(o):
                out.update(flat(v, f"{pre}[{i}]"))
    elif isinstance(o, (int, float)) and not isinstance(o, bool) and np.isfinite(o):
        out[pre] = float(o)
    return out


def collect(run):
    w = f"{RUNS}/{run}/work"
    files = sorted(glob.glob(f"{w}/validation/*.json")) + [f"{w}/results/wholecell3d_validation.json"] + sorted(glob.glob(f"{w}/yc3d/*.json"))
    d = {}
    for f in files:
        if not os.path.exists(f) or f.endswith(("MANIFEST.json", "geometry.json")):
            continue
        try:
            o = json.load(open(f))
        except Exception:
            continue
        d.update({f"{os.path.basename(f)[:-5]}:{k}": v for k, v in flat(o).items()})
    return d


def main():
    runs = sys.argv[1:]
    D = pd.DataFrame({r: collect(r) for r in runs})
    D = D.dropna()
    same = (D.max(1) - D.min(1)).abs() <= 1e-12 * (1 + D.abs().max(1))
    V = D[~same].copy()
    V["mean"] = V[runs].mean(1); V["sd"] = V[runs].std(1, ddof=1)
    V["cv"] = (V.sd / V["mean"].abs().replace(0, np.nan)).abs()
    out = f"{RUNS}/replicates_{'_'.join(runs)}.tsv"
    V.sort_index().to_csv(out, sep="\t")
    print(f"{len(D)} numeric results in all runs; {int(same.sum())} identical; {len(V)} vary -> {out}")
    keys = ["placed_share", "ribosome", "tight", "collided", "in_chains", "hic", "spearman", "auroc", "rmse", "top1", "endo",
            "vesicles", "boeke", "abp1", "transit"]
    sel = V[[any(k in i.lower() for k in keys) for i in V.index]]
    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 90)
    print(sel[runs + ["mean", "sd"]].round(4).head(80).to_string())


if __name__ == "__main__":
    main()
