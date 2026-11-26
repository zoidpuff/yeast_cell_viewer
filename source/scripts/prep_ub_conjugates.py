"""One-off data preparation for ubiquitin.py stage 2 (2026-11-22): C-alpha templates of ubiquitin-substrate conjugates.

Input: the Boltz-2 conjugates of the turnover sub-project (subprojects/turnover/investigations/turnover/ub_conjugates:
conjugates.tsv, selection.tsv, models/<job>.cif, results/plddt/<job>.npz). For every first-site model of a protein
without transmembrane segments:
  - substrate C-alpha positions (chain B, mature numbering), their pLDDT, and the site's index
  - ubiquitin 1 = chain A as Boltz placed it (G76 bonded to the site's NZ)
  - ubiquitins 2..CHAIN_LEN: K48 links, each from the closed K48 di-ubiquitin 1AAR (bovine; chain A G76 -> chain B K48;
    yeast ubiquitin differs at 3 of 76 residues): chain B superposed on the previous ubiquitin by its 76 C-alphas, chain
    A taken as the next. If the new ubiquitin comes closer than CLASH nm (C-alpha to C-alpha) to the substrate or an
    earlier ubiquitin, the same is tried with 3M3J (a second K48 di-ubiquitin crystal form). If both clash (usual for
    the first link: Boltz docks ubiquitin 1 on the substrate by the same I44 face the closed interface uses), an open
    conformer: the next ubiquitin rotated at random about its G76, placed 0.6 nm out from the previous K48, the first
    clear orientation of up to 400 (K48 chains are conformational ensembles, Castaneda et al. 2016; closed and open
    forms both occur). If none is clear the chain stops there (n_ub records the length reached)
Output: pipeline/data/ub_conjugates/templates.npz (one entry per job) and templates.tsv.

  python scripts/prep_ub_conjugates.py
"""
import os, sys, gzip
import numpy as np
import pandas as pd
import gemmi
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(f"{HERE}/..")
SRC = os.path.abspath(f"{ROOT}/../subprojects/turnover/investigations/turnover/ub_conjugates")
DATA = f"{ROOT}/pipeline/data"
PDB = os.environ.get("YC_PDB", os.path.abspath(f"{ROOT}/../yeast_cell_dev_bundle/work/pdb"))
OUT = f"{DATA}/ub_conjugates"
CHAIN_LEN = 4
CLASH = 0.45          # nm, C-alpha to C-alpha
TEMPLATES = ("1AAR", "3M3J")


def ca(chain):
    xs, ns = [], []
    for r in chain:
        a = r.find_atom("CA", "*")
        if a is not None:
            xs.append([a.pos.x / 10, a.pos.y / 10, a.pos.z / 10]); ns.append(r.seqid.num)
    return np.array(xs), np.array(ns)


def kabsch(P, Q):
    pc, qc = P.mean(0), Q.mean(0)
    H = (P - pc).T @ (Q - qc); U, S, Vt = np.linalg.svd(H); d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    return R, qc - pc @ R.T


def di_templates():
    out = []
    for pid in TEMPLATES:
        st = gemmi.read_structure(f"{PDB}/{pid}-assembly1.cif.gz"); st.remove_ligands_and_waters()
        dist, _ = ca(st[0]["A"]); prox, pn = ca(st[0]["B"])
        dn = ca(st[0]["A"])[1]
        # common residues 1..76 (3M3J chain B lacks one)
        keep = np.isin(pn, np.arange(1, 77))
        out.append((pid, prox[keep], pn[keep], dist, dn))
    return out


def _rot(rng):
    q = rng.normal(size=4); q /= np.linalg.norm(q); w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def extend(ub1, sub, tpl, rng):
    """ubiquitins of the chain (C-alpha arrays, 76 each) and how each link was made ('closed' or 'open')"""
    ubs, how = [ub1], []
    ref = tpl[0][3]                       # free ubiquitin C-alphas (1AAR chain A), for open conformers
    ref_c = ref - ref[75]                 # about its G76 C-alpha
    for _ in range(CHAIN_LEN - 1):
        prev = ubs[-1]
        others = np.vstack([sub] + ubs[:-1]) if len(ubs) > 1 else sub
        new = None
        for pid, prox, pn, dist, dn in tpl:            # closed K48 di-ubiquitin geometry where it fits
            R, t = kabsch(prox, prev[pn - 1])
            cand = dist @ R.T + t
            if len(cand) == 76 and cKDTree(others).query(cand)[0].min() >= CLASH:
                new, h = cand, "closed:" + pid; break
        if new is None:                                 # open conformer: G76 next to K48, any orientation that is clear
            out = prev[47] - prev.mean(0); out /= np.linalg.norm(out)
            anchor = prev[47] + 0.6 * out
            allx = np.vstack([others, prev])
            tree = cKDTree(allx)
            for _ in range(400):
                cand = ref_c @ _rot(rng).T + anchor
                d = tree.query(cand[:72])[0]                # the C-terminal tail (72-76) runs to the link
                if d.min() >= CLASH:
                    new, h = cand, "open"; break
        if new is None:
            break
        ubs.append(new); how.append(h)
    return ubs, how


def main():
    os.makedirs(OUT, exist_ok=True)
    c = pd.read_csv(f"{SRC}/conjugates.tsv", sep="\t")
    s = pd.read_csv(f"{SRC}/selection.tsv", sep="\t").drop_duplicates("job").set_index("job")
    u = pd.read_csv(f"{DATA}/uniprot_yeast.tsv", sep="\t")
    u.columns = ["uniprot", "reviewed", "orf", "gene", "length", "mass_da", "cc", "go_cc", "tm", "subunit", "name"]
    ntm = dict(zip(u.uniprot, u.tm.fillna("").str.count("TRANSMEM")))
    c = c[(c.site_choice == 1) & c.model.notna()]
    tpl = di_templates()
    rng = np.random.default_rng(48)
    arr, rows = {}, []
    for r in c.itertuples():
        if ntm.get(r.uniprot, 0) > 0:
            rows.append(dict(job=r.job, gene=r.gene, uniprot=r.uniprot, status="membrane")); continue
        path = f"{SRC}/models/{r.job}.cif"
        if not os.path.exists(path):
            rows.append(dict(job=r.job, gene=r.gene, uniprot=r.uniprot, status="no_model")); continue
        st = gemmi.read_structure(path)
        ub, _ = ca(st[0]["A"]); sub, sn = ca(st[0]["B"])
        pl = np.load(f"{SRC}/results/plddt/{r.job}.npz")["plddt"]
        pl_sub = pl[len(ub):len(ub) + len(sub)]
        pl_sub = pl_sub * (100.0 if pl_sub.max() <= 1.0 else 1.0)
        site = int(r.site_mature)
        ubs, how = extend(ub, sub, tpl, rng)
        key = r.job
        arr[f"{key}/sub"] = sub.astype(np.float32); arr[f"{key}/plddt"] = pl_sub.astype(np.float32)
        arr[f"{key}/resnum"] = sn.astype(np.int32); arr[f"{key}/ub"] = np.array(ubs, np.float32)
        rows.append(dict(job=key, gene=r.gene, uniprot=r.uniprot, status="ok", site_mature=site, n_ub=len(ubs),
                         links=",".join(how), n_sub=len(sub), pair_iptm=r.pair_iptm, quality=r.quality, load_rank=r.load_rank,
                         weight_per_h=float(s.loc[key, "weight_per_h"]) if key in s.index else np.nan,
                         copies=float(s.loc[key, "copies"]) if key in s.index else np.nan))
    t = pd.DataFrame(rows)
    np.savez_compressed(f"{OUT}/templates.npz", **arr)
    t.to_csv(f"{OUT}/templates.tsv", sep="\t", index=False)
    ok = t[t.status == "ok"]
    print(f"{len(ok)} soluble conjugate templates ({(t.status == 'membrane').sum()} membrane proteins skipped, "
          f"{(t.status == 'no_model').sum()} without a model); chain length reached: {ok.n_ub.value_counts().sort_index().to_dict()}; "
          f"links closed {ok.links.str.count('closed').sum()}, open {ok.links.str.count('open').sum()}")


if __name__ == "__main__":
    main()
