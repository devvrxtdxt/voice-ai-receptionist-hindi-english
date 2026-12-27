r"""
Stage 13 lab: how good is the knowledge search? Measured, not guessed.

32 questions a caller might ask, each with the section that answers it, many worded
DIFFERENTLY from the documents ("Can I pay with Google Pay?" -> the section that says "UPI"),
plus 10 off-topic questions that must be refused ("What's the capital of France?").

It compares three ways of searching:
    keywords  BM25 only
    meaning   embeddings only
    hybrid    both, merged with Reciprocal Rank Fusion (what the bot uses)
and reports, for each:
    hit@1   the right section came first
    hit@3   the right section was in the top 3 (the bot reads the top 3)
    MRR     mean reciprocal rank: 1 if first, 1/2 if second, 1/3 if third... averaged

Then it picks the relevance gate: the lowest "best similarity" that answers the on-topic
questions and refuses the off-topic ones, and saves a report to results.md.

How to run (no database or API key needed):
    .venv\Scripts\python labs\13_knowledge\eval_retrieval.py
"""

import sys
from pathlib import Path

from clinic.knowledge import CANDIDATES, KEYWORD_WEIGHT, clinic_knowledge

RESULTS = Path(__file__).parent / "results.md"

ON_TOPIC = [  # (question, the section that answers it: "file#Section")
    ("Do I need to fast before my blood sugar test?", "tests-and-preparation#Fasting before blood tests"),
    ("Can I drink water before a cholesterol test?", "tests-and-preparation#Fasting before blood tests"),
    ("Should I take my thyroid tablet before the blood test?", "tests-and-preparation#Thyroid tests"),
    ("When will my blood results be ready?", "tests-and-preparation#Getting your results"),
    ("What time does the lab take blood samples?", "tests-and-preparation#Laboratory hours"),
    ("Can you do an X-ray at the clinic?", "tests-and-preparation#Tests done at the clinic"),
    ("How much does it cost to see the skin doctor?", "fees-and-payment#Consultation fees"),
    ("Is there a discount for senior citizens?", "fees-and-payment#Discounts"),
    ("Can I pay with Google Pay?", "fees-and-payment#How to pay"),
    ("How much is an ECG?", "fees-and-payment#Tests and procedures"),
    ("Do you take cheques?", "fees-and-payment#How to pay"),
    ("Is Suraksha insurance cashless here?", "insurance#Cashless treatment"),
    ("My insurer isn't on your list. What do I do?", "insurance#Other insurers"),
    ("Does health insurance cover a normal consultation?", "insurance#Consultations and insurance"),
    ("What should I bring for my visit to the heart specialist?", "what-to-bring#Cardiology visits"),
    ("Can I wear nail polish to the dermatologist?", "what-to-bring#Dermatology visits"),
    ("What happens if I'm twenty minutes late?", "appointments-and-cancellations#Arriving"),
    ("How late can I cancel my appointment?", "appointments-and-cancellations#Cancelling or moving an appointment"),
    ("Can I just walk in without booking?", "appointments-and-cancellations#Walk-ins"),
    ("Will you remind me about my appointment?", "appointments-and-cancellations#Reminders"),
    ("Where is the clinic?", "about-the-clinic#Address and contact"),
    ("Is there a bus that stops near the clinic?", "about-the-clinic#Getting here"),
    ("Can I get in with a wheelchair?", "about-the-clinic#Accessibility"),
    ("Are you open on Sundays?", "about-the-clinic#Opening hours"),
    ("Do you give flu shots?", "vaccinations#Vaccines we give"),
    ("Can my eight year old get vaccinated here?", "vaccinations#Children"),
    ("Which doctor is good for diabetes?", "our-doctors#Dr. Rahul Mehta, general practice"),
    ("Does Dr. Wong remove moles?", "our-doctors#Dr. Emily Wong, dermatology"),
    ("I have chest pain right now. What should I do?", "emergencies#Emergencies"),
    ("Is there a doctor available at night?", "emergencies#After hours"),
    ("Are these phone calls recorded?", "privacy-and-records#Phone call recordings"),
    ("How can I get a copy of my medical records?", "privacy-and-records#Copies of your records"),
]

# HELD OUT: written after the weights were chosen on ON_TOPIC, and never used to choose them.
# If a setting only looks good on the questions it was tuned on, it shows up here.
HELD_OUT = [
    ("Is it okay to eat breakfast before a lipid profile?", "tests-and-preparation#Fasting before blood tests"),
    ("How do you send test reports?", "tests-and-preparation#Getting your results"),
    ("Can I collect my urine sample at home?", "tests-and-preparation#Urine tests"),
    ("What's the fee for a cardiology consultation?", "fees-and-payment#Consultation fees"),
    ("Can I get a receipt for my employer?", "fees-and-payment#Receipts"),
    ("Is a follow-up visit cheaper?", "fees-and-payment#Follow-up visits"),
    ("Do you bill CareFirst directly?", "insurance#Cashless treatment"),
    ("Do I need my insurer's approval for an echocardiogram?", "insurance#Approval before procedures"),
    ("Is there a lift in the building?", "about-the-clinic#Accessibility"),
    ("Is there a chemist near the clinic?", "about-the-clinic#Pharmacy and facilities"),
    ("What languages do your staff speak?", "about-the-clinic#Languages"),
    ("How early should a new patient come in?", "appointments-and-cancellations#Arriving"),
    ("What should I bring on my first visit?", "what-to-bring#First visit"),
    ("Who can advise me on vaccines before travelling abroad?", "our-doctors#Dr. Michael Brown, general practice"),
    ("Will you tell my family about my health without asking me?", "privacy-and-records#Sharing your information"),
    ("How much is the typhoid vaccine?", "vaccinations#Prices"),
]

OFF_TOPIC = [
    "What's the capital of France?",
    "Who won the cricket match yesterday?",
    "Can you recommend a good restaurant nearby?",
    "What will the weather be like tomorrow?",
    "How do I reset my laptop password?",
    "Do you sell car insurance?",
    "Write me a poem about the sea.",
    "What's the share price of Tata Motors today?",
    "How do I cook biryani?",
    "Can you book me a train ticket to Mumbai?",
]


SETTINGS = [  # (name, search mode, keyword weight)
    ("keywords only", "keywords", 1.0),
    ("meaning only", "meaning", 1.0),
    ("hybrid, equal weights", "hybrid", 1.0),
    (f"hybrid, keywords x{KEYWORD_WEIGHT}", "hybrid", KEYWORD_WEIGHT),
]


def rank_of(kb, question: str, expected: str, mode: str, weight: float) -> int | None:
    """Where the right section came in the ranking (1 = first), or None if not in it."""
    kb_gate, kb.min_similarity = kb.min_similarity, -1.0  # measure ranking only: switch the gate off
    try:
        ranked = [p.chunk.label for p in kb.search(question, top_k=CANDIDATES * 2, mode=mode,
                                                   keyword_weight=weight).passages]
    finally:
        kb.min_similarity = kb_gate
    return ranked.index(expected) + 1 if expected in ranked else None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    kb = clinic_knowledge()
    print(f"{len(kb.chunks)} chunks; {len(ON_TOPIC)} tuning + {len(HELD_OUT)} held-out questions, "
          f"{len(OFF_TOPIC)} off-topic\n")

    lines = ["# Knowledge search: measured", "",
             f"{len(ON_TOPIC)} tuning questions and {len(HELD_OUT)} held-out questions (never used to "
             f"choose settings), many worded differently from the documents, plus {len(OFF_TOPIC)} "
             f"off-topic questions; {len(kb.chunks)} chunks.", "",
             "| Search | tuning: hit@1 | tuning: hit@3 | held-out: hit@1 | held-out: hit@3 | MRR (all) |",
             "|---|---|---|---|---|---|"]
    print(f"{'':26} {'tuning set':>17}   {'held-out set':>17}")
    misses = []
    for name, mode, weight in SETTINGS:
        row = []
        all_ranks = []
        for questions in (ON_TOPIC, HELD_OUT):
            ranks = [rank_of(kb, q, expected, mode, weight) for q, expected in questions]
            all_ranks += ranks
            row += [sum(r == 1 for r in ranks) / len(ranks), sum(r is not None and r <= 3 for r in ranks) / len(ranks)]
            if mode == "hybrid" and weight == KEYWORD_WEIGHT:
                misses += [q for (q, _), r in zip(questions, ranks) if r != 1]
        mrr = sum(1 / r for r in all_ranks if r) / len(all_ranks)
        lines.append(f"| {name} | {row[0]:.0%} | {row[1]:.0%} | {row[2]:.0%} | {row[3]:.0%} | {mrr:.2f} |")
        print(f"{name:<26} @1 {row[0]:4.0%} @3 {row[1]:4.0%}   @1 {row[2]:4.0%} @3 {row[3]:4.0%}   MRR {mrr:.2f}")

    # ---- The relevance gate ----
    on = sorted(kb.search(q).best_similarity for q, _ in ON_TOPIC + HELD_OUT)
    off = sorted(kb.search(q).best_similarity for q in OFF_TOPIC)
    best_t, best_correct = None, -1
    for t in [x / 100 for x in range(45, 81)]:
        correct = sum(s >= t for s in on) + sum(s < t for s in off)
        if correct > best_correct:
            best_t, best_correct = t, correct
    total = len(on) + len(off)
    print(f"\nBest similarity: on-topic lowest {on[0]:.2f}, off-topic highest {off[-1]:.2f}")
    print(f"Best gate: {best_t:.2f} -> {best_correct}/{total} decided right "
          f"(gate in use: {kb.min_similarity:.2f} -> "
          f"{sum(s >= kb.min_similarity for s in on) + sum(s < kb.min_similarity for s in off)}/{total})")

    lines += ["", "## The relevance gate", "",
              f"- Lowest best-similarity of an on-topic question: **{on[0]:.2f}**",
              f"- Highest best-similarity of an off-topic question: **{off[-1]:.2f}**",
              f"- Gate in use: **{kb.min_similarity:.2f}**: "
              f"{sum(s >= kb.min_similarity for s in on)}/{len(on)} on-topic answered, "
              f"{sum(s < kb.min_similarity for s in off)}/{len(off)} off-topic refused"]
    if misses:
        lines += ["", "## Not first with the setting in use", ""] + [f"- {q}" for q in misses]
        print("\nNot first with the setting in use:", *misses, sep="\n  ")
    RESULTS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nSaved {RESULTS.name}")


if __name__ == "__main__":
    main()
