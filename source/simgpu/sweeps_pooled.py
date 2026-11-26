"""Diffusion sweeps of this build, pooled over several boxes (2026-11-14), for validation/diffusion.py.

Until build S the crowding term of the diffusion model came from sweeps of one box per compartment of an earlier build,
copied into every run. One 120 nm box is too small a sample: re-run on builds S and U2 it differed by more than the
change being tested (its volume fraction was 0.133 against 0.178 averaged over 8 boxes). Now every build runs the
cytoplasm and GEM sweeps in N_BOX boxes centred on tiles that are >99.5% cytosol (seeded draw), and pools them into
work/sweeps/{cyto120_mf,gem200_mf}.json. 2026-11-19: the nucleoplasm sweep too (N_NUC boxes in tiles that are >99.5%
nucleoplasm, 300 nm apart): run once at its usual centre, its crowding fit varied more between seeds of one build
(crowding factor at R_h 5 nm 0.06-0.22 over W4 seeds 0-2) than between builds.
  python simgpu/sweeps_pooled.py [--gpus 4]
"""
import os, sys, json, argparse, subprocess
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pipeline"))
import config as C  # noqa: E402
import webenc as we  # noqa: E402

N_BOX, JOBS = 8, ("gem200_mf", "cyto120_mf")
N_NUC, NUC_JOB = 6, "nuc100_mf"


def centres(label="cytosol", n=N_BOX, apart=400.0, seed=11):
    lv = pd.read_parquet(f"{C.W3D}/tile_labvol.parquet"); tiles = we.tile_index_list()
    v = lv.values; cyt = list(lv.columns).index(label)
    ok = np.where(v[:, cyt] > 0.995 * v.sum(1))[0]
    rng = np.random.default_rng(C.seed(seed)); picks = []
    for i in rng.permutation(ok):
        c = np.array(tiles[i], float) * we.TILE + 0.5 * we.TILE
        if all(np.linalg.norm(c - q) > apart for q in picks):
            picks.append(c)
        if len(picks) == n:
            break
    return picks


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--gpus", type=int, default=0, help="GPUs to use (0: all visible)"); a = ap.parse_args()
    if a.gpus <= 0:          # 2026-11-22: the node may have 1 GPU, not 4
        import subprocess as _sp
        try:
            a.gpus = max(1, len(_sp.run(["nvidia-smi", "-L"], capture_output=True, text=True).stdout.strip().splitlines()))
        except Exception:
            a.gpus = 1
    out = f"{C.WORK}/sweeps"; tmp = f"{C.WORK}/sweeps_multi"; os.makedirs(out, exist_ok=True); os.makedirs(tmp, exist_ok=True)
    cs = centres()
    cn = centres("nucleoplasm", N_NUC, 300.0, seed=13)
    jobs = [(j, k) for k in range(len(cs)) for j in JOBS] + [(NUC_JOB, k) for k in range(len(cn))] if cn else \
           [(j, k) for k in range(len(cs)) for j in JOBS] + [(NUC_JOB, -1)]
    py, sw = sys.executable, os.path.join(HERE, "sweep.py")
    running = []
    for n, (j, k) in enumerate(jobs):
        env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(n % a.gpus))
        if k >= 0:
            env["YC_SWEEP_CENTER"] = ",".join(f"{x:.1f}" for x in (cn if j == NUC_JOB else cs)[k])
        fn = f"{tmp}/{j}_{k}.json" if k >= 0 else f"{out}/{j}.json"
        running.append(subprocess.Popen([py, sw, j, fn], env=env, stdout=open(fn.replace(".json", ".log"), "w"), stderr=subprocess.STDOUT))
        if len(running) == a.gpus:
            running.pop(0).wait()
    for p in running:
        p.wait()
    for j, cc in [(j, cs) for j in JOBS] + ([(NUC_JOB, cn)] if cn else []):
        P = [json.load(open(f"{tmp}/{j}_{k}.json")) for k in range(len(cc))]
        res = dict(job=j, n=int(sum(p["n"] for p in P)), phi=float(np.mean([p["phi"] for p in P])), phi_sd=float(np.std([p["phi"] for p in P])),
                   wall_s=float(sum(p["wall_s"] for p in P)), boxes=len(P), centres=[list(map(float, c)) for c in cc])
        for key in ("rh", "D", "D0", "tracer", "ids"):
            res[key] = [x for p in P for x in p[key]]
        json.dump(res, open(f"{out}/{j}.json", "w"))
        print(f"{j}: {len(P)} boxes, volume fraction {res['phi']:.3f} +- {res['phi_sd']:.3f}")


if __name__ == "__main__":
    main()
