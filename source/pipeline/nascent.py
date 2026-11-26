"""Nascent chains on translating ribosomes (roadmap of explicit states, phase 1b; 2026-11-19).

Every polysome ribosome carries the chain it has made so far. Its length is the ribosome's codon position on its mRNA:
the polysome walk places a chain's ribosomes from the 3' end backwards, and mrna.place centres the CDS stretch they
cover on the CDS (covered = n_placed x CDS / n_drawn), so ribosome j (0 = the 5'-most) of n sits at codon
  (CDS - covered) / 2 / 3 + (j + 1/2) x covered / n / 3
(uniform positions; ribosome profiling's 5' ramp would make chains ~10% shorter, survey of 2026-11-18).

Geometry, in the library frame of the 80S (4V88):
  exit tunnel   the nascent chain of 9R9O (yeast 80S with a Pgk1 nascent chain and Ssb, 17 residues at the peptidyl
                transferase centre), superposed onto 4V88 by the shared ribosomal-protein C-alpha atoms, then extended
                to the exit (centroid of uL23, uL29, eL39) along the path of largest clearance from the ribosome's beads.
                12.2 nm, ~36-41 extended residues (literature: the tunnel holds ~30-40; unchecked here)
  emerged part  a self-avoiding coarse chain from the tunnel exit (mrna.thread_all, as the FG repeats), PER_BEAD
                residues per bead, clear of ribosomes, their factors and RAC, membranes and placed obstacles. Drawn as
                unfolded (a limitation: domains that are complete would fold co-translationally; Phase 5 of the roadmap)
The chain's newest residue sits at the PTC; the N-terminus is the far end of the emerged part.
"""
import os, heapq
import numpy as np
import pandas as pd
import gemmi
from scipy.spatial import cKDTree

import structlib as sl
from config import LIB, DATA

RIBO = "ribosome_80S"
TUNNEL_F = f"{LIB}/{RIBO}_exit_tunnel.npy"
NC_PDB, NC_CHAIN = "9R9O", "B"
EXIT_GENES = ("RPL25", "RPL35A", "RPL35B", "RPL39")        # uL23, uL29, eL39 ring the exit
RES_NM = 0.34              # nm of tunnel per residue (extended chain)
PER_BEAD = 2               # residues per drawn bead of the emerged chain (data size; 1 = one bead per residue)
STEP = 0.6                 # nm between beads of 2 residues (coil); <= DRAW_STEP
DRAW_STEP = 0.6            # threads are resampled at this spacing: the web encoder's delta limit is 0.635 nm per axis
BEAD_R = 0.3
PERSIST = 0.6
ON = True                  # switch


def tunnel_path(log=print):
    """PTC -> exit polyline (nm, library frame)"""
    if os.path.exists(TUNNEL_F):
        return np.load(TUNNEL_F)
    import extend_complexes as xc, ribosome_states as rst
    u = pd.read_csv(f"{DATA}/uniprot_yeast.tsv", sep="\t")
    acc = {g: a for a, g in zip(u.Entry, u["Gene Names (primary)"]) if isinstance(g, str)}
    _, ref = rst._ca_by_key("4V88")
    xs, _, _ = sl.beads_from_structure(gemmi.read_structure(xc.fetch_assembly("4V88"))); cen = xs.mean(0)
    lib = np.load(f"{LIB}/{RIBO}.npz")["beads"].astype(np.float64)
    st, cur = rst._ca_by_key(NC_PDB)
    keys = sorted(set(cur) & set(ref)); P = np.array([cur[k] for k in keys]); Q = np.array([ref[k] for k in keys])
    R, t = rst.kabsch(P, Q); dev = np.linalg.norm(P @ R.T + t - Q, axis=1); core = dev < np.percentile(dev, 90)
    R, t = rst.kabsch(P[core], Q[core])
    nc = [r.find_atom("CA", "*").pos for r in st[0][NC_CHAIN] if r.find_atom("CA", "*")]
    NC = np.array([[p.x, p.y, p.z] for p in nc]) / 10 @ R.T + t - cen                  # N -> C (C-terminus at the PTC)
    ex_acc = {acc.get(g) for g in EXIT_GENES}
    EX = np.array([ref[k] for k in ref if k[0] in ex_acc]).mean(0) - cen
    h = 0.25; lo = np.minimum(NC.min(0), EX) - 6; hi = np.maximum(NC.max(0), EX) + 6
    g = [np.arange(lo[i], hi[i], h) for i in range(3)]
    Gp = np.stack(np.meshgrid(*g, indexing="ij"), -1); shp = Gp.shape[:3]
    clr = cKDTree(lib).query(Gp.reshape(-1, 3))[0].reshape(shp)
    idx = lambda p: tuple(np.clip(np.round((p - lo) / h).astype(int), 0, np.array(shp) - 1))
    s, e = idx(NC[0]), idx(EX)
    nb = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1) if (a, b, c) != (0, 0, 0)]
    dist = {s: 0.0}; prev = {}; pq = [(0.0, s)]
    while pq:                    # Dijkstra; cost per step grows as clearance shrinks (stays in the tunnel's middle)
        d, v = heapq.heappop(pq)
        if v == e:
            break
        if d > dist.get(v, 1e18):
            continue
        for o in nb:
            w = (v[0] + o[0], v[1] + o[1], v[2] + o[2])
            if not all(0 <= w[i] < shp[i] for i in range(3)) or clr[w] < 0.35:
                continue
            nd = d + h * np.sqrt(o[0] ** 2 + o[1] ** 2 + o[2] ** 2) * (1 + 1.0 / clr[w] ** 2)
            if nd < dist.get(w, 1e18):
                dist[w] = nd; prev[w] = v; heapq.heappush(pq, (nd, w))
    path = [e]
    while path[-1] != s:
        path.append(prev[path[-1]])
    full = np.vstack([NC[::-1], np.array([Gp[p] for p in path[::-1]])])
    L = float(np.linalg.norm(np.diff(full, axis=0), axis=1).sum())
    np.save(TUNNEL_F, full)
    log(f"exit tunnel: {NC_PDB} nascent chain ({len(NC)} residues) + traced path to the exit, {L:.1f} nm, "
        f"~{L / RES_NM:.0f} residues; clearance median {np.median(cKDTree(lib).query(full)[0]):.2f} nm")
    return full


def _resample(P, step):
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1); s = np.r_[0, np.cumsum(seg)]
    u = np.arange(0, s[-1] + 1e-9, step)
    return np.c_[[np.interp(u, s, P[:, k]) for k in range(3)]].T


def _draw(P):
    """a thread resampled at DRAW_STEP (tunnel beads are 0.68 nm apart, and the joint to the emerged part can be longer)"""
    return P if len(P) < 2 else _resample(P, DRAW_STEP)


def resample_prepass(pre):
    """apply _draw to the nascent threads of an existing prepass (a build made before 2026-11-19 15:00)"""
    P, O = pre["nascent_pts"].astype(np.float64), pre["nascent_off"]
    parts = [_draw(P[O[i]:O[i + 1]]) for i in range(len(O) - 1)]
    pre["nascent_pts"] = np.concatenate(parts).astype(np.float32)
    pre["nascent_off"] = np.r_[0, np.cumsum([len(x) for x in parts])].astype(np.int64)
    return pre


def lengths(poly, tx_chains):
    """nascent chain length (residues) of every polysome ribosome, from its codon position (module docstring)"""
    chn = poly["poly_chain"]; out = np.zeros(len(chn), np.int32)
    for c in np.unique(chn):
        idx = np.where(chn == c)[0]; r = tx_chains.iloc[int(c)]; n = len(idx)
        covered = min(float(r.cds), n * float(r.cds) / max(int(r.ribosomes), 1))
        start = 0.5 * (float(r.cds) - covered)
        # placement order runs 3' -> 5': idx[0] is the 3'-most ribosome (longest chain)
        for k, i in enumerate(idx):
            j = n - 1 - k
            out[i] = int((start + (j + 0.5) * covered / n) / 3.0)
    return out


def place(cell, poly, naa, obstacles, seed=37, log=print):
    """tunnel residues + emerged coarse chains for all polysome ribosomes; returns prepass entries"""
    import mrna, cell3d as c3
    from scipy.spatial.transform import Rotation
    T = tunnel_path(log)
    Ts = _resample(T, RES_NM)                                  # residue positions PTC -> exit
    n_tun = len(Ts)
    exit_dir = Ts[-1] - Ts[-4]; exit_dir /= np.linalg.norm(exit_dir)
    pos, q = poly["poly_pos"].astype(np.float64), poly["poly_q"].astype(np.float64)
    Rm = Rotation.from_quat(np.c_[q[:, 1:], q[:, :1]]).as_matrix()
    emerged = np.maximum(naa - n_tun, 0)
    has = emerged >= PER_BEAD
    starts = (np.einsum("nij,j->ni", Rm, Ts[-1]) + pos)[has]
    dirs = np.einsum("nij,j->ni", Rm, exit_dir)[has]
    lens = np.maximum(emerged[has] // PER_BEAD, 1).astype(np.int64)
    OC, OR = obstacles
    G = cell.G; glo = np.full(3, -G[0] - 10.0); ghi = -glo
    a = cell.args(glo, ghi, margin=50.0)
    cap_s = int(lens.sum()) + len(OR) + 1000
    pts, off = mrna.thread_all(seed, glo, ghi, *a, OC.astype(np.float64), OR.astype(np.float64), starts, dirs, lens,
                               G[2] - 30.0, cap_s, int(cap_s * 3 + 8 * len(OR)), STEP, BEAD_R, PERSIST, 1 << c3.CYTO, 0.0, 30)
    got = np.diff(off)
    # one thread per ribosome with a chain: tunnel residues from the PTC outwards (the chain occupies the PTC end of the
    # tunnel), then the emerged part from the exit to the N-terminus; same bead spacing (PER_BEAD residues)
    tun = np.einsum("nij,sj->nsi", Rm, Ts[::PER_BEAD]) + pos[:, None, :]
    ntun = np.minimum(naa, n_tun) // PER_BEAD
    em = {int(r): pts[off[k]:off[k + 1]] for k, r in enumerate(np.where(has)[0])}
    ribo = np.where((ntun > 0) | has)[0]
    parts = [_draw(np.vstack([tun[i, :ntun[i]], em.get(int(i), np.zeros((0, 3)))])) for i in ribo]
    noff = np.r_[0, np.cumsum([len(x) for x in parts])].astype(np.int64)
    log(f"nascent chains: {len(naa)} on polysome ribosomes, mean {naa.mean():.0f} aa (median {np.median(naa):.0f}); "
        f"{(naa > n_tun).mean():.1%} longer than the tunnel ({n_tun} residues); emerged parts {has.sum()} threads, "
        f"{got.sum() / max(lens.sum(), 1):.1%} of their residues placed; {naa.sum() / 1e6:.1f}M residues in all, "
        f"{noff[-1] / 1e6:.1f}M beads ({PER_BEAD} residues per bead)")
    return dict(nascent_aa=naa.astype(np.int32), nascent_pts=np.concatenate(parts).astype(np.float32), nascent_off=noff,
                nascent_ribo=ribo.astype(np.int32))
