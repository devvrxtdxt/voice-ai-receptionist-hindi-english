r"""
The clinic's knowledge base (Stage 13): answers from the clinic's OWN documents (RAG).

RAG = Retrieval-Augmented Generation. Before the LLM answers a question about the clinic,
we RETRIEVE the few passages of the clinic's documents that answer it, and the LLM writes
its reply from those passages only. So it can't make up a fee or a rule, and it can say
"I don't know" when the documents don't cover the question.

The steps, all in this file:
1. Chunk  - split each document (knowledge/*.md) at its "## " headings: one section per
            chunk, labelled with its document and section ("Fees and payment > Consultation fees").
2. Index  - meaning search (embeddings): "stop eating" finds the section about "fasting".
            Also built, for comparison: keyword search (BM25), and merging the two rankings
            with Reciprocal Rank Fusion ("hybrid"). See DEFAULT_MODE for what measuring showed.
3. Gate   - if even the closest chunk isn't similar enough to the question, the answer is
            "not in our documents": no answer is better than a guessed one.

Why no vector database? Ten documents make ~70 chunks, and numpy compares a question with
all of them in well under a millisecond. With thousands of documents we would store the
vectors in Postgres (pgvector), the database we already run.

What does NOT live here: doctors' days and hours, and free times. Those change, so they come
from the database through the appointment tools; the documents never repeat them.
"""

import math
import os
import re
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # harmless Windows warning (see voicebot/stt.py)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = PROJECT_ROOT / "knowledge"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"        # 66 MB, 384 numbers per text, runs on the CPU
MODEL_CACHE = Path.home() / ".cache" / "fastembed"

MAX_WORDS = 120      # a section longer than this is split at its paragraph breaks
CANDIDATES = 10      # how many of each search's best chunks go into the fusion
RRF_K = 60           # the usual RRF constant: it keeps one list's #1 from drowning out the other list
# Which search the bot uses, and why (labs/13_knowledge/eval_retrieval.py, results.md):
#                         right section first: tuning questions / held-out questions
#   keywords only (BM25)                        69% / 69%
#   meaning only                                97% / 88%   <- the best on questions it hadn't seen
#   hybrid, equal weights                       88% / 81%   keyword overlap pulled up neighbours:
#                                                           "cost to see the skin doctor" -> "which doctor to see"
#   hybrid, keywords x0.3                      100% / 81%   tuned on the first set: it didn't carry over
# On these documents the embeddings already know names like "ECG", "HPV" and "Sahyog", so the
# keywords mostly add noise. Hybrid would earn its place with codes or rare names the model
# doesn't know: re-run the evaluation when the documents change.
DEFAULT_MODE = "meaning"
KEYWORD_WEIGHT = 0.3  # used only in "hybrid" mode
MIN_SIMILARITY = 0.6  # the relevance gate; chosen by measuring (labs/13_knowledge/eval_retrieval.py)


# ---- 1. Chunks ------------------------------------------------------------------

@dataclass(frozen=True)
class Chunk:
    file: str        # "fees-and-payment"
    document: str    # "Fees and payment"
    section: str     # "Consultation fees"
    text: str

    @property
    def source(self) -> str:
        """Where it came from, in words: "Fees and payment > Consultation fees"."""
        return f"{self.document} > {self.section}"

    @property
    def label(self) -> str:
        """A short id for tests and the evaluation: "fees-and-payment#Consultation fees"."""
        return f"{self.file}#{self.section}"

    @property
    def searchable(self) -> str:
        # The document and section titles go in with the text: a section that never says
        # "fee" is still clearly about fees if it's under "Fees and payment".
        return f"{self.document}. {self.section}. {self.text}"


def load_chunks(folder: Path = KNOWLEDGE_DIR) -> list[Chunk]:
    """Read every .md file: "# Title" names the document, each "## Heading" starts a chunk."""
    chunks = []
    for path in sorted(folder.glob("*.md")):
        document, section, lines = path.stem, None, []

        def finish_section():
            if section:
                chunks.extend(_split(path.stem, document, section, "\n".join(lines).strip()))

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                document = line[2:].strip()
            elif line.startswith("## "):
                finish_section()
                section, lines = line[3:].strip(), []
            else:
                lines.append(line)
        finish_section()
    return chunks


def _split(file: str, document: str, section: str, text: str) -> list[Chunk]:
    """One chunk per section; a long section is cut at paragraph breaks into "(part 2)" etc."""
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)  # join lines within a paragraph
    if len(text.split()) <= MAX_WORDS:
        return [Chunk(file, document, section, text)]
    parts, current = [], []
    for paragraph in (p.strip() for p in text.split("\n\n") if p.strip()):
        if current and len(" ".join(current + [paragraph]).split()) > MAX_WORDS:
            parts.append(" ".join(current))
            current = []
        current.append(paragraph)
    parts.append(" ".join(current))
    return [Chunk(file, document, section if n == 1 else f"{section} (part {n})", part)
            for n, part in enumerate(parts, start=1)]


# ---- 2a. Keyword search: BM25 -----------------------------------------------------

STOPWORDS = set("""a an the and or but if of to in on at for with from by is are was were be been being
do does did i you he she it we they my your our their me us them this that these those what which who
how when where why can could will would should shall may might must have has had not no so as than then
there here about into please any some""".split())

try:
    from py_rust_stemmers import SnowballStemmer  # installed with fastembed
    _stem = SnowballStemmer("english").stem_word
except ImportError:  # pragma: no cover
    def _stem(word: str) -> str:
        return word


def words(text: str) -> list[str]:
    """ "Fasting before blood tests?" -> ["fast", "blood", "test"]: lower case, no little words,
    and each word cut to its stem, so "tests" matches "test" and "fasting" matches "fast"."""
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]


class BM25:
    """
    The classic keyword score (used by search engines for decades). A chunk scores higher when:
    - it contains the question's words, especially RARE ones (IDF: "echocardiogram" says more
      than "clinic", which is everywhere);
    - it contains them more often, with diminishing returns (k1);
    - it's shorter, since a word in a short chunk matters more than in a long one (b).
    """

    def __init__(self, documents: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.counts = [Counter(doc) for doc in documents]
        self.lengths = np.array([len(doc) for doc in documents], dtype=float)
        self.average_length = self.lengths.mean() if len(documents) else 1.0
        containing = Counter(word for doc in documents for word in set(doc))
        n = len(documents)
        self.idf = {word: math.log(1 + (n - f + 0.5) / (f + 0.5)) for word, f in containing.items()}

    def scores(self, query: list[str]) -> np.ndarray:
        result = np.zeros(len(self.counts))
        for i, counts in enumerate(self.counts):
            length_penalty = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.average_length)
            for word in query:
                tf = counts.get(word, 0)
                if tf:
                    result[i] += self.idf[word] * tf * (self.k1 + 1) / (tf + length_penalty)
        return result


# ---- 2b. Meaning search: embeddings -------------------------------------------------

class Embedder(Protocol):
    """Turns text into vectors (lists of numbers) where similar meanings point the same way."""
    def documents(self, texts: list[str]) -> np.ndarray: ...
    def query(self, text: str) -> np.ndarray: ...


def unit_length(vectors: np.ndarray) -> np.ndarray:
    """Scale vectors to length 1, so a dot product is their cosine similarity (1 = same direction)."""
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


class BgeEmbedder:
    """BAAI's bge-small-en-v1.5 through fastembed (ONNX on the CPU: no GPU, no PyTorch)."""

    def __init__(self, model: str = EMBEDDING_MODEL):
        from fastembed import TextEmbedding  # imported here: it's slow to load, and tests use a fake
        self.model = TextEmbedding(model, cache_dir=str(MODEL_CACHE))

    def documents(self, texts: list[str]) -> np.ndarray:
        return unit_length(np.array(list(self.model.embed(texts))))

    def query(self, text: str) -> np.ndarray:
        # Questions get bge's "searching for passages" instruction; passages don't.
        return unit_length(np.array(list(self.model.query_embed(text)))[0])


# ---- 3. Fusion -------------------------------------------------------------------------

def reciprocal_rank_fusion(rankings: list[list[int]], weights: list[float] | None = None,
                           k: int = RRF_K) -> dict[int, float]:
    """
    Merge rankings (chunk numbers, best first) without comparing their scores, which are on
    different scales (BM25 is unbounded, cosine is -1 to 1). A chunk gets weight / (k + rank)
    from every list it appears in, so one that's near the top of BOTH lists wins.
    """
    weights = weights or [1.0] * len(rankings)
    fused: dict[int, float] = defaultdict(float)
    for ranking, weight in zip(rankings, weights):
        for rank, chunk in enumerate(ranking, start=1):
            fused[chunk] += weight / (k + rank)
    return fused


# ---- 4. Search, with the relevance gate --------------------------------------------------

@dataclass
class Passage:
    chunk: Chunk
    similarity: float  # meaning: cosine similarity with the question
    keyword: float     # BM25 score
    fused: float       # RRF score: the final order


@dataclass
class SearchResult:
    answerable: bool          # did the gate let it through?
    passages: list[Passage]   # best first; empty when not answerable
    best_similarity: float
    seconds: float


class KnowledgeBase:
    def __init__(self, chunks: list[Chunk], embedder: Embedder, min_similarity: float = MIN_SIMILARITY):
        self.chunks, self.embedder, self.min_similarity = chunks, embedder, min_similarity
        self.vectors = embedder.documents([c.searchable for c in chunks])  # one row per chunk
        self.bm25 = BM25([words(c.searchable) for c in chunks])

    def search(self, question: str, top_k: int = 3, mode: str = DEFAULT_MODE,
               keyword_weight: float = KEYWORD_WEIGHT) -> SearchResult:
        """mode: "meaning" (the default), or "keywords" / "hybrid" (built for comparison)."""
        start = time.perf_counter()
        similarity = self.vectors @ self.embedder.query(question)  # cosine with every chunk at once
        keyword = self.bm25.scores(words(question))

        rankings, weights = [], []
        if mode in ("hybrid", "meaning"):
            rankings.append([int(i) for i in np.argsort(-similarity)[:CANDIDATES]])
            weights.append(1.0)
        if mode in ("hybrid", "keywords"):
            rankings.append([int(i) for i in np.argsort(-keyword)[:CANDIDATES] if keyword[i] > 0])
            weights.append(keyword_weight if mode == "hybrid" else 1.0)
        fused = reciprocal_rank_fusion(rankings, weights)
        order = sorted(fused, key=fused.get, reverse=True)[:top_k]

        best = float(similarity.max()) if len(similarity) else 0.0
        answerable = best >= self.min_similarity
        passages = []
        if answerable:
            passages = [Passage(self.chunks[i], float(similarity[i]), float(keyword[i]), fused[i]) for i in order]
            # Keep the best passage, plus any others that are on topic too (not padding).
            passages = passages[:1] + [p for p in passages[1:] if p.similarity >= self.min_similarity]
        return SearchResult(answerable, passages, best, time.perf_counter() - start)


_built: KnowledgeBase | None = None
_building = threading.Lock()


def clinic_knowledge() -> KnowledgeBase:
    """
    The clinic's knowledge base, built once per process (loading the model and turning
    every chunk into a vector takes a few seconds). The lock makes sure that the startup
    warm-up and an early question arriving together don't both build it.
    """
    global _built
    with _building:
        if _built is None:
            _built = KnowledgeBase(load_chunks(), BgeEmbedder())
    return _built
