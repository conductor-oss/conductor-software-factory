import tempfile
import time
import unittest
from pathlib import Path

from factory_auth import Store


class KeyLifecycle(unittest.TestCase):
    def test_rotation_preserves_only_the_new_scoped_credential(self):
        with tempfile.TemporaryDirectory() as folder:
            filename = Path(folder) / "auth.db"
            store = Store(filename)
            future = int(time.time()) + 3600
            old = store.issue("inventory", "notes:read", future)
            (saved,) = store.keys("inventory")
            new = store.issue("inventory", "notes:read", future)
            reopened = Store(filename)
            self.assertFalse(reopened.revoke("other", saved[0]))
            self.assertEqual(reopened.authenticate(old, "notes:read"), "inventory")
            self.assertIsNone(reopened.authenticate(old, "notes:write"))
            self.assertTrue(reopened.revoke("inventory", saved[0]))
            self.assertIsNone(reopened.authenticate(old, "notes:read"))
            self.assertEqual(reopened.authenticate(new, "notes:read"), "inventory")
            self.assertNotIn(new.encode(), filename.read_bytes())
