"""A stdlib ``unittest`` test, proving the library is not tied to pytest."""

from __future__ import annotations

import unittest

from kirasync_bot import FileChange, parse_repository
from kirasync_bot.errors import EmptyCommitError


class RepositoryParsingTests(unittest.TestCase):
    def test_splits_owner_and_name(self) -> None:
        self.assertEqual(parse_repository("kirasync2748/demo"), ("kirasync2748", "demo"))

    def test_rejects_a_missing_owner(self) -> None:
        with self.assertRaises(ValueError):
            parse_repository("demo")

    def test_rejects_a_third_path_segment(self) -> None:
        with self.assertRaises(ValueError):
            parse_repository("owner/repo/extra")


class FileChangeTests(unittest.TestCase):
    def test_write_produces_a_blob_entry(self) -> None:
        entry = FileChange.write("docs/a.md", "x").tree_entry()

        self.assertEqual(entry["type"], "blob")
        self.assertEqual(entry["mode"], "100644")
        self.assertEqual(entry["content"], "x")

    def test_delete_produces_a_null_sha_entry(self) -> None:
        entry = FileChange.delete("docs/a.md").tree_entry()

        self.assertIsNone(entry["sha"])
        self.assertNotIn("content", entry)


class ErrorTests(unittest.TestCase):
    def test_errors_are_plain_library_exceptions(self) -> None:
        error = EmptyCommitError("no changes")

        self.assertIsInstance(error, Exception)
        self.assertIn("no changes", str(error))


if __name__ == "__main__":
    unittest.main()
