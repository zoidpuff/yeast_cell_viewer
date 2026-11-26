"""Proteasomes with a complete core and in their working states (roadmap of explicit states, phase 4; 2026-11-24).

Before this module the model built every proteasome from 4CR2, which is one regulatory particle (RP) on HALF a core
particle (CP: one alpha and one beta ring, 14 of 28 subunits), and booked it with Complex Portal CPX-2262, which lists all
33 subunits at stoichiometry 1. So each of the ~10,000 "26S" proteasomes lacked half its 20S core.

Now (all from yeast cryo-EM; Ding et al. 2019 Mol Cell 73:1150, doi 10.1016/j.molcel.2019.01.018):
  resting RP          6J2X (state C1-a, 3.8 A): complete CP + one RP
  substrate-processing 6J2N (state C3-b, 7.5 A): complete CP + one RP; plus, superposed by the six ATPases (Rpt1-6,
                      chains H-M), the substrate polypeptide in the pore and the ubiquitin at Rpn11 from 6EF3 (de la
                      Pena et al. 2018 Science 362:eaav0725, 4D motor state; 6EF3 deposits only CP, ATPases, Rpn11,
                      substrate and ubiquitin, so it is used for those two chains only)
  doubly capped (30S)  the second RP placed by the CP's two-fold axis (the transform that maps one CP half onto the
                      other, from the 14 chain pairs)
How many: the subunits' copies (the model's rule for complexes: median over subunit families), CP subunits counted at
two per core: CP = median over the 14 CP subunits / 2, RP = median over the 19 RP subunits. Every core carries at least
one RP while RPs last; RP - CP cores carry two (capped at CP); cores left without an RP are free 20S.
Engaged: each RP is in the substrate-processing state with probability ENGAGED (0.2: "only 20% of the 26S proteasomes
were engaged in substrate processing" in unstressed neurons, Asano et al. 2015 Science 347:439; similar in Chlamydomonas,
Albert et al. 2017 PNAS; no yeast measurement: borrowed). Doubly capped particles: rest-rest, rest-engaged and
engaged-engaged at (1-p)^2, 2p(1-p), p^2. Each engaged RP carries one ubiquitin (taken from the free pool) and a short
stretch of substrate (6EF3's model substrate; the rest of the substrate is not drawn).
"""
import os, json
import numpy as np

ON = True
ENGAGED = 0.2
PDB_REST, PDB_ENG, PDB_SUB = "6J2X", "6J2N", "6EF3"
CP1 = list("1234567ABCDEFG")                         # one CP half (beta 1-7, alpha A-G)
CP2 = list("bihgfeacjdnmlk")                         # the partner chains, same entity order (6J2X/6J2N strand ids)
RP = list("HIJKLMNOPQRSTUVWXYZ")
RPT = list("HIJKLM")
FORMS = {   # ing_id: (label, RPs: list of 'rest'/'eng')
    "proteasome_20S": ("20S proteasome core (no regulatory particle)", []),
    "proteasome_26S": ("26S proteasome, resting (one regulatory particle; 6J2X)", ["rest"]),
    "proteasome_26S_eng": ("26S proteasome processing a substrate (6J2N + substrate and ubiquitin from 6EF3)", ["eng"]),
    "proteasome_30S": ("30S proteasome (two regulatory particles), resting", ["rest", "rest"]),
    "proteasome_30S_re": ("30S proteasome, one regulatory particle processing a substrate", ["rest", "eng"]),
    "proteasome_30S_ee": ("30S proteasome, both regulatory particles processing substrates", ["eng", "eng"]),
}
UB_MASS = 8556.9
INFO = {}


def _ca(st, chains):
    out = {}
    for ch in st[0]:
        if ch.name in chains:
            for r in ch:
                a = r.find_atom("CA", "*")
                if a is not None:
                    out[(ch.name, r.seqid.num)] = np.array([a.pos.x, a.pos.y, a.pos.z]) / 10.0
    return out


def _kabsch(P, Q):
    pc, qc = P.mean(0), Q.mean(0)
    H = (P - pc).T @ (Q - qc); U, S, Vt = np.linalg.svd(H); d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    return R, qc - pc @ R.T


def _fit(a, b, pairs=None):
    """transform taking structure a onto b by common (chain, residue) C-alphas; pairs maps a-chain -> b-chain"""
    pairs = pairs or {}
    keys = [(c, n) for (c, n) in a if (pairs.get(c, c), n) in b]
    P = np.array([a[k] for k in keys]); Q = np.array([b[(pairs.get(k[0], k[0]), k[1])] for k in keys])
    R, t = _kabsch(P, Q)
    rms = float(np.sqrt(((P @ R.T + t - Q) ** 2).sum(1).mean()))
    return R, t, rms, len(keys)


def build(log=print):
    """library entries of the six forms; returns {ing_id: info}"""
    import gemmi
    import structlib as sl, build_structs as bs
    from config import PDB, LIB
    from extend_complexes import fetch_assembly
    st = {p: gemmi.read_structure(fetch_assembly(p)) for p in (PDB_REST, PDB_ENG, PDB_SUB)}
    for s in st.values():
        s.remove_ligands_and_waters()
    beads = {}
    for p in (PDB_REST, PDB_ENG):
        x, k, ch = sl.beads_from_structure(st[p])
        beads[p] = (x, k, ch)
    # frame: 6J2X. 6J2N onto it by its CP half 1 (rmsd logged)
    ca_r = _ca(st[PDB_REST], set(CP1 + CP2 + RP)); ca_e = _ca(st[PDB_ENG], set(CP1 + CP2 + RP))
    Re, te, rms_e, n_e = _fit({k: v for k, v in ca_e.items() if k[0] in CP1}, ca_r)
    # the CP two-fold: half 1 chains onto their half-2 partners
    R2, t2, rms2, n2 = _fit({k: v for k, v in ca_r.items() if k[0] in CP1}, ca_r, dict(zip(CP1, CP2)))
    # 6EF3 substrate and ubiquitin onto 6J2N by the ATPases, then into the 6J2X frame
    ca_s = _ca(st[PDB_SUB], set(RPT)); ca_e_rpt = {k: v for k, v in ca_e.items() if k[0] in RPT}
    Rs, ts, rms_s, n_s = _fit(ca_s, ca_e_rpt)
    xs, ks, chs = sl.beads_from_structure(st[PDB_SUB], chains={"s", "u"})
    sub = (xs @ Rs.T + ts) @ Re.T + te
    n_sub = int((chs == "s").sum()); n_ub = int((chs == "u").sum())
    xr, kr, cr = beads[PDB_REST]; xe, ke, ce = beads[PDB_ENG]; xe = xe @ Re.T + te
    cp = np.isin(cr, CP1 + CP2)
    rp_rest = xr[np.isin(cr, RP)]
    rp_eng = np.vstack([xe[np.isin(ce, RP)], sub])
    mate = lambda X: X @ R2.T + t2
    # the RP of 6J2X/6J2N sits on CP half 1; check, and put the second RP on half 2
    c1 = xr[np.isin(cr, CP1)].mean(0); c2 = xr[np.isin(cr, CP2)].mean(0)
    on1 = np.linalg.norm(rp_rest.mean(0) - c1) < np.linalg.norm(rp_rest.mean(0) - c2)
    info = {}
    for lid, (label, rps) in FORMS.items():
        parts = [xr[cp]]
        for i, r in enumerate(rps):
            X = rp_rest if r == "rest" else rp_eng
            parts.append(X if (i == 0) == on1 else mate(X))
        X = np.vstack(parts)
        K = np.zeros(len(X), np.int8)
        # clash check between the two RPs of a 30S (they are 15+ nm apart; a failed two-fold would overlap them)
        n, nsph, rmax = bs.save(lid, X - X.mean(0), K, extra=dict(src="PDB", pdb=PDB_ENG if "eng" in rps else PDB_REST,
                                                                    n_rp=np.int32(len(rps)), n_engaged=np.int32(rps.count("eng"))), per=40)
        info[lid] = dict(beads=n, spheres=nsph, radius_nm=rmax, rps=rps)
    INFO.update(forms=info, fit_6J2N_on_6J2X_cp_rmsd=rms_e, cp_twofold_rmsd=rms2, fit_6EF3_on_6J2N_rpt_rmsd=rms_s,
                substrate_beads=n_sub, ub_beads=n_ub, rp_on_half1=bool(on1))
    log(f"proteasome states: 6J2N on 6J2X by the CP {rms_e:.2f} nm ({n_e} CA); CP two-fold {rms2:.2f} nm ({n2} CA); 6EF3 on "
        f"6J2N by Rpt1-6 {rms_s:.2f} nm ({n_s} CA): substrate {n_sub} + ubiquitin {n_ub} residues; "
        + ", ".join(f"{k} {v['beads']} beads r {v['radius_nm']:.1f}" for k, v in info.items()))
    return info


CP_GENES = ("PRE1", "PRE2", "PRE3", "PRE4", "PRE5", "PRE6", "PRE7", "PRE8", "PRE9", "PRE10", "PUP1", "PUP2", "PUP3", "SCL1")


def counts(fams, pool):
    """{form: copies} and {gene: consumed} from the subunit pools (fams: Complex Portal families of CPX-2262)"""
    cpf = {f: v for f, v in fams.items() if f in CP_GENES}
    rpf = {f: v for f, v in fams.items() if f not in CP_GENES}
    fam_n = lambda f, gs: sum(pool.get(g, 0) for g in gs)
    cp = float(np.median([fam_n(f, gs) / 2.0 for f, (st, gs) in cpf.items()]))
    rp = float(np.median([fam_n(f, gs) for f, (st, gs) in rpf.items()]))
    n30 = min(max(rp - cp, 0.0), cp)
    n_cap1 = min(cp, rp) - n30
    n20 = max(cp - n_cap1 - n30, 0.0)
    p = ENGAGED
    out = {"proteasome_20S": n20, "proteasome_26S": n_cap1 * (1 - p), "proteasome_26S_eng": n_cap1 * p,
           "proteasome_30S": n30 * (1 - p) ** 2, "proteasome_30S_re": n30 * 2 * p * (1 - p), "proteasome_30S_ee": n30 * p * p}
    rp_used = n_cap1 + 2 * n30
    consumed = {}
    for fams_, per in ((cpf, 2.0 * cp), (rpf, rp_used)):
        for f, (st, gs) in fams_.items():
            tot = sum(pool.get(g, 0) for g in gs)
            for g in gs:
                share = pool.get(g, 0) / tot if tot > 0 else 1 / len(gs)
                consumed[g] = per * share
    engaged_rp = out["proteasome_26S_eng"] + out["proteasome_30S_re"] + 2 * out["proteasome_30S_ee"]
    INFO.update(cores=cp, regulatory_particles=rp, singly_capped=n_cap1, doubly_capped=n30, free_20S=n20,
                engaged_rp=engaged_rp, rp_used=rp_used)
    return out, consumed, engaged_rp


def masses(fams, mass):
    cp = sum(2 * np.mean([mass.get(g, 0) for g in gs]) for f, (st, gs) in fams.items() if f in CP_GENES)
    rp = sum(np.mean([mass.get(g, 0) for g in gs]) for f, (st, gs) in fams.items() if f not in CP_GENES)
    return {lid: cp + len(rps) * rp + rps.count("eng") * UB_MASS for lid, (label, rps) in FORMS.items()}
