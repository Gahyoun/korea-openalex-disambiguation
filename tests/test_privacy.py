from __future__ import annotations

import os
import unittest
from unittest import mock

from koad.adjudicators import prompt_for
from koad.model import TOKEN_KEY_ENV, anonymized_token, token_scheme


class TokenTests(unittest.TestCase):
    def test_keyed_token_is_deterministic_and_not_the_plain_hash(self):
        plain = anonymized_token("prof:physics:example001", key="")
        keyed = anonymized_token("prof:physics:example001", key="secret")
        self.assertEqual(keyed, anonymized_token("prof:physics:example001", key="secret"))
        self.assertNotEqual(keyed, plain)
        self.assertNotEqual(keyed, anonymized_token("prof:physics:example001", key="other"))
        self.assertEqual(len(keyed), 16)

    def test_environment_key_and_scheme(self):
        with mock.patch.dict(os.environ, {TOKEN_KEY_ENV: "secret"}):
            self.assertEqual(token_scheme(), "hmac-sha256")
            self.assertEqual(anonymized_token("prof:x"), anonymized_token("prof:x", key="secret"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(token_scheme(), "sha256-unkeyed")


class PromptTests(unittest.TestCase):
    def test_prompt_omits_work_id_and_token(self):
        prompt = prompt_for({
            "work_id": "W4242424242", "professor_token": "0123456789abcdef",
            "candidate": {"title": "A candidate title"},
        })
        self.assertNotIn("W4242424242", prompt)
        self.assertNotIn("0123456789abcdef", prompt)
        self.assertIn("A candidate title", prompt)


if __name__ == "__main__":
    unittest.main()
