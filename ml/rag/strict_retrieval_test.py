"""
strict_retrieval_test.py  -  the strict retrieval test: are the 4 passages really useful?

Step 1 (needs Ollama + the built index, like generate_report.py):
    python strict_retrieval_test.py run
  Runs (a) the 28 questions in questions.csv and (b) the report search for the 38 test cards in cards.json,
  with the current search (v1) and the proposed search (v2). Writes retrieval_for_rating.csv: one row per
  (search, passage) with the passage text and an empty "rating" column. Identical searches are run once.

Step 2: a rater fills "rating" for every row, WITHOUT looking at which search (v1/v2) produced it:
    2 = useful: general knowledge that answers the question / that a report about this tumor type could cite
    1 = partly: right tumor type or topic, but off the point (treatment, genetics, a single case, a table)
    0 = not useful: other topic, references, noise
  Save it as retrieval_rated.csv.

Step 3:
    python strict_retrieval_test.py score retrieval_rated.csv
  Prints precision@4 (share of passages rated 2), hit@4 (share of searches with at least one 2) and the mean
  rating, for questions and for cards, v1 versus v2, for all 38 cards and for the 33 tumor cards only (no-tumor
  reports get no background, so they do not decide the search). Writes strict_retrieval_results.json.
  The rated file may be comma- or tab-separated.
"""
import csv, json, sys, hashlib
from pathlib import Path

K = 4
TOPIC_FOR_LABEL = {"glioma": "glioma", "meningioma": "meningioma", "pituitary": "pituitary"}

# v2: a richer query per tumor type; no anatomy topic (lobe passages invite location words in the background,
# which must never name a region); for an uncertain result, one slot goes to look-alikes (differential).
TYPE_QUERY = {
    "glioma": "glioma typical MRI appearance enhancement necrosis edema infiltrative white matter",
    "meningioma": "meningioma typical MRI appearance extra-axial dural-based homogeneous enhancement dural tail",
    "pituitary": "pituitary adenoma typical MRI appearance sellar mass suprasellar extension enhancement",
}


def search_v1(card, k=K):
    from generate_report import search_for_card
    return search_for_card(card, k=k)


def search_v2(card, k=K):
    from retrieve import retrieve
    label = card["tumor_type"]["label"]
    if not card["tumor_present"] or label == "no_tumor":
        return retrieve("normal brain MRI no mass no abnormal enhancement report findings impression", k=k,
                        topics=["normal", "reporting", "general"])
    topics = [TOPIC_FOR_LABEL[label], "who2021", "reporting", "general"]
    if not card["tumor_type"]["uncertain"]:
        return retrieve(TYPE_QUERY[label], k=k, topics=topics)
    hits = retrieve(TYPE_QUERY[label], k=k - 1, topics=topics)
    seen = {h["id"] for h in hits}
    extra = [h for h in retrieve(f"{label} differential diagnosis mimics MRI", k=k, topics=["lookalike"]) if h["id"] not in seen]
    return hits + extra[:1]


def key_of(search, card):
    """Searches that depend on the same card fields give the same passages: run and rate them once."""
    label = card["tumor_type"]["label"] if card["tumor_present"] else "no_tumor"
    if search == "v1":
        return f"v1|{label}"
    return f"v2|{label}|uncertain={bool(card['tumor_type']['uncertain']) and card['tumor_present']}"


def run():
    from retrieve import retrieve
    rows = []
    questions = list(csv.DictReader(open("questions.csv", encoding="utf-8-sig")))
    for i, q in enumerate(questions, 1):
        for rank, h in enumerate(retrieve(q["question"], k=K), 1):
            rows.append(dict(kind="question", search="v1", item=f"q{i:02d}", query=q["question"], rank=rank, id=h["id"],
                             topic=h["topic"], title=h["title"][:80], text=" ".join(h["text"].split())[:900], rating=""))
    cards = json.load(open("cards.json", encoding="utf-8"))
    done, card_map = set(), []
    for c in cards:
        for name, fn in [("v1", search_v1), ("v2", search_v2)]:
            key = key_of(name, c["card"]); card_map.append(dict(card=c["id"], search=name, item=key))
            if key in done:
                continue
            done.add(key)
            for rank, h in enumerate(fn(c["card"]), 1):
                rows.append(dict(kind="card", search=name, item=key, query=key, rank=rank, id=h["id"], topic=h["topic"],
                                 title=h["title"][:80], text=" ".join(h["text"].split())[:900], rating=""))
    with open("retrieval_for_rating.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    json.dump(card_map, open("retrieval_card_map.json", "w"), indent=1)
    print(f"{len(rows)} passages to rate: retrieval_for_rating.csv (card searches map: retrieval_card_map.json)")
    print("fingerprint:", hashlib.sha256(open("retrieval_for_rating.csv", "rb").read()).hexdigest()[:12])


def read_rated(path):
    """Comma- or tab-separated, decided by the header line."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        header = f.readline()
        f.seek(0)
        return list(csv.DictReader(f, delimiter="\t" if "\t" in header else ","))


def score(path):
    rows = read_rated(path)
    bad = [r for r in rows if r["rating"].strip() not in ("0", "1", "2")]
    if bad:
        sys.exit(f"{len(bad)} rows have no rating 0/1/2, e.g. {bad[0]['item']} rank {bad[0]['rank']}")
    card_map = json.load(open("retrieval_card_map.json"))
    out = {}
    for kind, search, tumor_only in [("question", "v1", False), ("card", "v1", False), ("card", "v2", False),
                                     ("card", "v1", True), ("card", "v2", True)]:
        sel = [r for r in rows if r["kind"] == kind and r["search"] == search
               and not (tumor_only and "no_tumor" in r["item"])]
        by_item = {}
        for r in sel:
            by_item.setdefault(r["item"], []).append(int(r["rating"]))
        if kind == "card":   # weight each search by how many of the 38 cards use it
            weights = {}
            for m in card_map:
                if m["search"] == search and not (tumor_only and "no_tumor" in m["item"]):
                    weights[m["item"]] = weights.get(m["item"], 0) + 1
        else:
            weights = {k: 1 for k in by_item}
        n = sum(weights[k] for k in by_item)
        prec = sum(weights[k] * sum(v == 2 for v in r) / len(r) for k, r in by_item.items()) / n
        hit = sum(weights[k] * any(v == 2 for v in r) for k, r in by_item.items()) / n
        mean = sum(weights[k] * sum(r) / len(r) for k, r in by_item.items()) / n
        out[f"{kind}_{search}" + ("_tumor_only" if tumor_only else "")] = dict(searches=len(by_item), weighted_n=n, precision_at_4=round(prec, 3),
                                       hit_at_4=round(hit, 3), mean_rating=round(mean, 3))
    json.dump(out, open("strict_retrieval_results.json", "w"), indent=2)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "run":
        run()
    elif len(sys.argv) >= 3 and sys.argv[1] == "score":
        score(sys.argv[2])
    else:
        print(__doc__)
