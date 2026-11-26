"""Ubiquitin in the cell (roadmap of explicit states, phase 3; 2026-11-22).

Stage 1, the pool. Until this round the model placed UBI4 as its uncleaved precursor: ~22,000 copies of a 42.8 kDa
chain of five ubiquitins, and no free ubiquitin. In the cell every ubiquitin gene makes a fusion that is cut after G76
of each ubiquitin repeat (Ozkaynak et al. 1987 EMBO J 6:1429): RPS31 (eS31) and RPL40A/B (eL40) carry one N-terminal
ubiquitin each, UBI4 five head-to-tail. processing.py now books the ribosomal proteins without their ubiquitin and
UBI4 as one ubiquitin; this module sets how many free ubiquitins there are.

How many: there is no absolute measurement of total ubiquitin in yeast (survey of 2026-11-18, explicit_states 8a).
Proteomics cannot give it: the four genes share the ubiquitin peptides, and the UBI4 numbers differ 30-fold between
studies. The supply can: every ribosome made brings two ubiquitins (eS31 and eL40), and UBI4 is a stress gene that
log-phase cells do without (ubi4 deletion grows normally, Finley et al. 1987 Cell 48:1035). In balanced growth with
stable ribosomes, ubiquitin made at 2 x mu x N_ribosomes and lost at k (degradation) + mu (dilution) gives
  N_Ub = 2 x N_ribosomes x mu / (mu + k)
with mu = ln2 / DOUBLING_H and k = ln2 / UB_HALF_LIFE_H. Hanna et al. 2003 (Mol Cell Biol 23:9251) measured "t1/2 = 2 h"
in yeast; Swaminathan et al. 1999 call ubiquitin long-lived (k = 0 would double the pool). Both bounds are reported;
the measured half-life is used. At the model's ~254,000 ribosomes: ~0.26 million (stable: ~0.51 million).

Where: nucleus and cytosol at equal concentration (UniProt "Cytoplasm. Nucleus."; a 8.6 kDa protein passes the pores
freely). CYCLoPs is not used for UBI4: a C-terminal GFP on the polyubiquitin precursor is cut off after the last G76 by
the same processing that frees ubiquitin, so the image shows free GFP (our reasoning, not a measured fact).

Stage 2, conjugates (assign_conjugates, called in s1 before heterodimers and homo-oligomers). Polyubiquitin chains
on substrates, as one rigid ingredient per substrate gene: the substrate, its first ubiquitin as Boltz-2 placed it on
the best-supported lysine, and K48-linked ubiquitins 2-4 (scripts/prep_ub_conjugates.py -> data/ub_conjugates).
  - How many: Xu et al. 2009 (Cell 137:133) measured 7.3 pmol K48 linkages per mg protein in log-phase yeast, 29.1% of
    all Ub-Ub linkages; at the model's protein mass that is ~16,000 K48 and ~54,000 linkages per cell (an input now,
    no longer a test). All but K63 (16.3%; endocytic cargo, ribosomes, DNA repair) are taken as degradation chains of
    CHAIN_LEN ubiquitins (Thrower et al. 2000 EMBO J: four is the minimal proteasome signal; the length is an
    assumption): ~15,000 conjugated substrate copies.
  - On which proteins: in proportion to the ubiquitin-dependent degradation load, copies x Noor 2026 degradation-only
    rate x the protein's nucleus-plus-cytosol share (matrix, lumen and wall proteins are degraded by other proteases).
    Held-out support: in the untreated ubiquitinome of Iesmantavicius 2014, diGly/iBAQ scales with k_deg with a log-log
    slope of 0.99 (0.74-1.24; turnover ub_occupancy/).
  - Placed: soluble proteins with a model (81% of the load). Membrane proteins (9%) and proteins without a Boltz model
    or a known site (10%) are counted but not drawn; their ubiquitin stays in the free pool (a gap).
  - Copies come out of the protein's monomer pool where it has one; otherwise (ribosomal proteins, histones: their
    assembled copies are stable) they are added as orphan subunits, which is what such proteins are degraded as.
  - Where: the substrate's nucleus/cytosol shares.
"""
import os, re, json
import numpy as np
import pandas as pd

ON = True
POLYUB_ACC = "P0CG63"          # UBI4; carries the free-ubiquitin pool in the inventory
UB_PER_RIBOSOME = 2            # eS31 + eL40, each made with one N-terminal ubiquitin
DOUBLING_H = 1.9               # synthetic glucose medium 1.8-2.0 h (turnover sub-project, literature/turnover/rates.tsv)
UB_HALF_LIFE_H = 2.0           # Hanna et al. 2003; None = stable
POOL = {}                      # filled by set_pool(), logged by s1


def total(n_ribosomes, half_life_h=UB_HALF_LIFE_H):
    mu = np.log(2) / DOUBLING_H
    k = 0.0 if half_life_h is None else np.log(2) / half_life_h
    return UB_PER_RIBOSOME * n_ribosomes * mu / (mu + k)


def set_pool(df, n_ribosomes):
    """set the copies of the UBI4 row (one ubiquitin each) to the free pool; returns the row mask"""
    m = df.uniprot == POLYUB_ACC
    before = float(df.loc[m, "copies_per_cell"].sum())
    n = total(n_ribosomes)
    df.loc[m, "copies_per_cell"] = n
    df.loc[m, "name"] = "Ubiquitin (free; cleaved from the RPS31, RPL40A/B and UBI4 precursors)"
    POOL.update(free=n, total=n, total_if_stable=total(n_ribosomes, None), ribosomes=float(n_ribosomes),
                ubi4_precursors_before=before, conjugated=0.0)
    return m


CONJ_ON = True
TEMPL_DIR = None               # set from config on first use
XU_K48_PMOL_PER_MG = 7.3       # Xu et al. 2009, log phase
XU_K48_SHARE = 0.291
XU_K63_SHARE = 0.163
CHAIN_LEN = 4
PLDDT_MIN = 50.0               # as the AlphaFold monomers (build_structs.process_af)
SITE_KEEP = 3                  # residues either side of the site kept whatever their pLDDT
UB_MASS = 8556.9               # Da, yeast ubiquitin 1-76
UPS_COMPS = ("cytosol", "nucleoplasm", "nucleolus")
CONJ = {}                      # summary, filled by assign_conjugates


def linkages(protein_pg):
    k48 = XU_K48_PMOL_PER_MG * 1e-12 * protein_pg * 1e-9 * 6.02214e23
    return k48, k48 / XU_K48_SHARE


def _lid(gene):
    return "ubc_" + re.sub(r"[^A-Za-z0-9]+", "_", str(gene)).strip("_")


def assign_conjugates(ing, df, protein_pg, seed=11, log=print):
    """add conjugate ingredients (rigid substrate + chain) and take their ubiquitin from the free pool"""
    from config import DATA, LIB
    import build_structs as bs
    d = f"{DATA}/ub_conjugates"
    t = pd.read_csv(f"{d}/templates.tsv", sep="\t")
    z = np.load(f"{d}/templates.npz")
    sel = pd.read_csv(f"{DATA}/ub_conjugates/selection.tsv", sep="\t").drop_duplicates("uniprot")
    cw_of = {a: json.loads(c) for a, c in zip(df.uniprot, df.comp_weights)}
    ntm_of = dict(zip(df.uniprot, df.n_tm))
    mass_of = dict(zip(df.uniprot, df.mass_da))
    copies_of = dict(zip(df.uniprot, df.copies_per_cell))
    # ubiquitin-dependent load: soluble proteins by their nucleus+cytosol share, membrane proteins in full
    f_ups = np.array([1.0 if ntm_of.get(a, 0) > 0 else sum(cw_of.get(a, {"cytosol": 1.0}).get(c, 0.0) for c in UPS_COMPS)
                      for a in sel.uniprot])
    w = sel.uniprot.map(dict(zip(df.uniprot, df.copies_per_cell))).fillna(0.0).values * sel.rate_per_h.clip(lower=0).values * f_ups
    k48, allk = linkages(protein_pg)
    n_chains = allk * (1 - XU_K63_SHARE) / (CHAIN_LEN - 1)
    exp_ = pd.Series(n_chains * w / w.sum(), index=sel.uniprot.values)
    rng = np.random.default_rng(seed)
    ok = t[t.status == "ok"].drop_duplicates("uniprot").set_index("uniprot")
    i = ing.set_index("ing_id")
    prot_rows = set(ing.ing_id[ing.kind == "protein"])
    rows, n_from_pool, n_orphan, ub_used, placed_exp = [], 0.0, 0.0, 0.0, 0.0
    ing = ing.copy()
    for acc, r in ok.iterrows():
        e = float(exp_.get(acc, 0.0))
        n = int(np.floor(e) + (rng.random() < e - np.floor(e)))
        n = min(n, int(copies_of.get(acc, 0)))
        placed_exp += e
        if n < 1:
            continue
        job = r.job
        sub, pl, rn, ubs = z[f"{job}/sub"], z[f"{job}/plddt"], z[f"{job}/resnum"], z[f"{job}/ub"]
        keep = (pl >= PLDDT_MIN) | (np.abs(rn - int(r.site_mature)) <= SITE_KEEP)
        if keep.sum() < 10:
            keep[:] = True
        X = np.vstack([sub[keep]] + [u for u in ubs]).astype(np.float64)
        K = np.zeros(len(X), np.int8)
        lid = _lid(r.gene)
        bs.save(lid, X - X.mean(0), K, extra=dict(src="conjugate", pdb="", predictor="Boltz-2 + K48 di-ubiquitin template",
                                                 n_ub=np.int32(len(ubs)), substrate_beads=np.int32(keep.sum())))
        cw = {c: v for c, v in cw_of.get(acc, {"cytosol": 1.0}).items() if c in UPS_COMPS}
        zc = sum(cw.values()) or 1.0
        cw = {c: round(v / zc, 4) for c, v in cw.items()} or {"cytosol": 1.0}
        gene = str(r.gene).split(";")[0].strip()
        if gene in prot_rows and float(i.loc[gene, "copies_per_cell"]) >= n:
            ing.loc[(ing.ing_id == gene) & (ing.kind == "protein"), "copies_per_cell"] -= n; n_from_pool += n
        else:
            n_orphan += n
        ub_used += n * len(ubs)
        rows.append(dict(ing_id=lid, label=f"{gene} with a ubiquitin chain ({len(ubs)} Ub, K48)", kind="complex",
                         genes=f"{gene};UBI4", n_subunit_types=2, copies_per_cell=float(n), comp_weights=json.dumps(cw),
                         mass_da=float(mass_of.get(acc, 0.0)) + len(ubs) * UB_MASS, pdb="", oligomer_n=1, uniprot="", n_tm=0))
    u = ing.ing_id == "UBI4"
    if u.any():
        ing.loc[u, "copies_per_cell"] = max(0.0, float(ing.loc[u, "copies_per_cell"].iloc[0]) - ub_used)
    POOL["conjugated"] = ub_used; POOL["free"] = POOL.get("total", 0.0) - ub_used
    n_conj = sum(r["copies_per_cell"] for r in rows)
    CONJ.update(k48_linkages=k48, all_linkages=allk, chains_wanted=n_chains, chains_placed_expected=placed_exp,
                conjugates=n_conj, conjugate_types=len(rows), ub_in_chains=ub_used, from_monomer_pool=n_from_pool,
                orphans=n_orphan, ups_degradations_per_s=float(w.sum()) / 3600.0, mean_time_as_conjugate_s=n_chains / max(float(w.sum()) / 3600.0, 1e-9))
    log(f"ubiquitin conjugates (ubiquitin.py): Xu 2009 linkages {allk:,.0f} ({k48:,.0f} K48) -> {n_chains:,.0f} degradation "
        f"chains of {CHAIN_LEN}; {n_conj:,.0f} placed on {len(rows)} soluble substrates (expected {placed_exp:,.0f}; the rest are "
        f"on membrane proteins or proteins without a model), {n_from_pool:,.0f} from monomer pools, {n_orphan:,.0f} orphans; "
        f"{ub_used:,.0f} ubiquitins in chains, free {POOL['free']:,.0f}")
    return pd.concat([ing, pd.DataFrame(rows)], ignore_index=True)
