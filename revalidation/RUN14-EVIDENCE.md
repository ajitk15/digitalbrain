# Run 14 evidence index

What [RUN14_RESULTS.md](../RUN14_RESULTS.md) rests on. Synthetic data and public demonstration documents only: no person, credential, real system or approval is named. Raw logs stay private, in an ignored folder of the machine that made them.

| File | For | What it shows | Revisions | SHA-256 (LF line ends) |
|---|---|---|---|---|
| [P1-run14-reader.txt](evidence/P1-run14-reader.txt) | P1, D12, E31 | The gate reader and both report producers before and after: two new defects, the failing tests, the replay of section 3 | `2cf6c61`, `bddbf99`, `198578c` | `9f96a4b489662d8029cdf46d9a8e0aafb5c8a53fa5f27fc58df891964d3805a1` |
| [G15-run14-overview.json](evidence/G15-run14-overview.json) | Performance | Paired comparisons with their control, intervals and every raw sample; the throttling and collection findings; `bench_overview` and the profile on both revisions | `9a072e5`, `2cf6c61`, `bddbf99`, `11d1f19`, `4ac2fbc` | `78b9192173dab1a78b52f5eaeb21541fea9cdd3656b85eb670b6ebe251938af4` |
| [F16-retrieval-run14.json](evidence/F16-retrieval-run14.json) | Retrieval | Both held-out draws reproduced with their fingerprints; the token question traced through the answer path | `2cf6c61` | `1f7a08b291def3059daa2cfa1c6b1a51fd05a0a1bb322e0053eacc99f8299a97` |
| [Z11-final-gates.txt](evidence/Z11-final-gates.txt) | Final gates | Every local gate and all seven CI jobs, each skip named, and the two failures met on the way | `198578c` | `1a8cd39290c54e8a657941309778fcfcf5dd47ce7fc0614d5192b788bd34d7b2` |

**None of these is evidence for an enterprise gate.** `gates.py revalidation/evidence` finds no artifact and no approval for any of the fourteen, and returns no-go. What each still needs is in the [action register](ACTION-REGISTER.md).

To check again: the commands in section 6 of the Run 14 handoff (kept out of this repository), on `198578c`. For P1 and D12 that has to be somebody other than their author.
