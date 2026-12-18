# Run 16 evidence index

What [RUN16_RESULTS.md](../RUN16_RESULTS.md) rests on. Synthetic data and public demonstration documents only: no person, credential, real system or approval is named. Raw logs stay private, in an ignored folder of the machine that made them.

| File | For | What it shows | Revisions | SHA-256 (LF line ends) |
|---|---|---|---|---|
| [P1-run16-reader.txt](evidence/P1-run16-reader.txt) | P1, D12, E31, F8 | The gate reader, both report producers and the question file before and after: the handoff's probe, the failing tests, boundaries, controls and guards taken out in turn | `633448d`, `0ffc626` | `5637a1519b14b97ee1799d284c998758c48d920f4dd3579e831eb97ebc9f97fd` |
| [F18-retrieval-run16.json](evidence/F18-retrieval-run16.json) | Retrieval | Both held-out draws in five fresh processes and five storage orders, against every rank and citation order of Run 15 | `0ffc626`, `711eab0` | `890bf953057fab5bc13b4abcd04aa5841137a9d3496aa9c7c8d0939525ce4939` |
| [G17-run16-overview.json](evidence/G17-run16-overview.json) | Performance | The paired comparison with its control, the same as a server serves it, twice, `bench_overview`, every block's figures and every sample | `633448d`, `71f06f0`, `0ffc626` | `5dbf05976fff33e44c801eaefd3fca9a3f00181743f6f0264bd86072c4676408` |
| [Z13-final-gates.txt](evidence/Z13-final-gates.txt) | Final gates | Every local gate and all seven CI jobs, each skip named, and each failure met on the way with what is known of its cause | `0ffc626` | `c3a2494b7243d76eedb0b77ffcf6a45d2d40d9ad1e78036f6aaf875d52968980` |

**None of these is evidence for an enterprise gate.** `gates.py revalidation/evidence` finds no artifact and no approval for any of the fourteen, and returns no-go. What each still needs is in the [action register](ACTION-REGISTER.md).

To check again: the acceptance probe in the Run 16 handoff (kept out of this repository), on `0ffc626`, and a review sheet with two `decision` columns. For P1, D12, E31 and F8 that has to be somebody other than their author.
