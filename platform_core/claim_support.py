"""Whether each cited claim is supported by what it cites - by rule (tracker F5).

Citation integrity (graph_ai, tools.CitationRecorder) proves a citation is real:
the source is active, unchanged, and the quoted excerpt is in it. It does not
prove the sentence carrying the marker says what the excerpt says. This grades
that second question separately, sentence by sentence, with no model:

- ``supported``: the claim's distinctive terms (words past filler, and every
  reference such as BR-05 or a number) are in the passages it cites, at least
  ``SUPPORTED`` of them, and every number and reference it states is there;
- ``partial``: at least ``PARTIAL`` of its terms are, but not enough, or a
  number or reference it states is missing;
- ``unsupported``: less than that;
- ``uncited``: a sentence that makes a claim with no marker.

It is a lexical proxy and says so: a paraphrase can read as partial and a
negation ("is not kept") as supported. It exists so claim support is reported
as its own figure beside citation integrity rather than assumed from it, and so
a model-based or human grade (tracker F6/F3) has a baseline to be compared with.
"""

import re

from .ranking import identifiers, terms
from .templatetags.chat_text import CITATION

SUPPORTED = 0.6
PARTIAL = 0.3
#: Words that make no claim of their own.
FILLER = {
    "the", "and", "for", "are", "was", "were", "this", "that", "with", "from", "into",
    "has", "have", "had", "its", "their", "there", "which", "when", "what", "who",
    "also", "can", "may", "must", "should", "would", "will", "not", "any", "all",
    "each", "per", "than", "then", "both", "only", "such", "these", "those", "does",
    "according", "source", "sources", "says", "states", "document",
}
NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\b")
#: Numbers written as words are exact values too: "seven years" is not "six years".
NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "twenty", "thirty", "forty", "fifty", "hundred", "thousand",
    "first", "second", "third", "once", "twice", "daily", "weekly", "monthly", "yearly",
    "hourly", "nightly", "annually",
}
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[(\"'])")


def claims(text):
    """Sentences of an answer, each with the citation numbers it carries."""
    found = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", line).strip()
        if not line or line.startswith("#"):
            continue
        for sentence in SENTENCE.split(line):
            numbers = sorted({int(n) for group in CITATION.findall(sentence)
                              for n in re.findall(r"\d+", group)})
            plain = CITATION.sub("", sentence).strip()
            if len(plain.split()) >= 3:
                found.append((plain, numbers))
    return found


def distinctive(sentence):
    return {t for t in terms(sentence) if t not in FILLER}


def exact(text):
    """The values a text states that a paraphrase may not change."""
    found = set(NUMBER.findall(text)) | set(identifiers(text))
    return found | {w for w in re.findall(r"[a-z]+", text.casefold()) if w in NUMBER_WORDS}


def grade_claim(sentence, passages):
    """One sentence against the passages it cites."""
    wanted = distinctive(sentence)
    if not wanted:
        return {"grade": "supported", "share": 1.0, "missing": []}
    evidence = " ".join(passages)
    have = set(terms(evidence))
    missing = sorted(t for t in wanted if t not in have)
    share = round(1 - len(missing) / len(wanted), 3)
    exact_missing = sorted(exact(sentence) - exact(evidence))
    if share >= SUPPORTED and not exact_missing:
        grade = "supported"
    elif share >= PARTIAL:
        grade = "partial"
    else:
        grade = "unsupported"
    return {"grade": grade, "share": share, "missing": missing,
            "numbers_missing": exact_missing}


def grade(text, citations):
    """Every claim of an answer, against the excerpts of the citations its markers name.

    `citations` is the answer's list as the page numbers it (1-based, as
    `source_chips` does). A marker to a number outside the list supports nothing.
    """
    rows = []
    for sentence, numbers in claims(text):
        if not numbers:
            rows.append({"claim": sentence, "grade": "uncited", "cites": []})
            continue
        passages = [citations[n - 1].get("excerpt", "") for n in numbers
                    if 0 < n <= len(citations or [])]
        result = grade_claim(sentence, passages) if passages else {
            "grade": "unsupported", "share": 0.0, "missing": [], "numbers_missing": []}
        rows.append({"claim": sentence, "cites": numbers, **result})
    cited = [row for row in rows if row["grade"] != "uncited"]
    counts = {g: sum(1 for row in rows if row["grade"] == g)
              for g in ("supported", "partial", "unsupported", "uncited")}
    return {
        "claims": rows,
        "counts": counts,
        "cited_claims": len(cited),
        "supported_share": round(counts["supported"] / len(cited), 3) if cited else None,
    }
