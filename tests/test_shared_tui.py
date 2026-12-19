"""Unit tests for the interactive `/shared` TUI state controller."""

import unittest

import shared_storage as ss
from shared_tui import SharedBrowserState


def _sample_entries():
    return [
        ss.Entry("helpwo-workspaces/bot-1/.backup/manifest.json", "manifest.json", "file", 100, "2026-11-28T01:00:00Z"),
        ss.Entry("helpwo-workspaces/bot-1/app.py", "app.py", "file", 400, "2026-11-28T01:30:00Z"),
        ss.Entry("helpwo-workspaces/cloud/notes.md", "notes.md", "file", 200, "2026-11-28T02:00:00Z"),
        ss.Entry("reports/2026/q4.md", "q4.md", "file", 50, "2026-11-28T03:00:00Z"),
        ss.Entry("readme.txt", "readme.txt", "file", 12, "2026-11-28T00:00:00Z"),
    ]


class SharedTuiStateTests(unittest.TestCase):
    def test_root_collapses_workspaces_and_drills_down(self):
        state = SharedBrowserState(_sample_entries())
        self.assertEqual(state.breadcrumb(), "/")
        self.assertEqual([r.label for r in state.rows()], ["helpwo-workspaces/", "reports/", "readme.txt"])

        # Enter helpwo-workspaces/ -> shows .. + bot-1/ + cloud/
        self.assertIsNone(state.enter_selected())
        self.assertEqual(state.breadcrumb(), "/helpwo-workspaces")
        self.assertEqual([r.label for r in state.rows()], ["..", "bot-1/", "cloud/"])

        # Move to cloud/ and enter -> shows .. + notes.md
        state.move(2)
        self.assertIsNone(state.enter_selected())
        self.assertEqual(state.breadcrumb(), "/helpwo-workspaces/cloud")
        self.assertEqual([r.label for r in state.rows()], ["..", "notes.md"])

        # Pressing Enter on notes.md returns the file Entry for pulling
        state.move(1)
        picked = state.enter_selected()
        self.assertIsNotNone(picked)
        self.assertEqual(picked.path, "helpwo-workspaces/cloud/notes.md")

        # Go up restores cursor on cloud/
        self.assertTrue(state.go_up())
        self.assertEqual(state.breadcrumb(), "/helpwo-workspaces")
        self.assertEqual(state.selected_row().label, "cloud/")

        # Go up again restores cursor on helpwo-workspaces/
        self.assertTrue(state.go_up())
        self.assertEqual(state.breadcrumb(), "/")
        self.assertEqual(state.selected_row().label, "helpwo-workspaces/")

    def test_filter_and_delete_confirmation(self):
        state = SharedBrowserState(_sample_entries())
        state.filter_text = "rep"
        self.assertEqual([r.label for r in state.rows()], ["reports/"])

        pending = state.request_delete()
        self.assertIsNotNone(pending)
        self.assertEqual(pending.path, "reports")
        self.assertIn("1 files", state.status_message)

        # Removing subtree updates visible entries immediately
        state.remove_local_subtree("reports")
        state.filter_text = ""
        self.assertEqual([r.label for r in state.rows()], ["helpwo-workspaces/", "readme.txt"])

    def test_queued_delete_keeps_rows_until_refresh(self):
        state = SharedBrowserState(_sample_entries())
        entry = state.request_delete()
        state.deletion_result(entry.path, None)
        self.assertIsNone(state.pending_delete)
        self.assertIn("queued", state.status_message)
        self.assertEqual(state.selected_entry().path, entry.path)
        state.deletion_result(entry.path, 3)
        self.assertNotEqual(state.selected_entry().path, entry.path)

    def test_known_folder_descriptions(self):
        state = SharedBrowserState(_sample_entries())
        ws = state.selected_entry()
        self.assertIn("Helpwow", state.describe_entry(ws))
        state.enter_selected()
        state.move(2)  # cloud/
        self.assertIn("Cloud Workspace", state.describe_entry(state.selected_entry()))
        state.move(-1)  # bot-1/
        self.assertIn("Bot", state.describe_entry(state.selected_entry()))


if __name__ == "__main__":
    unittest.main()
