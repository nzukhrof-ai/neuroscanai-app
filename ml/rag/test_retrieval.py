"""
test_retrieval.py  -  measure how well retrieval finds the right kind of passage.

    python test_retrieval.py

Reads questions.csv (question, expected_topic). For each question it retrieves the top 4 chunks.
  HIT (topic)  = at least one of the 4 chunks comes from the expected topic.
Then YOU judge relevance: results are saved to retrieval_results.csv with an empty column
`relevant_in_top4` (0-4). Open it in Excel, read each question's chunks and type how many of
the 4 really answer the question. Average that number / 4 = your precision, and the share of
questions with at least 1 relevant chunk = your real hit rate. Record both in the thesis.
"""
import csv
from retrieve import retrieve

rows, hits_ok = [], 0
with open("questions.csv", encoding="utf-8") as f:
    questions = list(csv.DictReader(f))

for q in questions:
    hits = retrieve(q["question"], k=4)
    ok = any(h["topic"] == q["expected_topic"] for h in hits)
    hits_ok += ok
    print(("HIT  " if ok else "MISS ") + q["question"])
    for h in hits:
        print(f"       [{h['topic']}] {h['title'][:80]} ({h['id']})")
    rows.append({
        "question": q["question"],
        "expected_topic": q["expected_topic"],
        "topic_hit": int(ok),
        "top4_ids": " ".join(h["id"] for h in hits),
        "top4_topics": " | ".join(h["topic"] for h in hits),
        "top4_titles": " | ".join(h["title"][:60] for h in hits),
        "relevant_in_top4": "",
    })

n = len(questions)
print(f"\nTopic hit rate: {hits_ok}/{n} = {hits_ok / n:.0%}")
with open("retrieval_results.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
print("Saved retrieval_results.csv - fill the last column by hand.")
