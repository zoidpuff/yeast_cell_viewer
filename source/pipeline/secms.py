"""Oligomer shares from size-exclusion chromatography + mass spectrometry (SEC-MS; 2026-11-25).

Data: the lab's yeast SEC-MS (`data/validation/secms_2026-11-24/`; README_from_user.md): one run per condition,
60 fractions, summed precursor intensity per protein; a quadratic calibration log10(kDa) = c2 f^2 + c1 f + c0 per run
from 72 hand-marked calibrants (scatter x1.43-1.45 in mass). The model uses the YPD run (its condition). This makes the
lab data an INPUT; Swamy 2022 and Pang 2020 (independent SEC-MS studies) remain held-out tests.

Share of a protein in its k-mer: the protein's intensity (3-fraction running mean) at fractions whose calibrated mass
is >= sqrt(2) x its monomer mass, over its total intensity. The model offers each protein as a monomer or as its k-mer,
so the split that matters is monomer against assembled: sqrt(2) x monomer is the geometric midpoint between monomer and
dimer, the boundary between the two smallest states when the calibration scatter is symmetric in log mass (as in the
wholecell framework, docs/methods_secms_bound_fraction.md, here on this run's own quadratic curve). That framework
cuts a k-mer at sqrt(k (k - 1)) x monomer; for large k that sits inside the calibration scatter of the k-mer itself
(x1.45: the decamer calibrant GLN1 scored 0.11 at 9.5x its monomer), so it is not used. Signal in the void (fraction < VOID) counts as heavier: it can be larger assemblies or
non-specific; this is why the share is an upper bound for proteins with much void signal (reported).
Applied only where the column can resolve the k-mer from the monomer: k x monomer mass >= RESOLVE_KDA. The note on the
data: proteins from 30 to 150 kDa all elute at fractions 48-54, so a small oligomer of a small protein (enolase dimer
94 kDa, scored 0.46) cannot be told from its monomer; below that, the inventory's rule stands.
Not measured (None): protein absent from the run, k-mer below RESOLVE_KDA, fewer than MIN_FRACS measured fractions, a transmembrane protein, or
a cut that falls after the last fraction (the column cannot resolve the protein).
"""
import os, functools
import numpy as np
import pandas as pd

from config import DATA

D = f"{DATA}/validation/secms_2026-11-24"
RUN = ("YPD", "ypd")
VOID = 15
MIN_FRACS = 6
RESOLVE_KDA = 150.0
ON = False   # 2026-11-25: NOT adopted. Test build AS1 (ON) against the held-out Swamy 2022 SEC-MS: the 32 oligomers it
             # split got worse (mean |share - Swamy| 0.22 -> 0.31): the YPD run calls THS1, ADE3, MIS1, ARO2, HSP104, MSD1
             # 2-13% assembled where Swamy sees 80-100% (the note's caveat 4: the sparse YPD run). Re-specifying the rule
             # after this would tune on the test; a replicated run could be tried against Pang 2020 instead.


@functools.lru_cache(maxsize=1)
def _load():
    up = pd.read_csv(f"{D}/annotation/uniprot_yeast.tsv", sep="\t")
    mass = dict(zip(up["Entry"], up["Mass"] / 1000.0))
    tm = set(up.loc[up["Transmembrane"].notna(), "Entry"])
    fits = pd.read_csv(f"{D}/calibration/calibration_fits.tsv", sep="\t")
    c = np.array(fits[(fits["sample"] == RUN[0]) & (fits["fit"] == "quadratic")]["coefficients"].iloc[0].split(), float)
    prof = pd.read_csv(f"{D}/sec_profiles/{RUN[1]}.tsv", sep="\t", index_col="ID")
    rows = {}
    for pid, row in prof.iterrows():
        for a in pid.strip("[]").split(";"):
            rows[a] = row.to_numpy(float)
    return mass, tm, c, rows


def share(acc, k):
    """share of this protein's signal at or above the k-mer midpoint mass, or None if not measured"""
    if not ON or k < 2:
        return None
    mass, tm, c, rows = _load()
    if acc not in rows or acc in tm or acc not in mass or k * mass[acc] < RESOLVE_KDA:
        return None
    raw = rows[acc]
    if np.isfinite(raw).sum() < MIN_FRACS:
        return None
    I = np.nan_to_num(raw)
    I = np.convolve(I, np.ones(3) / 3.0, mode="same")
    if I.sum() <= 0:
        return None
    f = np.arange(1, len(I) + 1)
    logm = np.polyval(c, f)
    cut = np.log10(mass[acc] * np.sqrt(2.0))
    if cut < logm[-1]:
        return None                      # even the last fraction is heavier than the cut: cannot resolve
    return float(I[logm >= cut].sum() / I.sum())


def void_share(acc):
    mass, tm, c, rows = _load()
    if acc not in rows:
        return None
    I = np.nan_to_num(rows[acc])
    return float(I[:VOID - 1].sum() / I.sum()) if I.sum() > 0 else None
