"""Guard: no production call site relies on a DSPy default that changes the prompt.

DSPy 3.5 replaced the default adapter (chat to XML) and the default reasoning
field (text to the provider's native reasoning). Either one changes every prompt
without an error, so both are named at each call site.
"""

import ast
import unittest
from collections.abc import Iterator
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2]


def _dspy_calls() -> Iterator[tuple[str, str, set[str | None]]]:
    """Yield location, function name and keywords of every ``dspy.*`` call outside tests."""
    for path in sorted(_SRC.rglob("*.py")):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "dspy":
                yield f"{path.relative_to(_SRC)}:{node.lineno}", node.func.attr, {k.arg for k in node.keywords}


class TestDspyDefaults(unittest.TestCase):
    """Call sites that set an LM or ask for reasoning."""

    def test_an_lm_is_always_set_with_its_adapter(self) -> None:
        """``configure(lm=...)`` and ``context(lm=...)`` also name the adapter."""
        bad = [where for where, name, keywords in _dspy_calls()
               if name in {"configure", "context"} and "lm" in keywords and "adapter" not in keywords]
        self.assertEqual(bad, [])

    def test_reasoning_is_requested_as_text(self) -> None:
        """Every ``ChainOfThought`` names the type of its reasoning field."""
        calls = [(where, keywords) for where, name, keywords in _dspy_calls() if name == "ChainOfThought"]
        self.assertTrue(calls)
        self.assertEqual([where for where, keywords in calls if "rationale_field_type" not in keywords], [])


if __name__ == "__main__":
    unittest.main()
