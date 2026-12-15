"""Claim support is graded apart from citation integrity (tracker F5)."""

from django.test import SimpleTestCase

from platform_core import claim_support

CITATIONS = [
    {"id": "a", "excerpt": "Audit events are kept for six years under BR-05 (2,192 days)."},
    {"id": "b", "excerpt": "The on-call engineer checks the nightly export run."},
]


class ClaimSupportTests(SimpleTestCase):
    def grades(self, text):
        return [row["grade"] for row in claim_support.grade(text, CITATIONS)["claims"]]

    def test_a_claim_its_excerpt_states_is_supported(self):
        self.assertEqual(self.grades("Audit events are kept for six years [1]."), ["supported"])

    def test_a_real_citation_to_the_wrong_passage_is_not_support(self):
        # Citation integrity would pass this: [2] is a real, verified citation.
        self.assertEqual(self.grades("Audit events are kept for six years [2]."), ["unsupported"])

    def test_a_number_or_reference_the_excerpt_does_not_state_is_never_supported(self):
        self.assertEqual(self.grades("Audit events are kept for seven years [1]."), ["partial"])
        self.assertEqual(
            self.grades("Audit events are kept for 2,500 days under BR-05 [1]."), ["partial"]
        )
        self.assertEqual(
            self.grades("Audit events are kept six years under BR-07 [1]."), ["partial"]
        )

    def test_several_markers_pool_their_passages_and_uncited_claims_are_counted(self):
        result = claim_support.grade(
            "Audit events are kept six years and the on-call engineer checks exports [1, 2].\n"
            "- Everything is encrypted at rest with rotating keys.\n"
            "A marker to nothing proves nothing at all [9].",
            CITATIONS,
        )
        self.assertEqual(
            [r["grade"] for r in result["claims"]], ["supported", "uncited", "unsupported"]
        )
        self.assertEqual(
            result["counts"], {"supported": 1, "partial": 0, "unsupported": 1, "uncited": 1}
        )
        self.assertEqual(result["supported_share"], 0.5)

    def test_an_answer_with_no_claims_has_no_share(self):
        self.assertIsNone(claim_support.grade("Yes.", CITATIONS)["supported_share"])
