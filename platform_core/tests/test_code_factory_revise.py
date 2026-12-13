"""Code Factory's one revise round (`code_factory_build.revise`)."""

from unittest.mock import patch

from django.core.exceptions import ValidationError

from .test_code_factory_delivery import DeliveryGateTests

FILES = [
    {"path": "src/a.py", "text": "a = 1"},
    {"path": "src/b.py", "text": "b = 1"},
]
ORDER = {"1": {"intent": "Bound a", "checks": []}, "2": {"intent": "Bound b", "checks": []}}


class ReviseTests(DeliveryGateTests):
    def test_a_rejected_file_goes_back_once_with_the_reason_then_a_final_review(self):
        from platform_core.code_factory_build import revise

        kept = [{"path": "src/a.py", "content": "a = 2", "sha": "x"}]
        rewritten = [{"path": "src/b.py", "content": "b = 2", "sha": "y"}]
        with patch(
            "platform_core.code_factory_build.run_implementation", return_value=rewritten
        ) as implement, patch(
            "platform_core.code_factory_build.run_review", side_effect=lambda run, c, o, **k: c
        ) as review:
            result = revise(self.run, "tok", FILES, ORDER, [], [], kept,
                            [("src/b.py", "never checks the bound")])
        sent, order = implement.call_args.args[2], implement.call_args.kwargs["order"]
        self.assertEqual([item["path"] for item in sent], ["src/b.py"])
        self.assertIn("never checks the bound", order["1"]["intent"])
        self.assertIn("Bound b", order["1"]["intent"])
        # The second review is final: called with no revise arguments.
        self.assertNotIn("final", review.call_args.kwargs)
        self.assertEqual([change["path"] for change in result], ["src/a.py", "src/b.py"])
        self.assertTrue(self.run.events.filter(message__startswith="Revise round").exists())

    def test_only_test_files_rejected_sends_nothing_back(self):
        from platform_core.code_factory_build import revise

        kept = [{"path": "src/a.py", "content": "a = 2", "sha": "x"}]
        with patch("platform_core.code_factory_build.run_implementation") as implement:
            result = revise(self.run, "tok", FILES, ORDER, [], [], kept,
                            [("tests/test_b.py", "tests nothing")])
        implement.assert_not_called()
        self.assertEqual(result, kept)
        with patch("platform_core.code_factory_build.run_implementation"), \
                self.assertRaises(ValidationError):
            revise(self.run, "tok", FILES, ORDER, [], [], [], [("tests/test_b.py", "no")])
