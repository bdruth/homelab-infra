import json
import unittest
from unittest.mock import patch

from colibri_review import MAX_WINDOWS, classify_first_pass, plan_windows, review


def messages_for(text):
    message = {"current": text, "subject": "Synthetic notice"}
    return [{"role": "system", "content": "Triage mail."},
            {"role": "user", "content": json.dumps(message)}], message


def mock_count(messages):
    return len(json.loads(messages[1]["content"])["current"]) + 100


def completion(category, evidence):
    return {"status": 200, "body": {"choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps({"category": category, "evidence": evidence})}}]}}


class WindowTests(unittest.TestCase):
    def test_citation_retry_requires_exact_evidence_for_the_same_category(self):
        text = "Your payment was returned for insufficient funds."
        messages, message = messages_for(text)
        initial = completion("payment_exception", "Your payment was declined for insufficient funds.")
        for candidate, outcome in [
            (completion("payment_exception", text), "recovered"),
            (completion("payment_exception", "That quote is still made up."), "unresolved"),
            (completion("personal_reply", text), "unresolved"),
            (completion("routine", None), "unresolved"),
            ({"status": 503}, "unresolved"),
        ]:
            with self.subTest(outcome=outcome, candidate=candidate):
                calls = []
                def classify(prompt, *_):
                    calls.append(prompt)
                    return initial if len(calls) == 1 else candidate
                result = review(messages, message, mock_count, 4096, 160, "Bearer synthetic", classify)
                self.assertEqual(result["citation_retry"], outcome)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][1], calls[1][1])
                self.assertIn("copy one contiguous quote", calls[1][0]["content"])
                self.assertTrue(result["complete"])
                self.assertEqual(result["windows"][0]["body"],
                                 (candidate if outcome == "recovered" else initial)["body"])

    def test_retry_leaves_routine_and_context_saturated_reviews_alone(self):
        messages, message = messages_for("Under the allowed context limit.")
        for original, context in [(completion("routine", None), 4096),
                                  (completion("deadline", "too few"), 500)]:
            with self.subTest(original=original):
                calls = []
                def classify(prompt, *_):
                    calls.append(prompt)
                    return original
                def count(prompt):
                    return 400 if "copy one contiguous quote" in prompt[0]["content"] else 200
                result = review(messages, message, count, context, 160, "Bearer synthetic", classify)
                self.assertEqual(len(calls), 1)
                self.assertNotIn("citation_retry", result)

    def test_a_segmented_message_finishes_coverage_before_the_single_retry(self):
        messages, message = messages_for("Your payment was returned.\n" * 180)
        windows, covered = plan_windows(messages, message, mock_count, 4096, 160)
        self.assertTrue(covered)
        self.assertGreater(len(windows), 1)
        calls = []
        def classify(prompt, *_):
            calls.append(prompt)
            return completion("payment_exception", "Quote that is not present.")
        result = review(messages, message, mock_count, 4096, 160, "Bearer synthetic", classify)
        self.assertEqual(len(calls), len(windows) + 1)
        self.assertEqual([prompt for _, _, prompt in windows], calls[:-1])
        self.assertEqual(calls[0][1], calls[-1][1])
        self.assertTrue(result["complete"])
        self.assertEqual(result["citation_retry"], "unresolved")

    def test_full_message_preserves_the_prompt_and_answer_reserve(self):
        messages, message = messages_for("x" * 1889)
        windows, complete = plan_windows(messages, message, mock_count, 2048, 160)
        self.assertTrue(complete)
        self.assertGreater(len(windows), 1)
        self.assertEqual(plan_windows(messages, message, mock_count, 4096, 160),
                         ([(0, 1889, messages)], True))

    def test_overlapping_windows_cover_multibyte_input_in_order(self):
        text = ("A café notice 🙂 has background.\n" * 150) + "Payment was returned."
        messages, message = messages_for(text)
        windows, complete = plan_windows(messages, message, mock_count, 4096, 160)
        self.assertTrue(complete)
        self.assertGreater(len(windows), 1)
        body = text.encode()
        covered = 0
        for start, end, prompt in windows:
            if covered:
                self.assertLess(start, covered)
            else:
                self.assertEqual(start, 0)
            self.assertGreater(end, covered)
            self.assertEqual(body[start:end].decode(), json.loads(prompt[1]["content"])["current"])
            covered = end
        self.assertEqual(covered, len(body))

    def test_window_limit_and_transient_failure_leave_incomplete_coverage(self):
        messages, message = messages_for("x" * 60000)
        windows, complete = plan_windows(messages, message, mock_count, 4096, 160)
        self.assertEqual(len(windows), MAX_WINDOWS)
        self.assertFalse(complete)
        calls = []
        def error(prompt, reserve, authorization, timeout):
            calls.append((reserve, timeout))
            return {"status": 503}
        result = review(messages, message, mock_count, 4096, 160, "Bearer synthetic", error)
        self.assertFalse(result["complete"])
        self.assertEqual([row["status"] for row in result["windows"]], [503])
        self.assertEqual(calls, [(160, 1200)])
        short, short_message = messages_for("short")
        short_result = review(short, short_message, mock_count, 4096, 160, "Bearer synthetic", error)
        self.assertFalse(short_result["complete"])
        self.assertFalse(short_result["segmented"])

    @patch("colibri_review.urllib.request.build_opener")
    def test_first_pass_rejects_a_context_saturated_response(self, build_opener):
        messages, _ = messages_for("Synthetic routine delivery")
        response = build_opener.return_value.open.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"prompt_eval_count": 8032}).encode()
        self.assertEqual(
            classify_first_pass(messages, 160, "", 120, "http://10.89.1.1:11434", "qwen3:14b"),
            {"status": 502},
        )
        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual(json.loads(request.data)["options"], {
            "num_ctx": 8192, "num_predict": 160, "temperature": 0,
        })


if __name__ == "__main__":
    unittest.main()
