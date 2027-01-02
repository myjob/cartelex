"""Unit tests for the LLM benchmark's reading of the DSPy call history."""

import unittest
from types import SimpleNamespace

from dspy import lm15

from batch.Main_benchmark_llm import _call_stats


def _entry(finish_reason: str, *parts: lm15.TextPart | lm15.ThinkingPart) -> dict[str, object]:
    """One history entry with a canonical DSPy response."""
    response = lm15.Response(
        id="1", model="m", message=lm15.Message(role="assistant", parts=parts),
        finish_reason=finish_reason, usage=lm15.Usage())
    return {"messages": [{"role": "user", "content": "q"}], "response": response,
            "usage": {"prompt_tokens": 11, "completion_tokens": 7}}


class TestCallStats(unittest.TestCase):
    """Statistics of one extraction."""

    def test_truncation_and_reasoning_are_read(self) -> None:
        """A call stopped by the token cap and its reasoning text are counted."""
        lm = SimpleNamespace(history=[
            _entry("stop", lm15.TextPart("a")),
            _entry("length", lm15.ThinkingPart("because"), lm15.TextPart("b"))])
        stats = _call_stats(lm, SimpleNamespace(seconds=[1.0, 2.0]), 0)
        self.assertTrue(stats["truncated"])
        self.assertEqual(stats["reasoning_chars"], len("because"))
        self.assertEqual((stats["prompt_tokens"], stats["completion_tokens"]), (22, 14))

    def test_complete_answers_are_not_truncated(self) -> None:
        """Calls that ended by themselves are not reported as cut."""
        lm = SimpleNamespace(history=[_entry("stop", lm15.TextPart("a"))])
        self.assertFalse(_call_stats(lm, SimpleNamespace(seconds=[1.0]), 0)["truncated"])


if __name__ == "__main__":
    unittest.main()
