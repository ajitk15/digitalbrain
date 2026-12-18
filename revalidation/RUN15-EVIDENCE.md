# Run 15 evidence index

What [RUN15_RESULTS.md](../RUN15_RESULTS.md) rests on. Synthetic data and public demonstration documents only: no person, credential, real system or approval is named. Raw logs stay private, in an ignored folder of the machine that made them.

| File | For | What it shows | Revisions | SHA-256 (LF line ends) |
|---|---|---|---|---|
| [P1-run15-reader.txt](evidence/P1-run15-reader.txt) | P1, D12, E31 | The gate reader and both report producers before and after: the handoff's two reproducers, the failing tests, the replay, controls and altered reports | `16c80ce`, `00fe313`, `711eab0` | `fe5f4fa86db6451ec94c825fe4c8fdb9115c651f07cddfc813928b059063ac55` |
| [F17-retrieval-run15.json](evidence/F17-retrieval-run15.json) | Retrieval | Both held-out draws asked in fresh processes before and after, with hash seeds, storage orders, source digests and every rank; every rank that differs between the revisions; five storage orders through all four paths | `16c80ce`, `711eab0` | `b8b0c538da73f9ef3668c6673529ca3934e1f48b0376671ead1160f0a0c33df3` |
| [G16-run15-overview.json](evidence/G16-run15-overview.json) | Performance | Two paired comparisons with their control, the same as a server serves it, every block's figures, every sample, and where full collections come from | `2cf6c61`, `16c80ce`, `711eab0` | `9f6188e66b335f6df6574b840c971a70fb27eb687784ea025b25febb16aa09e9` |
| [W1-run15-windows-upload.txt](evidence/W1-run15-windows-upload.txt) | Windows upload and restore | The sandbox failure reproduced, its cause, and the same tests under three temporary roots | `16c80ce`, `0e8d290` | `3926303610e3def9b408513ea3e73310a2cf50f7b422c53965b52c0bce5e9e9b` |
| [Z12-final-gates.txt](evidence/Z12-final-gates.txt) | Final gates | Every local gate and all seven CI jobs, each skip named, and each failure met on the way with its cause | `711eab0` | `1de84b916c7720310cf30cbe0c8f519bf3fb2a9701d35a2630af1aa25d41125d` |

**None of these is evidence for an enterprise gate.** `gates.py revalidation/evidence` finds no artifact and no approval for any of the fourteen, and returns no-go. What each still needs is in the [action register](ACTION-REGISTER.md).

To check again: the two reproducers in the Run 15 handoff (kept out of this repository), on `711eab0`. For P1, D12 and E31 that has to be somebody other than their author.
