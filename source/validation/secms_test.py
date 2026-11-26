"""Held-out test of assembly states: Swamy et al. 2022 SEC-MS against the model (2026-11-25).

The lab's YPD SEC-MS run is an input (pipeline/secms.py sets oligomer shares from it). Swamy 2022 (Nat Commun; PRIDE
PXD028358; 4 wild-type profiles x 27 fractions, processed by the wholecell framework) is used only here.

Calibration per profile, from the lab's 72 calibrants (masses and subunit accessions; pipeline/data/validation/
secms_2026-11-24/calibration/calibrants.tsv): apex of the median of each calibrant's subunit profiles (each scaled to
its maximum), then a quadratic fit of log10 kDa on the apex fraction, with calibrants more than 2.5 robust SD off
dropped once. A profile is used if its fit keeps >= 20 calibrants and its scatter is <= x2 in mass. Calibrant subunits
are left out of the comparison, so nothing scores itself.

Per protein (non-membrane, measured in >= 6 fractions of a profile): apparent mass = the intensity-weighted median of
the calibrated mass; assembled share = signal at >= sqrt(2) x monomer mass (as secms.py). Averaged over usable profiles.
Model (one build, placed instances): copy-weighted log mass of the assemblies each protein is placed in, and its share
of copies not placed as a monomer. Scores: Spearman of apparent mass with the model's assembly mass (and the partial
given monomer mass), Spearman of the assembled shares, and the mean absolute share difference; for all proteins and
for those this round changed (homolog oligomers, SEC splits).
  python validation/secms_test.py RUN_WORK [RUN_WORK_BEFORE]
"""
import os, sys, json
import numpy as np, pandas as pd
from scipy.stats import spearmanr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, f"{HERE}/../pipeline")
from config import DATA

SW = f"{DATA}/validation/secms_swamy2022/profiles_wt_corrected_intensity.tsv"
LAB = f"{DATA}/validation/secms_2026-11-24"


def calibrate(P, cal, log=print):
    pts = []
    for r in cal.itertuples():
        accs = [a for a in str(r.accessions).split(",") if a in P.index]
        if len(accs) < 1:
            continue
        M = P.loc[accs].to_numpy(float)
        M = M / np.maximum(M.max(1, keepdims=True), 1e-12)
        med = np.median(M, 0)
        if med.max() <= 0:
            continue
        pts.append((float(np.argmax(med) + 1), np.log10(r.mass_kDa), r.calibrant))
    f = np.array([p[0] for p in pts]); y = np.array([p[1] for p in pts])
    c = np.polyfit(f, y, 2); res = y - np.polyval(c, f)
    mad = 1.4826 * np.median(np.abs(res - np.median(res)))
    ok = np.abs(res) <= 2.5 * mad
    c = np.polyfit(f[ok], y[ok], 2); res = y[ok] - np.polyval(c, f[ok])
    sd = float(np.sqrt(np.mean(res ** 2)))
    return c, sd, int(ok.sum())


def model_assembly(work):
    types = json.load(open(f"{work}/yc3d/web/data/library/types.json"))["types"]
    feat = pd.read_parquet(f"{work}/features/protein_features.parquet").reset_index()
    g2a = dict(zip(feat.gene, feat.uniprot)); mono_id = set(feat.gene)
    agg = {}
    for t in types:
        genes = [g.strip() for g in str(t.get("genes") or "").replace("–", ";").split(";") if g.strip()]
        if not genes or t["copies"] <= 0:
            continue
        monomer = t["id"] in mono_id and len(genes) == 1 and not t["id"].endswith("_oligo")
        for g in set(genes):
            a = g2a.get(g)
            if a is None:
                continue
            s = agg.setdefault(a, [0.0, 0.0, 0.0])
            s[0] += t["copies"] * np.log10(max(t["mass"], 1) / 1000); s[1] += t["copies"]
            if not monomer:
                s[2] += t["copies"]
    return {a: (v[0] / v[1], v[2] / v[1]) for a, v in agg.items() if v[1] > 0}


def main():
    works = sys.argv[1:]
    up = pd.read_csv(f"{LAB}/annotation/uniprot_yeast.tsv", sep="\t")
    mass = dict(zip(up["Entry"], up["Mass"] / 1000.0)); tm = set(up.loc[up["Transmembrane"].notna(), "Entry"])
    gene = dict(zip(up["Entry"], up["Gene Names (primary)"]))
    cal = pd.read_csv(f"{LAB}/calibration/calibrants.tsv", sep="\t")
    cal_acc = {a for s in cal.accessions.astype(str) for a in s.split(",")}
    sw = pd.read_csv(SW, sep="\t", index_col="ID")
    prof = sorted({c.split(".F")[0] for c in sw.columns})
    meas = {}
    out = dict(profiles={})
    for p in prof:
        P = sw[[c for c in sw.columns if c.startswith(p + ".F")]]
        c, sd, n = calibrate(P, cal)
        good = n >= 20 and 10 ** sd <= 2.0
        out["profiles"][p] = dict(calibrants=n, scatter_x=round(10 ** sd, 2), used=bool(good))
        if not good:
            continue
        f = np.arange(1, P.shape[1] + 1); logm = np.polyval(c, f)
        for a, row in P.iterrows():
            if a in tm or a in cal_acc or a not in mass:
                continue
            I = np.nan_to_num(row.to_numpy(float))
            if (I > 0).sum() < 6 or I.sum() <= 0:
                continue
            w = I / I.sum(); o = np.argsort(logm); cw = np.cumsum(w[o])
            med = logm[o][min(np.searchsorted(cw, 0.5), len(o) - 1)]
            sh = float(I[logm >= np.log10(mass[a] * np.sqrt(2))].sum() / I.sum())
            meas.setdefault(a, []).append((med, sh))
    S = pd.DataFrame([dict(acc=a, sec_logm=np.mean([v[0] for v in vs]), sec_share=np.mean([v[1] for v in vs]),
                           mono_logm=np.log10(mass[a])) for a, vs in meas.items()]).set_index("acc")
    out["proteins_measured"] = int(len(S))
    for w in works:
        mod = model_assembly(w)
        d = S.join(pd.DataFrame({a: dict(model_logm=v[0], model_share=v[1]) for a, v in mod.items()}).T, how="inner").astype(float)
        R = d[["sec_logm", "model_logm", "mono_logm"]].rank(); C = R.corr().values
        part = (C[0, 1] - C[0, 2] * C[1, 2]) / np.sqrt((1 - C[0, 2] ** 2) * (1 - C[1, 2] ** 2))
        res = dict(n=int(len(d)), spearman_mass=float(spearmanr(d.sec_logm, d.model_logm).statistic), partial_given_monomer=float(part),
                   spearman_share=float(spearmanr(d.sec_share, d.model_share).statistic),
                   mean_abs_share_diff=float((d.sec_share - d.model_share).abs().mean()),
                   model_share_mean=float(d.model_share.mean()), sec_share_mean=float(d.sec_share.mean()))
        out[os.path.basename(os.path.dirname(w.rstrip("/")))] = res
        d.assign(gene=[gene.get(a) for a in d.index]).to_csv(f"{w}/validation/secms_test_rows.tsv", sep="\t")
    print(json.dumps(out, indent=1))
    if works:
        json.dump(out, open(f"{works[0]}/validation/secms_test.json", "w"), indent=1)


if __name__ == "__main__":
    main()
