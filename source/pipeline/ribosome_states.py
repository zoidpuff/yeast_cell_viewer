"""Translating ribosomes in their functional states (roadmap of explicit states, phase 1a; 2026-11-18).

In situ cryo-ET of BY4741 in YPD (Cheng et al. 2025, Nat Struct Mol Biol; numbers from the preprint, the paper is behind
a publisher page) splits translating ribosomes into decoding (eEF1A-bound) 46.2%, peptide transfer 28% and
translocation (eEF2-bound) 15.8%. One yeast structure per state, each with its tRNAs and factors (eEF3 in all three):
  decoding       8Z71  80S + eEF1A + eEF3 (open) + 2 tRNAs          3.6 A
  transfer       7B7D  80S + eEF3 + A/A and P/P tRNAs              3.3 A
  translocation  8YLD  80S + eEF2 + eEF3 (open) + 2 tRNAs          3.9 A
8Z71 is from yeast cells in situ, but its eEF1A chain was modelled with the rabbit sequence (UniProt P68105, 80%
identical (unchecked)); at one bead per residue it stands in for yeast eEF1A (Tef1/Tef2). The short mRNA fragment of 7B7D
is dropped (the model threads its own mRNAs through the channel).
Each is superposed onto the library's idle ribosome (4V88, the frame of the polysome and ER-ribosome code) by the
C-alpha atoms of the ribosomal proteins the two share (same UniProt accession and residue number), and saved as a
library type with its beads (protein and RNA), so it drops into the existing polysome geometry. A second type per state
carries the RAC of ribosome_80S_RAC (rac.py) on the same ribosome.

In stage 3 (assign, after rac.decorate) each polysome ribosome draws a state by the Cheng fractions; the remaining 10%
(other classes in the cryo-ET data) keep the idle structure. A state is kept only where its factors and tRNAs (the beads
that the idle structure does not have) fit against the neighbouring ribosomes, their RAC, earlier factors, the obstacles
and the cytosol; otherwise the ribosome stays idle (reported per state). Booking (s3_pack): one eEF3 per state
ribosome, one eEF1A per decoding and one eEF2 per translocation ribosome, two tRNAs each (from all tRNA species in
proportion), out of the free pools; translating ribosomes carry no Stm1 (it binds idle ribosomes in the mRNA channel), so
the Stm1 that no idle ribosome can take is placed as free protein.
ER-docked ribosomes (er_ribosomes.py; 2026-11-19): each translocon type (Ssh1, Sec61) gets the three states too: the
state ribosome placed in the type's membrane frame (rigid fit of the library ribosome beads onto the type's ribosome
part) plus the type's translocon beads. Stage 3 splits each ER type's expected copies by the same fractions; the packer
places them like the idle type, and the same factors and tRNAs are booked.
  python pipeline/ribosome_states.py   (builds the library entries and prints the superposition statistics)
"""
import os, json
import numpy as np
import gemmi
from scipy.spatial import cKDTree

import extend_complexes as xc
import structlib as sl
import build_structs as bs
from config import LIB
from config import seed as _seed

STATES = {"decoding": ("8Z71", 0.462), "transfer": ("7B7D", 0.28), "translocation": ("8YLD", 0.158)}
REF = "4V88"
RIBO = "ribosome_80S"
RAC_ID = "ribosome_80S_RAC"
INFO_F = f"{LIB}/ribosome_states.json"
EXTRA_D = 1.0          # nm: state beads farther than this from every idle-ribosome bead are the factors and tRNAs
FACTORS = {"decoding": ("TEF1; TEF2", "YEF3"), "transfer": ("YEF3",), "translocation": ("EFT1; EFT2", "YEF3")}
N_TRNA = 2
STM1 = "STM1"
ON = True              # switch: translating ribosomes in their functional states


ER_TYPES = ("ribosome_80S_Ssh1", "ribosome_80S_Sec61")


def ids():
    return ([f"{RIBO}_{s}" for s in STATES] + [f"{RIBO}_{s}_RAC" for s in STATES]
            + [f"{e}_{s}" for e in ER_TYPES for s in STATES])


def _er_variants(log=print):
    """state variants of the ER-docked types (their library entries come from stage 1)"""
    xi = np.load(f"{LIB}/{RIBO}.npz")["beads"].astype(np.float64); n0 = len(xi)
    for e in ER_TYPES:
        if not os.path.exists(f"{LIB}/{e}.npz"):
            log(f"  {e}: no library entry, no state variants"); continue
        z = np.load(f"{LIB}/{e}.npz")
        X = z["beads"].astype(np.float64)
        R, t = kabsch(xi, X[:n0])                               # library frame -> the type's membrane frame
        dev = float(np.abs(xi @ R.T + t - X[:n0]).max())
        xt, kt, tmt = X[n0:], z["kind"][n0:], z["tm"][n0:]
        for s in STATES:
            zs = np.load(f"{LIB}/{RIBO}_{s}.npz")
            xs = zs["beads"].astype(np.float64) @ R.T + t
            keep = cKDTree(xs).query(xt)[0] > 0.4                 # translocon beads inside the state ribosome dropped
            bs.save(f"{e}_{s}", np.r_[xs, xt[keep]], np.r_[zs["kind"], kt[keep]],
                    extra=dict(pdb=str(zs["pdb"]), membrane=str(z["membrane"]), tm=np.r_[np.zeros(len(xs), bool), tmt[keep]],
                               memb_score=z["memb_score"]), per=30)
        log(f"  {e}: state variants (ribosome fit max deviation {dev:.3f} nm)")


def _ca_by_key(pid):
    """(uniprot, residue number) -> CA position (nm), for chains whose entity maps to exactly one UniProt accession"""
    st = gemmi.read_structure(xc.fetch_assembly(pid)); st.setup_entities()
    ea = xc.entity_uniprot(pid)
    out = {}
    for ch in st[0]:
        ent = st.get_entity_of(ch.get_polymer()) if len(ch) else None
        if ent is None:
            continue
        acc = ea.get(ent.name, set())
        if len(acc) != 1:
            continue
        a = next(iter(acc))
        for res in ch:
            at = res.find_atom("CA", "*")
            if at is not None:
                out[(a, res.seqid.num)] = np.array([at.pos.x, at.pos.y, at.pos.z]) / 10.0
    return st, out


def kabsch(P, Q):
    """rotation R and translation t minimising |(P R^T + t) - Q|"""
    pc, qc = P.mean(0), Q.mean(0)
    H = (P - pc).T @ (Q - qc)
    U, S, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    D = np.diag([1, 1, d])
    R = Vt.T @ D @ U.T
    return R, qc - pc @ R.T


def build(log=print):
    if os.path.exists(INFO_F) and all(os.path.exists(f"{LIB}/{i}.npz") for i in ids()):
        return json.load(open(INFO_F))
    if os.path.exists(INFO_F) and all(os.path.exists(f"{LIB}/{RIBO}_{s}.npz") for s in STATES):
        _er_variants(log); return json.load(open(INFO_F))
    _, ref = _ca_by_key(REF)
    xs, ks, _ = sl.beads_from_structure(gemmi.read_structure(xc.fetch_assembly(REF)))
    ref_center = xs.mean(0)                                     # the library frame: 4V88 beads minus their mean
    out = {}
    for state, (pid, frac) in STATES.items():
        st, cur = _ca_by_key(pid)
        keys = sorted(set(cur) & set(ref))
        P = np.array([cur[k] for k in keys]); Q = np.array([ref[k] for k in keys])
        R, t = kabsch(P, Q)
        dev = np.linalg.norm(P @ R.T + t - Q, axis=1)
        core = dev < np.percentile(dev, 90)                     # refit on the best 90% (flexible stalks and tails)
        R, t = kabsch(P[core], Q[core]); dev = np.linalg.norm(P @ R.T + t - Q, axis=1)
        for ch in list(st[0]):                                  # mRNA fragments: the model threads its own mRNA
            pol = ch.get_polymer()
            if pol.check_polymer_type() in (gemmi.PolymerType.Rna, gemmi.PolymerType.Dna) and len(pol) < 20:
                st[0].remove_chain(ch.name)
        xyz, kind, _ = sl.beads_from_structure(st)
        xyz = xyz @ R.T + t - ref_center
        ing_id = f"{RIBO}_{state}"
        bs.save(ing_id, xyz, kind, extra={"pdb": pid, "superposed_on": REF}, per=30)
        # the same state with RAC (RAC beads of ribosome_80S_RAC, minus those inside this structure)
        zr = np.load(f"{LIB}/{RAC_ID}.npz"); n0 = len(np.load(f"{LIB}/{RIBO}.npz")["beads"])
        xr, kr = zr["beads"][n0:].astype(np.float64), zr["kind"][n0:]
        keep = cKDTree(xyz).query(xr)[0] > 0.5
        bs.save(f"{ing_id}_RAC", np.r_[xyz, xr[keep]], np.r_[kind, kr[keep]], extra={"pdb": pid, "superposed_on": REF}, per=30)
        out[state] = dict(pdb=pid, fraction=frac, matched_ca=len(keys), rmsd_nm=float(np.sqrt((dev[core] ** 2).mean())),
                          median_dev_nm=float(np.median(dev)), beads=int(len(xyz)), rna_beads=int((kind == 1).sum()))
        out[state]["extra_beads"] = int((cKDTree(np.asarray(xs - ref_center)).query(xyz)[0] > EXTRA_D).sum())
        log(f"  {ing_id}: {pid}, {len(keys)} shared CA, core RMSD {out[state]['rmsd_nm']:.2f} nm (median {out[state]['median_dev_nm']:.2f}), "
            f"{len(xyz)} beads ({out[state]['rna_beads']} RNA), {out[state]['extra_beads']} beads beyond the idle ribosome")
    json.dump(out, open(INFO_F, "w"), indent=1)
    _er_variants(log)
    return out


def _extras(state, channel):
    """sphere tree (ribosome frame) of the beads a state adds to the idle ribosome: factors and tRNAs. Beads within
    2 nm of the mRNA channel (tRNA anticodons) are left out of the tree used against the mRNA threads (second return)."""
    xi = np.load(f"{LIB}/{RIBO}.npz")["beads"].astype(np.float64)
    xs = np.load(f"{LIB}/{RIBO}_{state}.npz")["beads"].astype(np.float64)
    ex = xs[cKDTree(xi).query(xs)[0] > EXTRA_D]
    far = cKDTree(np.asarray(channel, np.float64)).query(ex)[0] > 2.0
    return sl.sphere_tree(ex, per=30), sl.sphere_tree(ex[far], per=30), ex


def envelope():
    """beads of the idle 80S plus the factors and tRNAs of every state (library frame): the shape the polysome walk
    keeps clear around each translating ribosome"""
    xi = np.load(f"{LIB}/{RIBO}.npz")["beads"].astype(np.float64)
    ex = [_extras(s, np.zeros((1, 3)))[2] for s in STATES if os.path.exists(f"{LIB}/{RIBO}_{s}.npz")]
    return np.concatenate([xi] + ex)


def assign(cell, lp, poly, typ, channel, obstacles=None, seed=73, log=print):
    """functional state of every polysome ribosome (types `typ` from rac.decorate: idle or idle+RAC); returns the new
    types, the count per state and the factor/tRNA spheres (world frame) for the mRNA threads placed afterwards.
    Against the neighbouring ribosomes (and their RAC) the test is bead against bead (closer than 2 BEAD_R - TOL is a
    clash): their padded sphere trees would double the losses (the first test of 2026-11-18 lost 30% of the states,
    mostly to shallow overlaps with the next ribosome on the same mRNA). Obstacles and earlier factors: sphere trees."""
    import pack3d as p3, cell3d as c3
    ids_ = [str(x) for x in lp["ids"]]; li0, lir = ids_.index(RIBO), ids_.index(RAC_ID)
    names = list(STATES); fr = np.array([STATES[s][1] for s in names])
    lis = {s: (ids_.index(f"{RIBO}_{s}"), ids_.index(f"{RIBO}_{s}_RAC")) for s in names}
    trees = {s: _extras(s, channel) for s in names}
    z = np.load(f"{LIB}/{RAC_ID}.npz"); n0 = len(np.load(f"{LIB}/{RIBO}.npz")["beads"])
    xb_idle = np.load(f"{LIB}/{RIBO}.npz")["beads"].astype(np.float64); t_idle = cKDTree(xb_idle)
    t_rac = cKDTree(z["beads"][n0:].astype(np.float64)); dclash = 2 * sl.BEAD_R - p3.TOL
    pos, qu = poly["poly_pos"].astype(np.float64), poly["poly_q"].astype(np.float64)
    typ = np.asarray(typ).copy(); has_rac = typ == lir
    G = cell.G; glo = np.full(3, -G[0] - 10.0); ghi = -glo
    s0, s1 = lp["st_off"][li0], lp["st_off"][li0 + 1]; SC, SR = lp["STC"][s0:s1], lp["STR"][s0:s1]
    OC, OR = obstacles if obstacles is not None else (np.zeros((0, 3)), np.zeros(0))
    n_ex = max(len(trees[s][0][1]) for s in names)
    cap = len(OR) + len(pos) * n_ex + 10000
    Gr = p3.grid_new(glo, ghi, 20.0, cap, cap * 14)
    p3.g_insert(glo, 20.0, *Gr, np.asarray(OC, np.float64), np.asarray(OR, np.float64))
    tree = cKDTree(pos)
    reach = float(lp["BR"][li0]) + max(float(np.linalg.norm(trees[s][0][0], axis=1).max() + trees[s][0][1].max()) for s in names)
    a = cell.args(glo, ghi, margin=50.0); out = np.zeros(c3.NMEM); M = np.empty((3, 3)); M2 = np.empty((3, 3))
    rng = np.random.default_rng(_seed(seed))
    want = {s: 0 for s in names}; got = {s: 0 for s in names}
    MC, MR = [], []
    for i in rng.permutation(len(pos)):
        u = rng.random(); c = np.searchsorted(np.cumsum(fr), u)
        if c >= len(names):
            continue                                            # other classes: the idle structure
        s = names[c]; want[s] += 1
        (rc, rr), (mc, mr), xb = trees[s]
        p3.quat_mat(qu[i], M); P = np.empty((len(rc), 3)); p3.transform(rc, M, pos[i], P)
        if p3.g_overlap(glo, 20.0, *Gr[:6], P, rr, p3.TOL):
            continue
        hit = False
        Pb = xb @ M.T + pos[i]                                   # the factor and tRNA beads in the world frame
        for j in tree.query_ball_point(pos[i], reach):
            if j == i:
                continue
            p3.quat_mat(qu[j], M2); Pj = (Pb - pos[j]) @ M2       # in the neighbour's frame
            if t_idle.query(Pj, distance_upper_bound=dclash)[0].min() < dclash or (
                    has_rac[j] and t_rac.query(Pj, distance_upper_bound=dclash)[0].min() < dclash):
                hit = True; break
        if hit:
            continue
        if not p3.check_volume(P, rr, P[:, 0].mean(), P[:, 1].mean(), P[:, 2].mean(), float(rr.max()) + 10.0, 1 << c3.CYTO, *a, out):
            continue
        p3.g_insert(glo, 20.0, *Gr, P, rr)
        typ[i] = lis[s][1] if has_rac[i] else lis[s][0]; got[s] += 1
        Pm = np.empty((len(mc), 3)); p3.transform(mc, M, pos[i], Pm); MC.append(Pm); MR.append(mr)
    n = len(pos)
    log("ribosome states on polysome ribosomes: " + ", ".join(
        f"{s} {got[s]} of {want[s]} drawn ({got[s] / n:.1%}; Cheng 2025 {STATES[s][1]:.1%})" for s in names)
        + f"; idle {n - sum(got.values())} ({(n - sum(got.values())) / n:.1%})")
    return typ, got, (np.concatenate(MC) if MC else np.zeros((0, 3)), np.concatenate(MR) if MR else np.zeros(0))


if __name__ == "__main__":
    build()
