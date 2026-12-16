import os
import shutil
import subprocess
import unittest


class MapPresenceJavaScriptTestCase(unittest.TestCase):
    def test_retry_and_heartbeat_client_logic(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required for browser presence JavaScript tests.")

        test_path = os.path.join(
            os.path.dirname(__file__),
            "js",
            "map-presence.test.mjs",
        )
        subprocess.run(
            [node, test_path],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_map_marker_delete_keyboard_and_selection_markup(self):
        template_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "project",
            "main",
            "templates",
            "map_viewer.html",
        )
        with open(template_path, "r", encoding="utf-8") as template:
            content = template.read()

        self.assertIn("e.key !== 'Delete'", content)
        self.assertIn("activeElement?.isContentEditable", content)
        self.assertIn("window.deleteSelectedMarker(locationId)", content)
        self.assertIn("selectedMarker.id == null", content)
        self.assertIn("displayUnsavedPinDetails(nextId)", content)
        self.assertIn("aria-pressed", content)
        self.assertIn("delete-unsaved-marker-btn", content)


if __name__ == "__main__":
    unittest.main()
