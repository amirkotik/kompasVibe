import json
import unittest
from unittest.mock import patch

from kompas_mcp import server
from kompas_mcp.editing_tools import EDITING_TOOLS_SCHEMA


class EditingRPCTests(unittest.TestCase):
    def call(self, text):
        with patch.object(server, "dispatch_tool", return_value=json.dumps(text)):
            return server.handle_rpc_request({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "kompas_edit_extrusion", "arguments": {}}})

    def test_rejected_edit_is_a_tool_error_not_a_success_message(self):
        reply = self.call({"status": "rolled_back", "error": "wrong dimensions"})
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["id"], 7)
        self.assertEqual(json.loads(reply["result"]["content"][0]["text"])["status"], "rolled_back")

    def test_success_and_failed_rollback_are_distinguished(self):
        self.assertFalse(self.call({"status": "ok"})["result"]["isError"])
        self.assertTrue(self.call({"status": "rollback_failed"})["result"]["isError"])

    def test_unexpected_arguments_still_produce_a_valid_rpc_result(self):
        text = server._dispatch_tool_impl("kompas_inspect_model", {"unexpected": True})
        self.assertEqual(json.loads(text)["status"], "error")

    def test_shared_catalog_has_no_duplicate_tool_names(self):
        names = [tool["name"] for tool in server.TOOLS_SCHEMA]
        self.assertEqual(len(names), len(set(names)))
        for tool in EDITING_TOOLS_SCHEMA:
            self.assertIn(tool, server.TOOLS_SCHEMA)


if __name__ == "__main__":
    unittest.main()
