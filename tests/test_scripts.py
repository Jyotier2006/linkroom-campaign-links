"""Checks for the helper scripts that don't need a running server."""

import argparse
import unittest

from scripts.benchmark import http_origin


class BenchmarkOptionTests(unittest.TestCase):
    def test_base_url_must_be_a_plain_http_origin(self):
        for value, origin in (
            ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
            ("http://localhost:8000/", "http://localhost:8000"),
            ("HTTP://[::1]:8000?", "http://[::1]:8000"),
        ):
            with self.subTest(value=value):
                self.assertEqual(http_origin(value), origin)
        for value in (
            "https://links.example",  # No TLS here, and a team key must not go out in clear.
            "ftp://127.0.0.1",
            "127.0.0.1:8000",
            "http://127.0.0.1:8000/app",
            "http://user:secret@127.0.0.1:8000",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:8000/#top",
        ):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                http_origin(value)
