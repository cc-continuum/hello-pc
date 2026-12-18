"""Unit tests for hello_pc.watch net-diff and expect / expect_gone matching."""

import unittest
from hello_pc import watch


class TestExpectHit(unittest.TestCase):
    def test_expect_appears_in_added_line(self):
        diff = [
            ("k1", "+ ButtonControl|Save Complete|BtnSave"),
            ("k2", "- TextControl|Saving...|LblStatus"),
        ]
        self.assertTrue(watch._expect_hit(diff, "Save Complete", gone=False))
        self.assertFalse(watch._expect_hit(diff, "Failed", gone=False))

    def test_expect_appears_in_changed_new_value(self):
        diff = [
            ("k1", "~ TextControl|Loading...|Status => TextControl|Ready (5 items)|Status"),
        ]
        self.assertTrue(watch._expect_hit(diff, "Ready (5 items)", gone=False))
        # Must NOT match the old value before ' => '
        self.assertFalse(watch._expect_hit(diff, "Loading...", gone=False))

    def test_expect_gone_in_removed_line(self):
        diff = [
            ("k1", "- TextControl|Submitting...|Spinner"),
            ("k2", "+ TextControl|Submitted|Banner"),
        ]
        self.assertTrue(watch._expect_hit(diff, "Submitting...", gone=True))
        self.assertFalse(watch._expect_hit(diff, "Submitted", gone=True))

    def test_expect_gone_in_changed_line(self):
        diff = [
            ("k1", "~ TextControl|Saving...|Status => TextControl|Saved|Status"),
        ]
        self.assertTrue(watch._expect_hit(diff, "Saving...", gone=True))
        # If the text still exists in new_part, it is NOT gone
        still_there = [
            ("k1", "~ TextControl|Saving 1/2|Status => TextControl|Saving 2/2|Status"),
        ]
        self.assertFalse(watch._expect_hit(still_there, "Saving", gone=True))


class TestPublicExports(unittest.TestCase):
    def test_package_exports(self):
        import hello_pc
        for name in ("call", "watch", "watch_window", "click", "find", "tree", "screenshot", "set_cancel_provider"):
            self.assertTrue(hasattr(hello_pc, name), f"Missing export: {name}")


if __name__ == "__main__":
    unittest.main()
