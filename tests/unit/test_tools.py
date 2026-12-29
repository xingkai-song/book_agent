import unittest

from backend.engine.tools import (
    DEFAULT_RECENT_CHARS,
    DEFAULT_TOP_K,
    InvalidToolArguments,
    keywords_arg,
    optional_keywords_arg,
    query_arg,
    recent_chars_arg,
    top_k_arg,
)


class ToolArgumentValidationTest(unittest.TestCase):
    def test_argument_validators(self) -> None:
        self.assertEqual(query_arg({"query": " 灯塔 "}), "灯塔")
        with self.assertRaises(InvalidToolArguments):
            query_arg({"query": "   "})
        with self.assertRaises(InvalidToolArguments):
            query_arg({"query": 123})

        self.assertEqual(keywords_arg({"keywords": [" 灯塔 ", "北渡口"]}), ["灯塔", "北渡口"])
        self.assertIsNone(optional_keywords_arg({}))
        self.assertIsNone(optional_keywords_arg({"keywords": None}))
        self.assertEqual(optional_keywords_arg({"keywords": ["灯塔"]}), ["灯塔"])
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": []})
        with self.assertRaises(InvalidToolArguments):
            optional_keywords_arg({"keywords": []})
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": ["  "]})
        with self.assertRaises(InvalidToolArguments):
            keywords_arg({"keywords": [f"k{i}" for i in range(13)]})

        self.assertEqual(recent_chars_arg({}), DEFAULT_RECENT_CHARS)
        self.assertEqual(recent_chars_arg({"max_chars": 1500}), 1500)
        for bad_chars in (True, 199, 8001, "1000"):
            with self.assertRaises(InvalidToolArguments):
                recent_chars_arg({"max_chars": bad_chars})

        self.assertEqual(top_k_arg({}), DEFAULT_TOP_K)
        self.assertEqual(top_k_arg({"top_k": 3}), 3)
        for bad_k in (True, 0, 13, "3"):
            with self.assertRaises(InvalidToolArguments):
                top_k_arg({"top_k": bad_k})
