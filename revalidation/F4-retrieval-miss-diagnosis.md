# F4 — Retrieval misses on the CarePath benchmark: diagnosis

Source: `manage.py scorecard --json` at e16b2eb plus this branch, no model called
(`evidence/F1-scorecard-check.txt`, `evidence/F4-retrieval-misses.txt`,
`evidence/F4-term-overlap.json`). 16 questions; 6 rank outside the top three on
at least one path.

| Question (abridged) | Expected | Graph | Keyword | Passage | Diagnosis |
|---|---|---|---|---|---|
| partner download records of people who said no | KAN-4 | 3 | — | — | Vocabulary gap: the ticket says *consent*/*opt-out*, the question says "said no". Only the AI-typed graph edge reaches it. |
| why did the service fail on 14 August | incident-2026-08-14 | — | 1 | 1 | The date is in the file name and heading as `2026-08-14`; graph edges carry no date terms, passages do. Graph-path-only miss. |
| what should an auditor see reading a patient record | KAN-8 | 1 | 4 | 4 | Generic terms (see, read, record) shared by many sources; BM25 spreads them. Graph path finds it. |
| login protected against credential stuffing | KAN-9 | 4 | 3 | 3 | "stuffing" stems to `stuff`; the ticket's words are rate limit / lockout. Partial vocabulary gap. |
| how are API tokens issued and rotated | 0002-static-token | 8 | — | — | Half the terms (`api`, `issu`) are absent from the ADR, which says *static token directory*. Vocabulary gap. |
| which risks are still open | risk-register | 6 | — | — | `still`/`open` match many tickets' status lines ("Status: Open"); the register is one table among them. |

## What would fix them, and why nothing was changed here

- Four of six are vocabulary gaps (paraphrase, not shared words). The platform's
  answer to that is embeddings (`embeddings.py`), which choose starting points and
  are verified like any citation. They are **off** in this environment: there is
  no OpenAI credential and spending one requires approval (tracker F6). This is
  the first thing to measure once a key is approved: `manage.py benchmark
  --as <user>` after `manage.py embed --as <user>`, compared with this table.
- The date miss (graph path) could be fixed by indexing the record's date into
  edge text, but that changes every edge digest and every fingerprint, which
  rebuilds every graph; not justified by one question.
- The prompt requires that an improvement be accepted only if the held-out split
  does not regress. The only labelled set is these 16 questions, which the
  ranking was already tuned on (CLAUDE.md "Retrieval changes are measured");
  `revalidation/eval/carepath-seed.json` assigns 2 of them to held-out by id
  hash. Two questions cannot show a non-regression, so no ranking change was
  made. This needs the reviewed dataset of tracker F3.
