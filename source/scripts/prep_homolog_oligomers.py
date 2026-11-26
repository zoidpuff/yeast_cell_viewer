"""One-off data preparation (2026-11-25): homo-oligomers of yeast proteins from the assemblies of their homologs.

The inventory builds a protein as a homo-oligomer only when RCSB has a homo-assembly of the YEAST protein itself or
AlphaFold DB has a confident homodimer (assemblies.homo_oligomers). That leaves 137 proteins that UniProt annotates as
oligomers placed as monomers (build PS1), among them GDH1, HOM2, GLY1, IMD3/4, PRO3, PYC2 and RVB1, and a few that SEC-MS
sees at 3-10x their mass without a parsable annotation (HSP60, HSP10, HSP26, SAH1).

For each candidate (non-membrane, >= 20 copies):
  1. oligomer state n: UniProt "Homo<n>mer" text (inventory.subunit_oligomer), or CURATED below
  2. RCSB sequence search (mmseqs) with the full UniProt sequence, identity >= MIN_ID, e-value <= 1e-10; hits in order of
     identity; the first entry whose assembly 1 is a homo-n-mer of the hit entity (one polymer entity, n instances) and
     whose chains cover >= MIN_COV of the yeast sequence in the alignment
     (every biological assembly of the entry is checked, not only the first)
  3. the yeast AlphaFold DB model (v6 proteome tar), mature form and pLDDT >= 50 as for library monomers
     (build_structs.process_af), superposed onto each chain of that assembly by the aligned C-alphas (gemmi global
     alignment, BLOSUM62) -> n copies; kept if the median per-chain RMSD <= MAX_RMSD and C-alpha pairs closer than
     0.35 nm between copies <= MAX_CLOSE per bead
Output: pipeline/data/homolog_oligomers/templates.tsv and beads.npz ({acc: (n*m, 3) nm, centred}); rejected candidates
with their reason in the same table.
  python scripts/prep_homolog_oligomers.py RUN_WORK   (RUN_WORK: a build's work folder, for its oligomers.csv)
"""
import os, sys, io, gzip, json, tarfile, time
import numpy as np
import pandas as pd
import requests
import gemmi

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, f"{HERE}/../pipeline")
from config import DATA, AFDB_TAR, PDB
import processing as PROC
import inventory as inv

OUT = f"{DATA}/homolog_oligomers"
MIN_ID = 0.25
MIN_COV = 0.6
MIN_COPIES = 20
MAX_RMSD = 1.0        # nm, median over chains (domain motions beyond this: the template does not fit)
MAX_CLOSE = 0.01      # C-alpha pairs between copies closer than 0.35 nm, per bead
UA = {"User-Agent": "generic-client/1.0"}
CURATED = {   # gene: (n, why) - checked against the homolog assembly found (logged)
    "HSP60": (14, "chaperonin: two heptameric rings (GroEL fold); UniProt has no subunit text"),
    "HSP10": (7, "co-chaperonin heptamer (GroES fold); UniProt says homohexamer by similarity"),
    "HSP26": (24, "small heat-shock protein 24-mer; UniProt says 'present in large complexes'"),
    "SAH1": (4, "S-adenosylhomocysteine hydrolase tetramer; UniProt has no subunit text"),
}


def kabsch(P, Q):
    pc, qc = P.mean(0), Q.mean(0)
    H = (P - pc).T @ (Q - qc); U, S, Vt = np.linalg.svd(H); d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    return R, qc - pc @ R.T


def seq_search(seq):
    q = {"query": {"type": "terminal", "service": "sequence",
                   "parameters": {"evalue_cutoff": 1e-10, "identity_cutoff": MIN_ID, "sequence_type": "protein", "value": seq}},
         "return_type": "polymer_entity",
         "request_options": {"paginate": {"start": 0, "rows": 60}, "results_verbosity": "verbose"}}
    for _ in range(3):
        r = requests.post("https://search.rcsb.org/rcsbsearch/v2/query", json=q, headers=UA, timeout=120)
        if r.status_code == 204:
            return []
        if r.ok:
            out = []
            for h in r.json().get("result_set", []):
                ident = None
                for s in h.get("services", []):
                    for nd in s.get("nodes", []):
                        for mc in nd.get("match_context", []):
                            ident = max(ident or 0, mc.get("sequence_identity", 0))
                out.append((h["identifier"], ident or 0.0))
            return sorted(out, key=lambda x: -x[1])
        time.sleep(5)
    return []


def assembly_ok(pdb, n):
    """id of the first biological assembly of the entry that is a homo-n-mer (one polymer entity, n instances), or None"""
    r = requests.get(f"https://data.rcsb.org/rest/v1/core/entry/{pdb}", headers=UA, timeout=60)
    ids = r.json().get("rcsb_entry_container_identifiers", {}).get("assembly_ids", ["1"]) if r.ok else ["1"]
    for aid in ids[:6]:
        a = requests.get(f"https://data.rcsb.org/rest/v1/core/assembly/{pdb}/{aid}", headers=UA, timeout=60)
        if not a.ok:
            continue
        ai = a.json().get("rcsb_assembly_info", {})
        if ai.get("polymer_entity_count") == 1 and ai.get("polymer_entity_instance_count") == n:
            return aid
    return None


def fetch(pdb, aid="1"):
    path = f"{PDB}/{pdb}-assembly{aid}.cif.gz"
    if not os.path.exists(path):
        r = requests.get(f"https://files.rcsb.org/download/{pdb}-assembly{aid}.cif.gz", headers=UA, timeout=300); r.raise_for_status()
        open(path, "wb").write(r.content)
    return path


def chain_ca(ch):
    seq, xyz = [], []
    for res in ch:
        a = res.find_atom("CA", "*")
        info = gemmi.find_tabulated_residue(res.name)
        if a is None or info is None or not info.is_amino_acid():
            continue
        seq.append(info.one_letter_code.upper() if info.one_letter_code.strip() else "X"); xyz.append([a.pos.x, a.pos.y, a.pos.z])
    return "".join(seq), np.array(xyz) / 10.0


def align_map(a, b):
    """indices i in a, j in b of aligned residue pairs (global alignment, BLOSUM62)"""
    sc = gemmi.AlignmentScoring("b")
    res = gemmi.align_string_sequences(gemmi.expand_one_letter_sequence(a, gemmi.ResidueKind.AA),
                                       gemmi.expand_one_letter_sequence(b, gemmi.ResidueKind.AA), [], sc)
    ga, gb = res.add_gaps(a, 1), res.add_gaps(b, 2)
    i = j = 0; pairs = []
    for x, y in zip(ga, gb):
        if x != "-" and y != "-":
            pairs.append((i, j))
        if x != "-":
            i += 1
        if y != "-":
            j += 1
    return pairs


def af_models(accs):
    out = {}
    with tarfile.open(AFDB_TAR) as tf:
        for m in tf:
            nm = os.path.basename(m.name)
            if nm.endswith(".cif.gz") and "-F1-" in nm and nm.split("-")[1] in accs:
                st = gemmi.make_structure_from_block(gemmi.cif.read_string(gzip.decompress(tf.extractfile(m).read()).decode())[0])
                rows = [(r.seqid.num, gemmi.find_tabulated_residue(r.name).one_letter_code.upper(), a.pos.x / 10, a.pos.y / 10, a.pos.z / 10, a.b_iso)
                        for r in st[0][0] for a in [r.find_atom("CA", "*")] if a is not None]
                out[nm.split("-")[1]] = rows
    return out


def main():
    work = sys.argv[1]
    os.makedirs(OUT, exist_ok=True)
    ol = pd.read_csv(f"{work}/results/inventory/oligomers.csv")
    u = pd.read_csv(f"{DATA}/uniprot_yeast.tsv", sep="\t")
    u.columns = ["uniprot", "reviewed", "orf", "gene", "length", "mass_da", "cc", "go_cc", "tm", "subunit", "name"]
    tm = dict(zip(u.uniprot, u.tm.fillna("").str.count("TRANSMEM")))
    gene_acc = dict(zip(u.gene, u.uniprot))
    seqs = PROC._seqs()
    cand = ol[(ol.uniprot_oligomer > 1) & ol.lib_id.isna() & (ol.copies >= MIN_COPIES)][["ing_id", "uniprot", "uniprot_oligomer", "copies"]]
    cand = cand.rename(columns={"ing_id": "gene", "uniprot_oligomer": "n"}); cand["why"] = "UniProt"
    for g, (n, why) in CURATED.items():
        a = gene_acc.get(g)
        if a is None:
            continue
        cand = cand[cand.uniprot != a]
        cop = float(ol.loc[ol.uniprot == a, "copies"].iloc[0]) if (ol.uniprot == a).any() else np.nan
        cand = pd.concat([cand, pd.DataFrame([dict(gene=g, uniprot=a, n=n, copies=cop, why="curated: " + why)])])
    cand = cand[[tm.get(a, 0) == 0 for a in cand.uniprot]].sort_values("copies", ascending=False)
    print(f"{len(cand)} candidates (non-membrane)", flush=True)
    af = af_models(set(cand.uniprot))
    rows, beads = [], {}
    for c in cand.itertuples():
        rec = dict(gene=c.gene, uniprot=c.uniprot, n=int(c.n), copies=c.copies, why=c.why)
        seq = seqs.get(c.uniprot, "")
        if c.uniprot not in af or not seq:
            rows.append(dict(rec, status="no_af_model")); continue
        hits = seq_search(seq)
        chosen = None
        for ent, ident in hits[:40]:
            pdb = ent.split("_")[0]
            aid = assembly_ok(pdb, int(c.n))
            if aid:
                chosen = (pdb, ent, ident, aid); break
        if chosen is None:
            rows.append(dict(rec, status="no_homolog_assembly", hits=len(hits))); continue
        pdb, ent, ident, aid = chosen
        st = gemmi.read_structure(fetch(pdb, aid)); st.remove_ligands_and_waters()
        afr = af[c.uniprot]
        afseq = "".join(r[1] for r in afr); afxyz = np.array([r[2:5] for r in afr]); afnum = np.array([r[0] for r in afr]); pl = np.array([r[5] for r in afr])
        removed = np.isin(afnum, np.array(PROC.removed(c.uniprot), int))
        keep = (pl >= 50) & ~removed
        if keep.sum() < 10:
            keep = ~removed
        placed, rms, covs = [], [], []
        for ch in st[0]:
            cs, cx = chain_ca(ch)
            if len(cs) < 20:
                continue
            pr = align_map(afseq, cs)
            if len(pr) < 20:
                continue
            I = np.array([p[0] for p in pr]); J = np.array([p[1] for p in pr])
            R, t = kabsch(afxyz[I], cx[J])
            rms.append(float(np.sqrt(((afxyz[I] @ R.T + t - cx[J]) ** 2).sum(1).mean())))
            covs.append(len(pr) / len(afseq))
            placed.append(afxyz[keep] @ R.T + t)
        if len(placed) != int(c.n) or min(covs) < MIN_COV:
            rows.append(dict(rec, status="bad_mapping", pdb=pdb, identity=ident, chains=len(placed), coverage=min(covs) if covs else 0)); continue
        from scipy.spatial import cKDTree
        close = 0
        for i in range(len(placed)):
            ti = cKDTree(placed[i])
            for j in range(i + 1, len(placed)):
                close += int((ti.query(placed[j])[0] < 0.35).sum())
        X = np.vstack(placed)
        if np.median(rms) > MAX_RMSD or close > MAX_CLOSE * len(X):
            rows.append(dict(rec, status="poor_fit", pdb=pdb, identity=round(ident, 3), rmsd_nm_median=round(float(np.median(rms)), 2),
                             contacts_lt_0p35nm=close, beads=len(X))); continue
        beads[c.uniprot] = (X - X.mean(0)).astype(np.float32)
        rows.append(dict(rec, status="ok", pdb=pdb, assembly=aid, entity=ent, identity=round(ident, 3), chains=len(placed),
                         coverage=round(min(covs), 3), rmsd_nm_median=round(float(np.median(rms)), 2), beads=len(X),
                         contacts_lt_0p35nm=close, frac_kept=round(float(keep.mean()), 3)))
        print(f"{c.gene:8s} n={c.n:<3d} {pdb} id {ident:.2f} cov {min(covs):.2f} rmsd {np.median(rms):.2f} nm close {close}", flush=True)
    t = pd.DataFrame(rows)
    t.to_csv(f"{OUT}/templates.tsv", sep="\t", index=False)
    np.savez_compressed(f"{OUT}/beads.npz", **beads)
    print(t.status.value_counts().to_dict(), "| copies covered:", round(t[t.status == "ok"].copies.sum() / 1e6, 2), "M of",
          round(t.copies.sum() / 1e6, 2), "M")


if __name__ == "__main__":
    main()
