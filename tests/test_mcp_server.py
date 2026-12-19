# -*- coding: utf-8 -*-
"""Tests for the MCP wrapper and the CLI value parser (no MCP transport needed)."""
import json
import sys
import unittest

from hello_pc import hands


class TestCliValue(unittest.TestCase):
    def test_bool_int_float(self):
        self.assertIs(hands._cli_value("true"), True)
        self.assertIs(hands._cli_value("false"), False)
        self.assertEqual(hands._cli_value("5"), 5)
        self.assertEqual(hands._cli_value("-3"), -3)
        self.assertEqual(hands._cli_value("3.0"), 3.0)

    def test_json_and_plain(self):
        self.assertEqual(hands._cli_value("[1,2,3]"), [1, 2, 3])
        self.assertEqual(hands._cli_value('{"action":"click"}'), {"action": "click"})
        self.assertEqual(hands._cli_value("e3"), "e3")
        self.assertEqual(hands._cli_value("已保存"), "已保存")


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestMcpTool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from hello_pc import mcp_server
        except SystemExit as e:  # mcp package missing
            raise unittest.SkipTest(str(e))
        cls.srv = mcp_server

    def test_tool_registered(self):
        names = [t.name for t in self.srv.mcp._tool_manager.list_tools()]
        self.assertIn("hello_pc", names)

    def test_cursor_roundtrip(self):
        out = json.loads(self.srv.hello_pc("cursor"))
        self.assertTrue(out.get("ok"))
        self.assertEqual(len(out.get("pos", [])), 2)

    def test_params_as_json_string(self):
        out = json.loads(self.srv.hello_pc("windows", '{"limit": 2}'))
        self.assertTrue(out.get("ok"))
        self.assertLessEqual(out.get("count", 99), 2)

    def test_bad_params_type(self):
        out = json.loads(self.srv.hello_pc("windows", [1, 2]))
        self.assertFalse(out.get("ok"))

    def test_unknown_action_from_call(self):
        # bypass the Literal annotation: the dispatcher still refuses cleanly
        out = json.loads(self.srv.hello_pc("no_such_action"))
        self.assertFalse(out.get("ok"))


if __name__ == "__main__":
    unittest.main()
