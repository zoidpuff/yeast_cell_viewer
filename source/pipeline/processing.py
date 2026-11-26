"""Mature forms of proteins (roadmap of explicit states, phase 2; 2026-11-18).

Residues removed from each protein's precursor before it becomes beads and before its mass is booked:
  initiator Met   cleaved when UniProt annotates it ("Initiator methionine") or by the methionine aminopeptidase rule:
                  residue 2 is A, C, G, P, S, T or V (the standard MetAP specificity; citation unchecked)
  signal peptide  (UniProt "Signal peptide"; ER-targeted proteins)
  transit peptide (UniProt "Transit peptide"; mitochondrial presequences cleaved by MPP)
  propeptide      (UniProt "Propeptide"; e.g. vacuolar zymogens activated in the vacuole). All annotated propeptides are
                  removed: most copies of these proteins sit at their destination, where the mature form lives
Data: pipeline/data/uniprot_processing/processing.tsv (UniProt REST, proteome UP000002311, fetched 2026-11-18) and the
proteome FASTA for residue identities and masses. N-terminal acetylation (Varland 2018) changes no bead and is not booked.
"""
import os, re
from functools import lru_cache
import pandas as pd

from config import DATA

PROC_F = f"{DATA}/uniprot_processing/processing.tsv"
FASTA_F = f"{DATA}/uniprot/UP000002311.fasta"
METAP_P2 = set("ACGPSTV")
# average residue masses (Da) of the amino acids in a peptide chain (monoisotopic averages; water added once per chain)
RES_MASS = dict(A=71.08, R=156.19, N=114.10, D=115.09, C=103.14, E=129.12, Q=128.13, G=57.05, H=137.14, I=113.16,
                L=113.16, K=128.17, M=131.19, F=147.18, P=97.12, S=87.08, T=101.10, W=186.21, Y=163.18, V=99.13)
MATURE_FORMS = True       # switch: build and book mature forms
# Ubiquitin fusions (2026-11-22, ubiquitin.py): every yeast ubiquitin gene makes a precursor cut after G76 of each
# ubiquitin repeat (Ozkaynak et al. 1987 EMBO J; UniProt CHAIN features). eS31 and eL40 enter the ribosome without their
# N-terminal ubiquitin (residues 1-76 removed); UBI4 is kept as its first ubiquitin (77-381 removed: four more repeats
# and the extra C-terminal residue), and ubiquitin.py sets how many free ubiquitins the cell has.
UB_LEN = 76
UB_FUSIONS = {"P05759": "RPS31", "P0CH08": "RPL40A", "P0CH09": "RPL40B"}
POLYUB = "P0CG63"         # UBI4
UB_RULE = True            # switch


@lru_cache(maxsize=1)
def _seqs():
    seqs, acc, buf = {}, None, []
    for line in open(FASTA_F):
        if line.startswith(">"):
            if acc:
                seqs[acc] = "".join(buf)
            acc = line.split("|")[1]; buf = []
        else:
            buf.append(line.strip())
    if acc:
        seqs[acc] = "".join(buf)
    return seqs


def _ranges(s):
    """'SIGNAL 1..20; /evidence=...' -> [(1, 20)]; unknown ends ('?', '<1') are skipped"""
    if not isinstance(s, str):
        return []
    out = []
    for a, b in re.findall(r"(?:SIGNAL|TRANSIT|PROPEP|INIT_MET)\s+<?(\d+)\.\.>?(\d+)", s):
        out.append((int(a), int(b)))
    for a in re.findall(r"INIT_MET\s+(\d+)(?:;|$)", s):
        out.append((int(a), int(a)))
    return out


@lru_cache(maxsize=1)
def removed_table():
    """accession -> (sorted tuple of removed residue numbers (1-based), dict of what was removed)"""
    if not os.path.exists(PROC_F):
        return {}
    d = pd.read_csv(PROC_F, sep="\t", dtype=str)
    seqs = _seqs(); out = {}
    for r in d.itertuples(index=False):
        acc = r[0]; seq = seqs.get(acc, "")
        rem, why = set(), {}
        im, sig, tra, pro = _ranges(r[3]), _ranges(r[4]), _ranges(r[5]), _ranges(r[6])   # columns of processing.tsv
        for k, rr in (("signal", sig), ("transit", tra), ("propep", pro)):
            for a, b in rr:
                rem.update(range(a, b + 1)); why[k] = why.get(k, 0) + (b - a + 1)
        if not sig and not tra and seq.startswith("M") and (im or (len(seq) > 1 and seq[1] in METAP_P2)):
            rem.add(1); why["init_met"] = 1
        if UB_RULE and acc in UB_FUSIONS:
            rem.update(range(1, UB_LEN + 1)); why["ub_moiety"] = UB_LEN
        elif UB_RULE and acc == POLYUB and len(seq) > UB_LEN:
            rem.update(range(UB_LEN + 1, len(seq) + 1)); why["polyub_repeats"] = len(seq) - UB_LEN
        if rem:
            out[acc] = (tuple(sorted(rem)), why)
    return out


def removed(acc):
    """removed residue numbers for one accession (empty tuple if none)"""
    return removed_table().get(acc, ((), {}))[0]


def removed_mass(acc):
    """mass (Da) of the removed residues"""
    seq = _seqs().get(acc, "")
    return float(sum(RES_MASS.get(seq[i - 1], 110.0) for i in removed(acc) if 0 < i <= len(seq)))


def summary():
    t = removed_table(); c = {"init_met": 0, "signal": 0, "transit": 0, "propep": 0, "ub_moiety": 0, "polyub_repeats": 0}
    for _, why in t.values():
        for k in why:
            c[k] += 1
    return dict(proteins=len(t), **c)
