"""
PriorAuthPilot - Policy RAG pipeline (owner: Yashasvi)

What it does:
  1. Reads config/chunking_strategy.yaml
  2. Loads each policy file and splits it at its section headings
  3. Embeds each chunk with all-MiniLM-L6-v2 (384-dim vectors)
  4. Stores the vectors in a FAISS index (data/index/)
  5. Answers questions by returning the most relevant policy chunks,
     filtered by payer, procedure code and jurisdiction

Usage (run from the repo root):
  pip install -r requirements.txt
  python src/rag/rag_pipeline.py build
  python src/rag/rag_pipeline.py query "How long must conservative treatment last?" --payer Medicare --jurisdiction JK
  python src/rag/rag_pipeline.py demo
  python src/rag/rag_pipeline.py eval
  python src/rag/rag_pipeline.py compare
  python src/rag/rag_pipeline.py verify-citations
  python src/rag/rag_pipeline.py export-metadata
  python src/rag/rag_pipeline.py query "MRI rules" --payer Medicare --state MA

Options for every command:
  --backend auto|faiss|tfidf|hybrid
                               faiss = embeddings (default when installed), tfidf = keyword search,
                               hybrid = both, merged with reciprocal rank fusion
  --no-section-names           embed chunks WITHOUT the section heading prefix (experiment)
  --rerank                     re-score the top 10 candidates with a cross-encoder model

Using it from Python (e.g. from the agent):
  from rag_pipeline import get_retriever
  r = get_retriever()   # same defaults as the CLI: embeddings + section names + rerank
  results = r.search("documentation needed", payer="Medicare",
                     procedure_code="72148", jurisdiction="JK", k=3)
  # each result: chunk_id, payer, jurisdiction, section, text, score, ...
  # an empty list means no policy matched the filters -> route to a human

Note: the first run downloads the embedding and reranker models (~180 MB),
so run it once with internet before presenting.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config" / "chunking_strategy.yaml"
INDEX_DIR = REPO_ROOT / "data" / "index"
INDEX_FILE = INDEX_DIR / "policies.faiss"
CHUNKS_FILE = INDEX_DIR / "chunks.json"
STATE_MAP_PATH = REPO_ROOT / "config" / "state_jurisdiction.yaml"
BLIND_EVAL_PATH = REPO_ROOT / "config" / "blind_eval_questions.yaml"
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RERANK_CANDIDATES = 10


# ---------------------------------------------------------------- chunking

def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _norm(line):
    """Lowercase, trim, drop a trailing colon, collapse spaces."""
    return re.sub(r"\s+", " ", line.strip().rstrip(":")).lower()


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def split_into_sections(text, headings, skip_headings=()):
    """Split text at lines that exactly match one of the configured headings.
    Text before the first heading (title, disclaimer) is not indexed.
    A skip heading ends the current section, and its own text is not indexed."""
    heading_lookup = {_norm(h): h for h in headings}
    skip_lookup = {_norm(h) for h in skip_headings}
    sections, current, buffer = [], None, []
    for line in text.splitlines():
        key = _norm(line)
        if key in heading_lookup or key in skip_lookup:
            if current is not None:
                sections.append((current, " ".join(buffer).strip()))
            current = heading_lookup.get(key)  # None for skip headings
            buffer = []
        elif current is not None and line.strip():
            buffer.append(line.strip())
    if current is not None:
        sections.append((current, " ".join(buffer).strip()))

    found = {name for name, _ in sections}
    missing = [h for h in headings if h not in found]
    return sections, missing


def window(words, max_words, overlap):
    """Break an over-long section into overlapping word windows."""
    if len(words) <= max_words:
        return [" ".join(words)]
    step = max_words - overlap
    return [" ".join(words[i:i + max_words])
            for i in range(0, len(words) - overlap, step)]


def build_chunks(config, warn=True):
    defaults = config.get("defaults", {})
    max_words = defaults.get("max_words", 180)
    overlap = defaults.get("overlap_words", 30)
    chunks = []

    for policy in config["policies"]:
        path = REPO_ROOT / policy["file"]
        if not path.exists():
            sys.exit(f"ERROR: policy file not found: {path}")
        text = path.read_text(encoding="utf-8")
        sections, missing = split_into_sections(text, policy["sections"],
                                                policy.get("skip_sections", []))
        codes = policy.get("procedure_codes") or [policy["procedure_code"]]
        if missing and warn:
            print(f"WARNING [{policy['policy_id']}]: headings not found in file: {missing}")

        for section_name, body in sections:
            if not body:
                continue
            parts = window(body.split(), max_words, overlap)
            for i, part in enumerate(parts):
                suffix = f"__part{i + 1}" if len(parts) > 1 else ""
                chunks.append({
                    # stable id, so rules in criteria_rules.yaml can cite it
                    "chunk_id": f"{policy['policy_id']}::{_slug(section_name)}{suffix}",
                    "policy_id": policy["policy_id"],
                    "payer": policy["payer"],
                    "jurisdiction": str(policy.get("jurisdiction", "national")),
                    "document_type": policy.get("document_type", ""),
                    "procedure_codes": [str(code) for code in codes],
                    "section": section_name,
                    "synthetic": bool(policy.get("synthetic", False)),
                    "source_file": policy["file"],
                    "text": part,
                })
    return chunks


def embed_text(chunk, use_section_names=True):
    """Text that actually gets embedded. The section-name prefix is optional
    so we can measure whether it helps or hurts retrieval."""
    if use_section_names:
        return f"{chunk['payer']} | {chunk['section']}: {chunk['text']}"
    return f"{chunk['payer']}: {chunk['text']}"


def jurisdiction_for_state(state):
    """Map a US state code (e.g. 'MA') to its Medicare A/B MAC jurisdiction (e.g. 'JK')
    using config/state_jurisdiction.yaml. Returns None if the state is unknown."""
    if not state:
        return None
    if not STATE_MAP_PATH.exists():
        sys.exit(f"ERROR: state map not found: {STATE_MAP_PATH}")
    with open(STATE_MAP_PATH, encoding="utf-8") as f:
        mapping = yaml.safe_load(f)["jurisdictions"]
    state = state.strip().upper()
    for jurisdiction, states in mapping.items():
        if state in [x.upper() for x in states]:
            return jurisdiction
    return None


def matches_filters(chunk, payer=None, procedure_code=None, jurisdiction=None):
    if payer and payer.lower() not in chunk["payer"].lower():
        return False
    if procedure_code and str(procedure_code) not in chunk["procedure_codes"]:
        return False
    if jurisdiction:
        j = chunk.get("jurisdiction", "national").lower()
        if j not in (jurisdiction.lower(), "national"):
            return False
    return True


# --------------------------------------------------------------- backends

def faiss_available():
    try:
        import faiss  # noqa: F401
        from sentence_transformers import SentenceTransformer  # noqa: F401
        return True
    except ImportError:
        return False


def resolve_backend(requested="auto", quiet=False):
    if requested in ("faiss", "hybrid") or (requested == "auto" and faiss_available()):
        if not faiss_available():
            sys.exit("ERROR: faiss / sentence-transformers not installed. "
                     "Run: python -m pip install -r requirements.txt")
        if requested == "hybrid":
            try:
                import sklearn  # noqa: F401
            except ImportError:
                sys.exit("ERROR: hybrid mode also needs scikit-learn: python -m pip install scikit-learn")
            return "hybrid"
        return "faiss"
    try:
        import sklearn  # noqa: F401
    except ImportError:
        sys.exit("ERROR: install requirements first:  python -m pip install -r requirements.txt")
    if requested == "auto" and not quiet:
        print("NOTE: faiss / sentence-transformers not installed. "
              "Running in TF-IDF FALLBACK mode (not the real embedding pipeline).")
    return "tfidf"


RRF_K = 60  # standard reciprocal rank fusion constant


_model = None


def encode(texts):
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    vecs = _model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return np.asarray(vecs, dtype="float32")


def resolve_rerank(use_rerank="auto", quiet=False):
    """'auto' (the default everywhere) = rerank whenever sentence-transformers is
    installed, so the CLI and Python callers get the same behaviour."""
    if use_rerank == "auto":
        if faiss_available():
            return True
        if not quiet:
            print("NOTE: sentence-transformers not installed, so reranking is off.")
        return False
    if use_rerank and not faiss_available():
        sys.exit("ERROR: reranking needs sentence-transformers: python -m pip install -r requirements.txt")
    return bool(use_rerank)


_reranker = None


def rerank(query, candidates, use_section_names=True):
    """Cross-encoder reranking: the model reads the question and each candidate
    together, which captures intent better than comparing separate vectors."""
    global _reranker
    if not candidates:
        return candidates
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder(RERANK_MODEL)
    pairs = [(query, embed_text(c, use_section_names)) for c in candidates]
    scores = _reranker.predict(pairs, show_progress_bar=False)
    rescored = [{**c, "score": round(float(s), 4)} for c, s in zip(candidates, scores)]
    return sorted(rescored, key=lambda c: -c["score"])


class Retriever:
    """Holds the chunks plus either a FAISS index (embeddings) or a TF-IDF matrix (keywords)."""

    def __init__(self, chunks, backend, use_section_names=True, use_rerank="auto"):
        self.chunks = chunks
        self.backend = backend
        self.use_section_names = use_section_names
        self.rerank = resolve_rerank(use_rerank, quiet=True)
        texts = [embed_text(c, use_section_names) for c in chunks]
        if backend in ("faiss", "hybrid"):
            import faiss
            vectors = encode(texts)
            self.index = faiss.IndexFlatIP(vectors.shape[1])  # inner product on unit vectors = cosine
            self.index.add(vectors)
        if backend in ("tfidf", "hybrid"):
            from sklearn.feature_extraction.text import TfidfVectorizer
            self.vectorizer = TfidfVectorizer(stop_words="english")
            self.matrix = self.vectorizer.fit_transform(texts)

    @classmethod
    def load_saved(cls, chunks, use_section_names):
        """Reuse the FAISS index saved by `build`, but only if it matches the
        current policies and settings; otherwise return None."""
        if not (INDEX_FILE.exists() and CHUNKS_FILE.exists()):
            return None
        with open(CHUNKS_FILE, encoding="utf-8") as f:
            meta = json.load(f)
        if (meta.get("backend") != "faiss" or meta.get("chunks") != chunks
                or meta.get("use_section_names", True) != use_section_names):
            return None
        import faiss
        r = cls.__new__(cls)
        r.chunks, r.backend, r.use_section_names = chunks, "faiss", use_section_names
        r.rerank = False
        r.index = faiss.read_index(str(INDEX_FILE))
        return r

    def _rank_embeddings(self, query):
        scores, ids = self.index.search(encode([query]), len(self.chunks))
        return [(float(s), int(i)) for s, i in zip(scores[0], ids[0]) if i >= 0]

    def _rank_keywords(self, query):
        from sklearn.metrics.pairwise import cosine_similarity
        sims = cosine_similarity(self.vectorizer.transform([query]), self.matrix)[0]
        return sorted(((float(s), i) for i, s in enumerate(sims)), key=lambda x: -x[0])

    def search(self, query, payer=None, procedure_code=None, jurisdiction=None, k=3):
        if self.backend == "faiss":
            ranked = self._rank_embeddings(query)
        elif self.backend == "tfidf":
            ranked = self._rank_keywords(query)
        else:
            # Hybrid: reciprocal rank fusion. Each method votes 1 / (60 + rank);
            # chunks ranked high by either method rise to the top.
            fused = {}
            for ranking in (self._rank_embeddings(query), self._rank_keywords(query)):
                for rank, (_, i) in enumerate(ranking, 1):
                    fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank)
            ranked = sorted(((score, i) for i, score in fused.items()), key=lambda x: -x[0])

        # FAISS has no built-in metadata filtering, so filter here after ranking.
        limit = max(k, RERANK_CANDIDATES) if self.rerank else k
        results = []
        for score, i in ranked:
            c = self.chunks[i]
            if not matches_filters(c, payer, procedure_code, jurisdiction):
                continue
            results.append({**c, "score": round(score, 4)})
            if len(results) == limit:
                break
        if self.rerank:
            results = rerank(query, results, self.use_section_names)[:k]
        return results


def get_retriever(backend="auto", use_section_names=True, quiet=False, use_rerank="auto"):
    """Main entry point for other code. Defaults match the CLI:
    embeddings (FAISS) + section names + reranking."""
    chunks = build_chunks(load_config(), warn=not quiet)
    backend = resolve_backend(backend, quiet=quiet)
    r = None
    if backend == "faiss":
        r = Retriever.load_saved(chunks, use_section_names)
    if r is None:
        r = Retriever(chunks, backend, use_section_names, use_rerank=False)
    r.rerank = resolve_rerank(use_rerank, quiet=quiet)
    return r


def describe(r):
    return f"(backend: {r.backend}, section names: {r.use_section_names}, rerank: {r.rerank})"


# ------------------------------------------------------------------- build

def cmd_build(args):
    chunks = build_chunks(load_config())
    if not chunks:
        sys.exit("ERROR: no chunks produced. Check section headings in the YAML.")
    backend = resolve_backend(args.backend)
    use_names = not args.no_section_names
    r = Retriever(chunks, backend, use_names)
    INDEX_DIR.mkdir(parents=True, exist_ok=True)

    dim = None
    if backend in ("faiss", "hybrid"):
        import faiss
        faiss.write_index(r.index, str(INDEX_FILE))
        dim = r.index.d
    with open(CHUNKS_FILE, "w", encoding="utf-8") as f:
        # "faiss" here means the saved file holds the embedding index
        json.dump({"backend": "faiss" if dim else backend, "model": MODEL_NAME, "dim": dim,
                   "use_section_names": use_names, "chunks": chunks}, f, indent=2)

    print(f"Built index: {len(chunks)} chunks from "
          f"{len({c['policy_id'] for c in chunks})} policies (backend: {backend}"
          f"{', ' + str(dim) + '-dim vectors' if dim else ''}, section names: {use_names})")
    for c in chunks:
        flag = " [SYNTHETIC]" if c["synthetic"] else ""
        print(f"  - {c['chunk_id']}  ({len(c['text'].split())} words, "
              f"jurisdiction={c['jurisdiction']}){flag}")


# ------------------------------------------------------------------ search

def print_results(query, results):
    print(f"\nQUERY: {query}")
    if not results:
        print("  (no matching chunks for those filters)")
    for rank, r in enumerate(results, 1):
        flag = "  [SYNTHETIC SAMPLE]" if r["synthetic"] else ""
        print(f"\n  #{rank}  score={r['score']}  {r['chunk_id']}{flag}")
        print(f"      payer={r['payer']} | jurisdiction={r['jurisdiction']} | "
              f"section={r['section']} | file={r['source_file']}")
        print(f"      {r['text']}")


def cmd_query(args):
    jurisdiction = args.jurisdiction
    if args.state:
        jurisdiction = jurisdiction_for_state(args.state)
        if jurisdiction is None:
            sys.exit(f"ERROR: unknown state code '{args.state}' (see config/state_jurisdiction.yaml)")
        print(f"(state {args.state.upper()} -> Medicare jurisdiction {jurisdiction})")
    r = get_retriever(args.backend, not args.no_section_names, use_rerank=args.rerank)
    print(describe(r))
    print_results(args.question, r.search(args.question, args.payer, args.procedure,
                                          jurisdiction, args.k))


DEMO_QUERIES = [
    ("How many weeks of conservative treatment are needed before a lumbar MRI?", "Medicare"),
    ("Which symptoms allow an MRI without waiting six weeks?", None),
    ("What records must be sent with the prior authorization request?", "SampleCommercial"),
]


def cmd_demo(args):
    r = get_retriever(args.backend, not args.no_section_names, use_rerank=args.rerank)
    print(describe(r))
    for q, payer in DEMO_QUERIES:
        print_results(f"{q}  (payer filter: {payer or 'none'})",
                      r.search(q, payer, "72148", k=2))


# -------------------------------------------------------------------- eval
M = "medicare_lcd_lumbar_mri::"
C = "commercial_lumbar_mri::"

# (difficulty, question, payer filter, procedure code, chunk that should come back)
# "easy" questions reuse words from the policy text.
# "hard" questions are reworded the way a clinician or staff member would ask.
EVAL_SET = [
    ("easy", "minimum duration of physical therapy or medication before imaging", "Medicare", "72148",
     M + "coverage_indications_limitations_and_or_medical_necessity"),
    ("easy", "bladder dysfunction or saddle numbness", "Medicare", "72148", M + "red_flag_conditions"),
    ("easy", "repeat MRI within a year", "Medicare", "72148", M + "limitations"),
    ("easy", "what should the medical record include", "Medicare", "72148", M + "documentation_requirements"),
    ("easy", "request submitted after the service was performed", "SampleCommercial", "72148",
     C + "precertification_requirements"),
    ("easy", "when is the scan not medically necessary", "SampleCommercial", "72148",
     C + "not_medically_necessary"),
    ("easy", "clinical notes from the last 60 days", "SampleCommercial", "72148",
     C + "documentation_requirements"),
    ("easy", "pre-operative planning for scheduled surgery", "SampleCommercial", "72148",
     C + "medical_necessity_criteria"),

    ("hard", "How many weeks of conservative treatment are needed before a lumbar MRI?", "Medicare", "72148",
     M + "coverage_indications_limitations_and_or_medical_necessity"),
    ("hard", "Which symptoms allow an MRI without waiting six weeks?", "Medicare", "72148",
     M + "red_flag_conditions"),
    ("hard", "What records must be sent with the prior authorization request?", "SampleCommercial", "72148",
     C + "documentation_requirements"),
    ("hard", "Patient suddenly can't control their bladder, can we scan today?", "Medicare", "72148",
     M + "red_flag_conditions"),
    ("hard", "Will Medicare pay for a back scan if the pain started two weeks ago and nothing looks alarming?",
     "Medicare", "72148", M + "limitations"),
    ("hard", "Can we still get approval if the scan was already done?", "SampleCommercial", "72148",
     C + "precertification_requirements"),
    ("hard", "What does the chart need to say about the therapy the patient already tried?", "Medicare", "72148",
     M + "documentation_requirements"),
    ("hard", "Does the plan cover a scan for someone with no symptoms, just to check?", "SampleCommercial", "72148",
     C + "not_medically_necessary"),

    # one reworded question for each of the other commercial policies
    ("hard", "She drops things and walks unsteadily, does she have to finish six weeks of therapy before a neck scan?",
     "SampleCommercial", "72141", "commercial_cervical_mri::medical_necessity_criteria"),
    ("hard", "The X-ray already shows bone-on-bone arthritis, will the plan also pay for a knee MRI?",
     "SampleCommercial", "73721", "commercial_knee_mri::not_medically_necessary"),
    ("hard", "He has had the same migraines for ten years and his neuro exam is normal, can he get a head scan?",
     "SampleCommercial", "70553", "commercial_brain_mri::not_medically_necessary"),
    ("hard", "The first back injection only helped for three weeks, can we book another one?",
     "SampleCommercial", "62323", "commercial_lumbar_esi::medical_necessity_criteria"),
    ("hard", "What paperwork does the surgeon need to send for a knee replacement?",
     "SampleCommercial", "27447", "commercial_total_knee_arthroplasty::documentation_requirements"),
    ("hard", "She only wore her breathing machine a couple of hours a night this month, will the plan keep paying?",
     "SampleCommercial", "E0601", "commercial_sleep_apnea::medical_necessity_criteria"),
]


def load_eval_set():
    """Built-in questions plus any 'blind' questions written by people who did
    not see the policies (config/blind_eval_questions.yaml)."""
    items = list(EVAL_SET)
    if BLIND_EVAL_PATH.exists():
        with open(BLIND_EVAL_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for q in data.get("questions") or []:
            # expected_chunk may be one id or a list of equally acceptable ids
            items.append(("blind", q["question"], q.get("payer"),
                          str(q["procedure_code"]), q["expected_chunk"]))
    return items


def difficulties(rows):
    return [d for d in ("easy", "hard", "blind") if any(r["difficulty"] == d for r in rows)]


def run_eval(retriever, k=3):
    known = {c["chunk_id"] for c in retriever.chunks}
    rows = []
    for difficulty, q, payer, code, expected in load_eval_set():
        accepted = expected if isinstance(expected, list) else [expected]
        for cid in accepted:
            if cid not in known:
                print(f"WARNING: expected chunk does not exist: {cid}  (question: {q})")
        ids = [r["chunk_id"] for r in retriever.search(q, payer, code, k=k)]
        rows.append({"difficulty": difficulty, "question": q, "expected": " | ".join(accepted),
                     "top": ids[0] if ids else None,
                     "hit1": bool(ids) and ids[0] in accepted,
                     "hitk": any(i in accepted for i in ids)})
    return rows


def summarize(rows, difficulty):
    sub = [r for r in rows if r["difficulty"] == difficulty]
    return sum(r["hit1"] for r in sub), sum(r["hitk"] for r in sub), len(sub)


def cmd_eval(args):
    r = get_retriever(args.backend, not args.no_section_names, use_rerank=args.rerank)
    print(describe(r) + "\n")
    rows = run_eval(r, args.k)
    for row in rows:
        status = "PASS" if row["hit1"] else (f"top-{args.k}" if row["hitk"] else "MISS")
        print(f"  {status:6} [{row['difficulty']}] {row['question']}")
        if not row["hit1"]:
            print(f"         expected {row['expected']}, got {row['top']}")
    for d in difficulties(rows):
        h1, hk, n = summarize(rows, d)
        print(f"\n{d.upper():5} Hit@1: {h1}/{n}   Hit@{args.k}: {hk}/{n}", end="")
    h1, hk, n = sum(x["hit1"] for x in rows), sum(x["hitk"] for x in rows), len(rows)
    print(f"\nALL   Hit@1: {h1}/{n} ({h1 / n:.0%})   Hit@{args.k}: {hk}/{n} ({hk / n:.0%})")


def cmd_compare(args):
    # (backend, section names, rerank)
    configs = [("tfidf", True, False), ("tfidf", False, False)]
    if faiss_available():
        configs += [("faiss", True, False), ("faiss", False, False),
                    ("hybrid", True, False), ("hybrid", False, False),
                    ("faiss", True, True), ("hybrid", True, True)]
    else:
        print("NOTE: faiss / sentence-transformers not installed, so only keyword search is compared.\n")

    k = args.k
    results = []
    for backend, names, use_rerank in configs:
        rows = run_eval(get_retriever(backend, names, quiet=True, use_rerank=use_rerank), k)
        results.append((backend, names, use_rerank, rows))

    base = {"tfidf": "Keyword (TF-IDF)", "faiss": "Embeddings (FAISS)", "hybrid": "Hybrid (both)"}

    def label(backend, use_rerank):
        return base[backend] + (" + rerank" if use_rerank else "")

    groups = difficulties(results[0][3])
    header = f"{'Method':28} {'Section names':14}"
    for d in groups + ["all"]:
        header += f" {d.capitalize() + ' @1':>9} {d.capitalize() + ' @' + str(k):>9}"
    print(header)
    print("-" * len(header))
    for backend, names, use_rerank, rows in results:
        line = f"{label(backend, use_rerank):28} {('yes' if names else 'no'):14}"
        t1 = tk = tn = 0
        for d in groups:
            h1, hk, n = summarize(rows, d)
            t1, tk, tn = t1 + h1, tk + hk, tn + n
            line += f" {f'{h1}/{n}':>9} {f'{hk}/{n}':>9}"
        line += f" {f'{t1}/{tn}':>9} {f'{tk}/{tn}':>9}"
        print(line)

    print("\nQuestions missed at #1:")
    for backend, names, use_rerank, rows in results:
        misses = [r for r in rows if not r["hit1"]]
        print(f"\n  {label(backend, use_rerank)}, section names {'yes' if names else 'no'}: "
              f"{len(misses)} missed")
        for r in misses:
            print(f"    - [{r['difficulty']}] {r['question']}")


# --------------------------------------------------------- verify-citations
RULES_PATH = REPO_ROOT / "config" / "criteria_rules.yaml"
METADATA_FILE = REPO_ROOT / "data" / "processed" / "policies_metadata.csv"
ICD_CODE = re.compile(r"\b[A-Z][0-9]{2}\.[0-9A-Z]{1,4}\b")


def _collect_rules(node, found=None):
    """Walk criteria_rules.yaml whatever its layout and collect every rule
    (a mapping with a 'rule' key), its basis, and all *cites_chunk values."""
    found = [] if found is None else found
    if isinstance(node, dict):
        if "rule" in node:
            cites = []
            for key, value in node.items():
                if key.endswith("cites_chunk") and value not in (None, ""):
                    cites += [str(v) for v in (value if isinstance(value, list) else [value]) if v]
            found.append({"rule": str(node["rule"]),
                          "basis": str(node.get("basis") or "policy"),
                          "cites": cites})
        for value in node.values():
            if isinstance(value, (dict, list)):
                _collect_rules(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect_rules(item, found)
    return found


def cmd_verify_citations(args):
    path = Path(args.rules)
    if not path.exists():
        sys.exit(f"ERROR: rules file not found: {path}")
    with open(path, encoding="utf-8") as f:
        rules = _collect_rules(yaml.safe_load(f))
    if not rules:
        sys.exit("ERROR: no rules found in the rules file.")
    chunks = {c["chunk_id"]: c for c in build_chunks(load_config(), warn=False)}

    def is_assumption(r):
        return "assumption" in r["basis"].lower()

    def is_translation(r):
        return "translation" in r["basis"].lower()

    print(f"Checking {len(rules)} rule(s) in {path.name} against {len(chunks)} policy chunks\n")

    # Check 1: does every cited chunk exist?
    checked = found = missing = skipped = 0
    for r in rules:
        print(f"  rule: {r['rule']}   (basis: {r['basis']})")
        if is_assumption(r):
            skipped += 1
            print("    SKIPPED  team assumption, no policy citation expected")
            continue
        if not r["cites"]:
            missing += 1
            print("    FAIL     no citation")
            continue
        for cid in r["cites"]:
            ok = cid in chunks
            checked += 1
            found += ok
            missing += not ok
            print(f"    {'PASS' if ok else 'FAIL'}     {cid}")

    # Check 2 (heuristic): diagnosis codes and numbers in a rule
    # should appear in at least one of the sections it cites.
    print("\nSupport check (heuristic: codes and numbers in each rule vs. cited text):")
    warnings = notes = 0
    for r in rules:
        if is_assumption(r):
            print(f"  SKIPPED  {r['rule']}  (team assumption)")
            continue
        text = " ".join(chunks[c]["text"] for c in r["cites"] if c in chunks)
        terms = ICD_CODE.findall(r["rule"]) + re.findall(r"(?<![\w.])\d+(?![\w.])", r["rule"])
        unsupported = [t for t in terms if t not in text]
        if not unsupported:
            print(f"  OK       {r['rule']}")
        elif is_translation(r):
            notes += 1
            print(f"  NOTE     {r['rule']}")
            print(f"           not literally in cited text (expected, clinical code translation): "
                  f"{', '.join(unsupported)}")
        else:
            warnings += 1
            print(f"  WARN     {r['rule']}")
            print(f"           not found in cited text: {', '.join(unsupported)}")

    print(f"\nResult: {found}/{checked} citations exist, "
          f"{missing} missing, {skipped} team assumption(s) skipped, "
          f"{warnings} warning(s), {notes} note(s)")
    if missing:
        sys.exit(1)


# --------------------------------------------------------- export-metadata
def cmd_export_metadata(args):
    """Write one row per (policy, procedure code) for loading into the
    Snowflake POLICIES table. Policy text stays in the files; this is metadata."""
    import csv
    config = load_config()
    chunks = build_chunks(config, warn=False)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = 0
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["policy_id", "payer_name", "procedure_code", "document_type",
                    "jurisdiction", "synthetic", "source_file", "section_count"])
        for p in config["policies"]:
            codes = p.get("procedure_codes") or [p["procedure_code"]]
            n_sections = sum(1 for c in chunks if c["policy_id"] == p["policy_id"])
            for code in codes:
                w.writerow([p["policy_id"], p["payer"], str(code), p.get("document_type", ""),
                            p.get("jurisdiction", "national"), bool(p.get("synthetic", False)),
                            p["file"], n_sections])
                rows += 1
    print(f"Wrote {rows} rows ({len(config['policies'])} policies) to {out}")


# -------------------------------------------------------------- check-data
PATIENTS_CSV = REPO_ROOT / "data" / "patients_sample.csv"
CLAIMS_CSV = REPO_ROOT / "data" / "claims_sample.csv"
# Fields the agent's rules read (criteria_rules.yaml). Reported if no CSV has them.
RULE_FIELDS = ["diagnosis_code", "conservative_treatment_weeks", "red_flag_present", "age"]


def cmd_check_data(args):
    """Check Nancy's patient/claims CSVs against the policy library: would each
    claim find a policy? Reports unknown payers, procedure codes without a policy,
    unknown states, and Medicare patients whose region has no policy."""
    import csv
    from collections import Counter

    def read(path):
        path = Path(path)
        if not path.exists():
            sys.exit(f"ERROR: file not found: {path}")
        with open(path, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        return rows, (list(rows[0].keys()) if rows else [])

    patients, p_cols = read(args.patients)
    claims, c_cols = read(args.claims)
    payer_col = next((c for c in ("payer", "payer_name", "insurance") if c in p_cols + c_cols), None)

    config = load_config()
    policies = config["policies"]
    known_payers = {p["payer"] for p in policies}
    code_to_policies = {}
    for p in policies:
        for code in p.get("procedure_codes") or [p["procedure_code"]]:
            code_to_policies.setdefault(str(code), []).append(p)

    by_patient = {r["patient_id"]: r for r in patients}
    print(f"Patients: {len(patients)} rows  ({args.patients})")
    print(f"Claims:   {len(claims)} rows  ({args.claims})")
    print(f"Payer column used: {payer_col or 'NONE FOUND'}\n")

    # 1. Payers
    payers = Counter((by_patient.get(c["patient_id"], {}).get(payer_col) or c.get(payer_col) or "").strip()
                     for c in claims) if payer_col else Counter()
    print("1. Payers in the data (by claim):")
    for name, n in payers.most_common():
        print(f"   {'OK     ' if name in known_payers else 'UNKNOWN'}  {name or '(blank)'}: {n} claims")
    print(f"   Policy library knows: {', '.join(sorted(known_payers))}")

    # 2. Procedure codes
    codes = Counter(str(c.get("procedure_code", "")).strip() for c in claims)
    with_policy = {k: v for k, v in codes.items() if k in code_to_policies}
    print(f"\n2. Procedure codes: {len(codes)} distinct, {len(with_policy)} have a policy")
    for code, n in sorted(with_policy.items(), key=lambda x: -x[1]):
        names = ", ".join(p["policy_id"] for p in code_to_policies[code])
        print(f"   OK         {code}: {n} claims -> {names}")
    no_policy = [(k, v) for k, v in codes.most_common() if k not in code_to_policies]
    if no_policy:
        print("   NO POLICY  " + ", ".join(f"{k} ({v})" for k, v in no_policy[:15])
              + (" ..." if len(no_policy) > 15 else ""))
        print("              (fine for codes that never need prior auth, e.g. office visits)")

    # 3. States
    states = Counter((r.get("state") or "").strip().upper() for r in patients)
    unknown_states = {s: n for s, n in states.items() if jurisdiction_for_state(s) is None}
    print(f"\n3. States: {len(states)} distinct, {len(unknown_states)} not in state_jurisdiction.yaml")
    for st, n in unknown_states.items():
        print(f"   UNKNOWN  {st or '(blank)'}: {n} patients")

    # 4. Would each relevant claim find a policy?
    print("\n4. Lookup simulation (claims whose procedure has a policy):")
    outcome = Counter()
    for c in claims:
        code = str(c.get("procedure_code", "")).strip()
        if code not in code_to_policies:
            continue
        pt = by_patient.get(c["patient_id"], {})
        payer = ((pt.get(payer_col) if payer_col else "") or c.get(payer_col or "", "") or "").strip()
        juris = jurisdiction_for_state(pt.get("state", ""))
        candidates = [p for p in code_to_policies[code] if p["payer"] == payer]
        if not pt:
            outcome["patient_id not in patients file"] += 1
        elif not candidates:
            outcome[f"no policy for payer '{payer or '(blank)'}'"] += 1
        elif not any(p.get("jurisdiction", "national") in ("national", juris) for p in candidates):
            outcome[f"no {payer} policy for region {juris}"] += 1
        else:
            outcome["policy found"] += 1
    total = sum(outcome.values())
    for reason, n in outcome.most_common():
        print(f"   {'OK  ' if reason == 'policy found' else 'MISS'}  {reason}: {n}/{total}")

    # 5. Fields the agent's rules need
    cols = set(p_cols) | set(c_cols)
    missing = [f for f in RULE_FIELDS if f not in cols]
    print("\n5. Fields the agent's rules read:")
    for f in RULE_FIELDS:
        print(f"   {'OK     ' if f in cols else 'MISSING'}  {f}")
    if "diagnosis_code" in cols:
        print("   note: one diagnosis_code per claim row; the rules check a list (diagnosis_codes),"
              " so codes need to be collected per patient")

    found = outcome.get("policy found", 0)
    print(f"\nResult: {found}/{total} relevant claims would find a policy; "
          f"{len(missing)} rule field(s) missing from the data")


# ----------------------------------------------------------- not covered (abstain)
ABSTAIN_CALIBRATION_PATH = REPO_ROOT / "config" / "abstain_calibration.yaml"
ABSTAIN_CONFIG_PATH = REPO_ROOT / "config" / "abstain.yaml"


def _top_score(retriever, question, payer, code):
    hits = retriever.search(question, payer, str(code), k=1)
    return hits[0]["score"] if hits else None


def _abstain_retriever():
    r = get_retriever(quiet=True, use_rerank="auto")
    if not r.rerank:
        sys.exit("ERROR: the not-covered threshold uses reranker scores; install the requirements first.")
    return r


def cmd_calibrate_abstain(args):
    """Choose the abstain threshold on the CALIBRATION set only (never the blind set):
    the 22 built-in covered questions + config/abstain_calibration.yaml (not covered)."""
    r = _abstain_retriever()
    with open(ABSTAIN_CALIBRATION_PATH, encoding="utf-8") as f:
        uncovered_q = yaml.safe_load(f)["not_covered"]
    covered = [(q, _top_score(r, q, payer, code)) for _, q, payer, code, _ in EVAL_SET]
    uncovered = [(u["question"], _top_score(r, u["question"], u["payer"], u["procedure_code"])) for u in uncovered_q]

    scores = sorted({s for _, s in covered + uncovered if s is not None})
    candidates = [scores[0] - 1] + [(a + b) / 2 for a, b in zip(scores, scores[1:])] + [scores[-1] + 1]
    best = None
    for t in candidates:
        answered = sum(1 for _, s in covered if s is not None and s >= t)
        abstained = sum(1 for _, s in uncovered if s is None or s < t)
        acc = (answered + abstained) / (len(covered) + len(uncovered))
        # prefer higher accuracy, then the LOWER threshold (answer more often when tied)
        if best is None or acc > best[1] + 1e-9:
            best = (t, acc, answered, abstained)
    t, acc, answered, abstained = best

    print("Top reranker score per question (calibration set)")
    print(f"  covered     (n={len(covered)}): min {min(s for _, s in covered):.2f}  max {max(s for _, s in covered):.2f}")
    print(f"  not covered (n={len(uncovered)}): min {min(s for _, s in uncovered):.2f}  max {max(s for _, s in uncovered):.2f}")
    print(f"\nChosen threshold: {t:.3f}")
    print(f"  covered answered:      {answered}/{len(covered)}")
    print(f"  not covered abstained: {abstained}/{len(uncovered)}")
    print(f"  calibration accuracy:  {acc:.0%}")
    with open(ABSTAIN_CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump({"threshold": round(float(t), 4), "model": RERANK_MODEL,
                        "calibrated_on": "22 built-in questions + config/abstain_calibration.yaml",
                        "note": "Below this top reranker score, the policy is treated as not answering the question."}, f)
    print(f"\nSaved to {ABSTAIN_CONFIG_PATH}")


def cmd_eval_abstain(args):
    """Evaluate the saved threshold ONCE on the blind set: 39 covered + 11 not covered."""
    if not ABSTAIN_CONFIG_PATH.exists():
        sys.exit("ERROR: run calibrate-abstain first.")
    with open(ABSTAIN_CONFIG_PATH, encoding="utf-8") as f:
        t = yaml.safe_load(f)["threshold"]
    with open(BLIND_EVAL_PATH, encoding="utf-8") as f:
        blind = yaml.safe_load(f)
    r = _abstain_retriever()

    wrong = []
    answered = 0
    for q in blind.get("questions") or []:
        s = _top_score(r, q["question"], q.get("payer"), q["procedure_code"])
        if s is not None and s >= t:
            answered += 1
        else:
            wrong.append(("should answer, abstained", q["question"], s))
    abstained = 0
    unc = [u for u in blind.get("not_covered") or [] if u.get("procedure_code")]
    for u in unc:
        s = _top_score(r, u["question"], u.get("payer"), u["procedure_code"])
        if s is None or s < t:
            abstained += 1
        else:
            wrong.append(("should abstain, answered", u["question"], s))

    n_cov = len(blind.get("questions") or [])
    print(f"Threshold: {t}  (calibrated on the calibration set, not on these questions)\n")
    print(f"Covered questions answered:        {answered}/{n_cov} ({answered / n_cov:.0%})")
    print(f"Not-covered questions abstained:   {abstained}/{len(unc)} ({abstained / max(len(unc), 1):.0%})")
    total = n_cov + len(unc)
    print(f"Overall correct answer/abstain:    {answered + abstained}/{total} ({(answered + abstained) / total:.0%})")
    if wrong:
        print("\nMistakes:")
        for kind, q, s in wrong:
            print(f"  [{kind}] score={s if s is None else round(s, 2)}  {q}")


# ----------------------------------------------------------- not covered (LLM check)
BLIND_V2_PATH = REPO_ROOT / "config" / "blind_not_covered_v2.yaml"


def llm_answerable(question, hits):
    """Ask the configured LLM whether the retrieved policy text directly answers the question.
    The prompt is deliberately generic (no topic lists), so it is not tuned to any test set."""
    from letter import _call_llm, _load_dotenv
    _load_dotenv()
    provider = os.environ.get("LLM_PROVIDER", "none").lower()
    if provider not in ("groq", "gemini", "ollama"):
        raise RuntimeError("no LLM provider configured (set LLM_PROVIDER in .env)")
    context = "\n\n".join(f"[{h.get('section', '')}] {h.get('text', '')}" for h in hits)
    prompt = ("You check whether insurance policy text answers a question. Use ONLY the policy text below. "
              "answerable is true only if the text directly states the answer to the question. "
              "If the text is related but does not state the answer, answerable is false. "
              'Return JSON: {"answerable": true or false, "reason": "one short sentence"}.\n\n'
              f"QUESTION: {question}\n\nPOLICY TEXT:\n{context}")
    _, out = _call_llm(provider, prompt)
    value = out.get("answerable")
    if isinstance(value, str):
        value = value.strip().lower() == "true"
    return bool(value), str(out.get("reason", ""))[:200]


def _llm_judge_set(retriever, items, should_answer, pause):
    """items: list of (question, payer, procedure_code). Returns (n_correct, n_judged, mistakes, errors)."""
    correct, judged, mistakes, errors = 0, 0, [], []
    for q, payer, code in items:
        hits = retriever.search(q, payer, str(code), k=3)
        try:
            ans, why = llm_answerable(q, hits)
        except Exception as e:
            errors.append((q, f"{type(e).__name__}: {str(e)[:80]}"))
            time.sleep(pause)
            continue
        judged += 1
        if ans == should_answer:
            correct += 1
        else:
            mistakes.append(("should answer, abstained" if should_answer else "should abstain, answered", q, why))
        time.sleep(pause)
    return correct, judged, mistakes, errors


def _print_llm_block(lines, title, n_correct, n_judged, mistakes, errors, verb):
    lines.append(f"{title:<46} {n_correct}/{n_judged} {verb} ({n_correct / max(n_judged, 1):.0%})"
                 + (f"   [{len(errors)} not judged: API error]" if errors else ""))
    for kind, q, why in mistakes:
        lines.append(f"    [{kind}] {q}\n        reason: {why}")
    for q, err in errors:
        lines.append(f"    [not judged] {q}\n        error: {err}")


def cmd_calibrate_abstain_llm(args):
    """Sanity-check the LLM check on the CALIBRATION set only (22 own covered + 10 own not covered)."""
    r = _abstain_retriever()
    with open(ABSTAIN_CALIBRATION_PATH, encoding="utf-8") as f:
        unc = yaml.safe_load(f)["not_covered"]
    cov_items = [(q, payer, code) for _, q, payer, code, _ in EVAL_SET]
    unc_items = [(u["question"], u["payer"], u["procedure_code"]) for u in unc]
    lines = ["LLM answerability check: CALIBRATION set (for checking the prompt works; not a test result)", ""]
    c1, j1, m1, e1 = _llm_judge_set(r, cov_items, True, args.sleep)
    _print_llm_block(lines, "Covered questions answered:", c1, j1, m1, e1, "answered")
    c2, j2, m2, e2 = _llm_judge_set(r, unc_items, False, args.sleep)
    _print_llm_block(lines, "Not-covered questions abstained:", c2, j2, m2, e2, "abstained")
    print("\n".join(lines))


def cmd_eval_abstain_llm(args):
    """Evaluate the LLM check ONCE: blind covered (39), blind not covered v1 (11, seen before), v2 (10, new)."""
    r = _abstain_retriever()
    with open(BLIND_EVAL_PATH, encoding="utf-8") as f:
        blind = yaml.safe_load(f)
    with open(BLIND_V2_PATH, encoding="utf-8") as f:
        v2 = yaml.safe_load(f)["not_covered"]
    cov = [(q["question"], q.get("payer"), q["procedure_code"]) for q in blind.get("questions") or []]
    v1 = [(u["question"], u.get("payer"), u["procedure_code"]) for u in blind.get("not_covered") or [] if u.get("procedure_code")]
    v2i = [(u["question"], u.get("payer"), u["procedure_code"]) for u in v2]

    lines = ["LLM answerability check: BLIND evaluation (prompt fixed before this run)", ""]
    c, j, m, e = _llm_judge_set(r, cov, True, args.sleep)
    _print_llm_block(lines, "Blind covered questions answered:", c, j, m, e, "answered")
    c1, j1, m1, e1 = _llm_judge_set(r, v1, False, args.sleep)
    _print_llm_block(lines, "Not covered, set 1 (seen before) abstained:", c1, j1, m1, e1, "abstained")
    c2, j2, m2, e2 = _llm_judge_set(r, v2i, False, args.sleep)
    _print_llm_block(lines, "Not covered, set 2 (new, fair test) abstained:", c2, j2, m2, e2, "abstained")
    lines += ["", "Compare: reranker threshold flagged 1/11 of set 1 (analysis/abstain_eval.txt)."]
    text = "\n".join(lines)
    print(text)
    out = REPO_ROOT / "analysis" / "abstain_llm_eval.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"\nSaved to {out}")


# -------------------------------------------------------------------- main

def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--backend", choices=["auto", "faiss", "tfidf", "hybrid"], default="auto",
                        help="faiss = embeddings, tfidf = keyword search, hybrid = both (default: auto)")
    common.add_argument("--no-section-names", action="store_true",
                        help="embed chunks without the section heading prefix")
    common.add_argument("--rerank", action=argparse.BooleanOptionalAction, default="auto",
                        help="re-score the top 10 candidates with a cross-encoder (default: on; --no-rerank to disable)")

    parser = argparse.ArgumentParser(description="PriorAuthPilot policy RAG pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("build", parents=[common], help="chunk policies, embed, and save the index")

    q = sub.add_parser("query", parents=[common], help="search the policy index")
    q.add_argument("question")
    q.add_argument("--payer", help="filter by payer, e.g. Medicare")
    q.add_argument("--procedure", help="filter by procedure code, e.g. 72148")
    q.add_argument("--jurisdiction", help="filter by jurisdiction, e.g. JK (national policies always match)")
    q.add_argument("--state", help="patient's state, e.g. MA; converted to a Medicare jurisdiction")
    q.add_argument("-k", type=int, default=3, help="number of results")

    sub.add_parser("demo", parents=[common], help="run the class demo queries")

    e = sub.add_parser("eval", parents=[common], help="measure retrieval accuracy on the test set")
    e.add_argument("-k", type=int, default=3)

    c = sub.add_parser("compare", help="compare keyword vs embeddings, with and without section names")
    c.add_argument("-k", type=int, default=3)

    v = sub.add_parser("verify-citations",
                       help="check that criteria_rules.yaml cites real chunks that support each rule")
    v.add_argument("--rules", default=str(RULES_PATH), help="path to criteria_rules.yaml")

    m = sub.add_parser("export-metadata", help="write policy metadata CSV for the POLICIES table")
    m.add_argument("--out", default=str(METADATA_FILE))

    d = sub.add_parser("check-data", help="check Nancy's patient/claims CSVs against the policy library")
    d.add_argument("--patients", default=str(PATIENTS_CSV))
    d.add_argument("--claims", default=str(CLAIMS_CSV))

    sub.add_parser("calibrate-abstain", help="choose the 'not covered by policy' threshold on the calibration set")
    sub.add_parser("eval-abstain", help="evaluate the 'not covered by policy' answer once on the blind set")
    for name, helptext in (("calibrate-abstain-llm", "sanity-check the LLM 'not covered' check on the calibration set"),
                           ("eval-abstain-llm", "evaluate the LLM 'not covered' check once on the blind sets")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--sleep", type=float, default=2.0, help="seconds between LLM calls (free-tier limits)")

    args = parser.parse_args()
    {"build": cmd_build, "query": cmd_query, "demo": cmd_demo,
     "eval": cmd_eval, "compare": cmd_compare,
     "verify-citations": cmd_verify_citations,
     "export-metadata": cmd_export_metadata,
     "check-data": cmd_check_data,
     "calibrate-abstain": cmd_calibrate_abstain,
     "eval-abstain": cmd_eval_abstain,
     "calibrate-abstain-llm": cmd_calibrate_abstain_llm,
     "eval-abstain-llm": cmd_eval_abstain_llm}[args.command](args)


if __name__ == "__main__":
    main()
