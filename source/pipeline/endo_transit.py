"""Endocytic vesicles in transit (2026-11-20; the endocytosis use case of the structural model, point 4).

After scission the vesicle stays inside the actin network for ~6 s (endo_stages, stage "vesicle"); then it is a bare
sphere in the cytoplasm until it docks on and fuses with a young trans-Golgi cisterna (66% of tracked vesicles within
2 min, none directly with the late endosome; Day et al. 2018 Dev Cell). A snapshot therefore holds about
rate x mean transit time of them. Here the transit simulation of the endocytosis sub-project
(processes/endocytosis/transit.py) is run in the build's own geometry and samples the snapshot:
  walkers    Brownian, in the cytosol only (reflected by every membrane), D from the model's diffusion law at the vesicle
             radius (VESICLE_R: a sphere of the mean released area, 6,380 nm2; Kukulski 2012); starting CAPTURE_START nm
             below the plasma membrane at random points (where actin-free vesicles are, ~130 nm from the membrane in CLEM)
  acceptors  every third Golgi cisterna ("TGN": the model's cisternae carry no cis/trans label; assumption)
  docking    at rate K_DOCK per second while within CAPTURE nm of an acceptor (tethers; assumption). K_DOCK = 2.0/s is the
             rate that gave 66% fused within 2 min in an earlier build (transit.json): Day 2018 is therefore an input here,
             not a test; each build logs its own share as a consistency check
  snapshot   N = event rate (endo_stages.RATE_PER_UM2 x plasma-membrane area) x mean transit time; vesicles are drawn
             from the walkers with probability proportional to their transit time, at a uniform time along the path
             (the time-averaged steady-state distribution), and kept apart from each other
They enter the geometry as spheres of class cell3d.C_EVES (plasma-membrane membrane, lumen outside the cell).
"""
import os, json, time
import numpy as np
import numba as nb

import cell3d as c3
from config import W3D, seed as _seed

ON = True
VESICLE_R = 22.6       # nm
CAPTURE = 30.0         # nm
K_DOCK = 2.0           # 1/s within reach
GRID = 16.0            # nm
DT = 2e-4              # s
TMAX = 600.0           # s
N_WALK = 1500
START_DEPTH = 130.0    # nm below the plasma membrane (Kukulski 2012: vesicle centres 129.5 +- 39.7 nm from the PM)
MEDIUM, K_FULL = 0.3645 * np.exp(-1.0423), -0.0988        # the model's cytosol diffusion law (as transit.py)
FIELDS_F = f"{W3D}/endo_transit_fields.npz"


def d_law(r):
    return 278.6 / r * MEDIUM * np.exp(K_FULL * r)        # um^2/s


def acceptors(cell):
    cis = [i for i in np.where(cell.PC == c3.C_GOLGI)[0] if cell.PT[i] == c3.T_PILL]
    return np.array(cis[::3], np.int64)


@nb.njit(cache=True)
def _fields(P, G, pores, pidx, PT, PQ, PC, tgt):
    out = np.zeros(c3.NMEM); cl = np.empty(P.shape[0], np.float32); dg = np.full(P.shape[0], 1e9, np.float32)
    for i in range(P.shape[0]):
        m = c3.mem_sdfs(P[i, 0], P[i, 1], P[i, 2], G, pores, pidx, PT, PQ, PC, out)
        l = c3.label_from(P[i, 0], P[i, 1], P[i, 2], G, pores, out, m)
        d = c3.min_mem_dist(out, -1)
        cl[i] = d if l == c3.CYTO else -d
        for j in range(tgt.shape[0]):
            v = abs(c3.sdf_prim(P[i, 0], P[i, 1], P[i, 2], PT[tgt[j]], PQ[tgt[j]]))
            if v < dg[i]:
                dg[i] = v
    return cl, dg


_CELL = {}


def _slab(xs):
    cell = _CELL["cell"]; ax = _CELL["ax"]
    P = np.stack(np.meshgrid(xs, ax, ax, indexing="ij"), -1).reshape(-1, 3)
    a = cell.args(P.min(0), P.max(0), margin=150.0)
    cl, dg = _fields(P, *a, _CELL["tgt"])
    return cl.reshape(len(xs), len(ax), len(ax)), dg.reshape(len(xs), len(ax), len(ax))


def fields(cell, nproc, log=print):
    R = float(cell.G[0]) + 100.0; ax = np.arange(-R, R + GRID, GRID)
    _CELL.update(cell=cell, ax=ax, tgt=acceptors(cell))
    import multiprocessing as mp
    t0 = time.time()
    with mp.get_context("fork").Pool(nproc) as pool:
        res = pool.map(_slab, [ax[i:i + 6] for i in range(0, len(ax), 6)])
    cl = np.concatenate([r[0] for r in res]); dg = np.concatenate([r[1] for r in res])
    np.savez_compressed(FIELDS_F, clear=cl, acceptor=dg, origin=np.array([-R, -R, -R]), h=GRID)
    log(f"endo_transit: fields {cl.shape} on a {GRID:.0f} nm grid in {time.time() - t0:.0f} s")
    return cl, dg, np.array([-R, -R, -R]), GRID


@nb.njit(cache=True)
def _tri(g, o, h, p):
    x = (p[0] - o[0]) / h; y = (p[1] - o[1]) / h; z = (p[2] - o[2]) / h
    nx, ny, nz = g.shape
    x = min(max(x, 0.0), nx - 1.001); y = min(max(y, 0.0), ny - 1.001); z = min(max(z, 0.0), nz - 1.001)
    i = int(x); j = int(y); k = int(z); a = x - i; b = y - j; c = z - k
    return ((1 - a) * (1 - b) * (1 - c) * g[i, j, k] + a * (1 - b) * (1 - c) * g[i + 1, j, k] + (1 - a) * b * (1 - c) * g[i, j + 1, k]
            + a * b * (1 - c) * g[i + 1, j + 1, k] + (1 - a) * (1 - b) * c * g[i, j, k + 1] + a * (1 - b) * c * g[i + 1, j, k + 1]
            + (1 - a) * b * c * g[i, j + 1, k + 1] + a * b * c * g[i + 1, j + 1, k + 1])


@nb.njit(cache=True, parallel=True)
def walk(starts, clear, acc, o, h, r, D_nm2_s, dt, tmax, capture, k_cap, seed, keep_every):
    """docking time per walker (tmax if never) and its path sampled every keep_every steps"""
    n = starts.shape[0]; nst = int(tmax / dt); nk = nst // keep_every + 1
    T = np.full(n, tmax); sig = np.sqrt(2 * D_nm2_s * dt); pc = 1.0 - np.exp(-k_cap * dt)
    path = np.full((n, nk, 3), np.nan, np.float32)
    for w in nb.prange(n):
        np.random.seed(seed + w)
        p = starts[w].copy(); q = np.empty(3)
        for s in range(nst):
            if s % keep_every == 0:
                path[w, s // keep_every] = p
            if _tri(acc, o, h, p) < r + capture and np.random.random() < pc:
                T[w] = s * dt; break
            for k in range(3):
                q[k] = p[k] + sig * np.random.standard_normal()
            if _tri(clear, o, h, q) >= r:
                p[0] = q[0]; p[1] = q[1]; p[2] = q[2]
    return T, path


def sample(cell, rate_per_s, nproc=16, seed=83, log=print):
    """centres of the vesicles in transit in a snapshot, and a summary"""
    nb.set_num_threads(max(1, nproc))
    cl, acc, o, h = fields(cell, nproc, log)
    rng = np.random.default_rng(_seed(seed))
    # starts: random directions, START_DEPTH below the plasma membrane, moved inwards until the vesicle fits
    starts = []
    while len(starts) < N_WALK:
        u = rng.normal(size=3); u /= np.linalg.norm(u)
        rp = c3.ray_depth(cell.G, u, cell.G[0] - cell.G[2])
        for dd in np.arange(START_DEPTH, START_DEPTH + 400, 10.0):
            p = u * (rp - dd)
            if _tri(cl, o, h, p) >= VESICLE_R + 5:
                starts.append(p); break
    starts = np.array(starts, np.float64)
    D = d_law(VESICLE_R) * 1e6
    keep = int(0.25 / DT)
    T, path = walk(starts, cl.astype(np.float32), acc.astype(np.float32), o.astype(np.float64), float(h), VESICLE_R, D, DT, TMAX, CAPTURE,
                   K_DOCK, int(rng.integers(1 << 30)), keep)
    meanT = float(T.mean()); n = int(round(rate_per_s * meanT))
    out = []
    w = T / T.sum()
    for _ in range(n * 50):
        if len(out) >= n:
            break
        i = rng.choice(len(T), p=w); s = int(rng.uniform(0, T[i]) / (keep * DT))
        p = path[i, min(s, path.shape[1] - 1)]
        if np.isnan(p).any() or any(np.linalg.norm(p - q) < 2 * VESICLE_R + 4 for q in out):
            continue
        out.append(p.astype(np.float64))
    share2 = float((T <= 120).mean())
    summ = dict(vesicles=len(out), wanted=n, mean_transit_s=meanT, median_transit_s=float(np.median(T)), docked_within_2min=share2,
                never_docked_within_tmax=float((T >= TMAX).mean()), rate_per_s=rate_per_s, K_dock=K_DOCK, D_um2_s=float(D / 1e6),
                acceptors=int(len(acceptors(cell))), walkers=N_WALK)
    log(f"endo_transit: {len(out)} endocytic vesicles in transit (wanted {n} = {rate_per_s:.2f}/s x mean {meanT:.0f} s; "
        f"median {np.median(T):.0f} s; {share2:.0%} docked within 2 min, Day 2018 66% is the input that set K_DOCK)")
    return np.array(out).reshape(-1, 3), summ


def add(cell, rate_per_s, nproc=16, log=print):
    cen, summ = sample(cell, rate_per_s, nproc, log=log)
    json.dump(summ, open(f"{W3D}/endo_transit.json", "w"), indent=1)
    return cell.add_spheres(cen, VESICLE_R, c3.C_EVES), summ
