"""
The clinic's knowledge base (Stage 13, RAG): chunking, BM25, fusion, the relevance gate,
the API endpoint and the bot's tool.

Most tests use a tiny fake embedder (vectors made from the words themselves), so they're fast
and need no model download. The last test uses the real model, if it's on this computer.
"""

import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

from clinic.api import create_app
from clinic.knowledge import (BM25, MAX_WORDS, MODEL_CACHE, Chunk, KnowledgeBase, _split, load_chunks,
                              reciprocal_rank_fusion, unit_length, words)
from voicebot.tools import ClinicTools


class WordEmbedder:
    """A pretend embedding: one dimension per (hashed) word stem. Similar = shares words."""

    def _vector(self, text: str) -> np.ndarray:
        vector = np.zeros(512)
        for word in words(text):
            vector[zlib.crc32(word.encode()) % 512] += 1
        return unit_length(vector + 1e-9)

    def documents(self, texts):
        return np.array([self._vector(t) for t in texts])

    def query(self, text):
        return self._vector(text)


CHUNKS = [
    Chunk("fees", "Fees and payment", "Consultation fees", "A consultation costs 600 rupees."),
    Chunk("fees", "Fees and payment", "How to pay", "Pay by UPI, card or cash."),
    Chunk("tests", "Tests", "Fasting", "Do not eat for 10 to 12 hours before a cholesterol test."),
]


def small_knowledge(min_similarity: float = 0.3) -> KnowledgeBase:
    return KnowledgeBase(CHUNKS, WordEmbedder(), min_similarity=min_similarity)


# ---- Chunking ----

def test_the_clinic_documents_split_into_labelled_sections():
    chunks = load_chunks()
    labels = {c.label for c in chunks}
    assert "fees-and-payment#Consultation fees" in labels and "emergencies#Emergencies" in labels
    assert all(c.document and c.section and c.text for c in chunks)
    assert all(len(c.text.split()) <= MAX_WORDS for c in chunks)
    fees = next(c for c in chunks if c.label == "fees-and-payment#Consultation fees")
    assert fees.source == "Fees and payment > Consultation fees" and "600 rupees" in fees.text


def test_a_long_section_is_cut_at_paragraph_breaks():
    paragraph = " ".join(["word"] * 70)
    parts = _split("f", "Doc", "Long", f"{paragraph}\n\n{paragraph}\n\n{paragraph}")
    assert [p.section for p in parts] == ["Long", "Long (part 2)", "Long (part 3)"]


# ---- Keyword search, fusion ----

def test_words_drop_little_words_and_keep_stems():
    assert words("Do I have to fast before my blood tests?") == ["fast", "befor", "blood", "test"]


def test_bm25_prefers_rare_words():
    bm25 = BM25([["clinic", "ecg"], ["clinic", "fee"], ["clinic", "park"]])
    scores = bm25.scores(["clinic", "ecg"])
    assert scores.argmax() == 0  # "ecg" is rare, so it decides; "clinic" is everywhere and barely counts


def test_fusion_rewards_being_high_in_both_rankings():
    fused = reciprocal_rank_fusion([[1, 2, 3], [2, 3, 1]])
    assert max(fused, key=fused.get) == 2  # 2nd and 1st beats 1st and 3rd


# ---- Search and the relevance gate ----

def test_search_finds_the_section_that_answers():
    result = small_knowledge().search("How much does a consultation cost?")
    assert result.answerable and result.passages[0].chunk.section == "Consultation fees"


def test_the_gate_refuses_questions_the_documents_dont_cover():
    result = small_knowledge().search("Who won the cricket match yesterday?")
    assert not result.answerable and result.passages == []


# ---- The API endpoint and the bot's tool ----

@pytest.fixture
def client(db, test_db):
    with TestClient(create_app(test_db, knowledge=small_knowledge())) as client:
        yield client


def test_the_search_endpoint_is_public_and_names_its_sources(client):
    body = client.get("/knowledge/search", params={"q": "Can I pay by card?"}).json()
    assert body["answerable"] and body["passages"][0]["source"] == "Fees and payment > How to pay"
    assert client.get("/knowledge/search", params={"q": "x"}).status_code == 422  # too short


def test_the_tool_gives_passages_or_says_clearly_that_nothing_was_found(client):
    tools = ClinicTools(http=client)
    found = tools.run("search_clinic_info", {"question": "How long should I fast before a cholesterol test?"})
    assert found["found"] and found["passages"][0]["source"] == "Tests > Fasting"
    assert "ONLY from these passages" in found["note"]
    missing = tools.run("search_clinic_info", {"question": "Who won the cricket match yesterday?"})
    assert missing == {"found": False, "note": missing["note"]} and "general knowledge" in missing["note"]


# ---- The real model (only if it's downloaded on this computer) ----

@pytest.mark.skipif(not MODEL_CACHE.exists(), reason="the embedding model isn't downloaded here")
def test_the_real_model_finds_answers_worded_differently():
    from clinic.knowledge import clinic_knowledge
    kb = clinic_knowledge()
    fasting = kb.search("Do I have to stop eating before a cholesterol test?")
    assert fasting.passages[0].chunk.label == "tests-and-preparation#Fasting before blood tests"
    assert not kb.search("What's the capital of France?").answerable
