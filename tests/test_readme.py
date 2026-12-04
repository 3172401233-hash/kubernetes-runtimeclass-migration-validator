"""Guard the documented offline contract and test command."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestReadmeContract(unittest.TestCase):
    def test_readme_documents_offline_mode_and_unittest(self):
        readme_path = os.path.join(REPO_ROOT, "README.md")
        self.assertTrue(os.path.exists(readme_path))
        with open(readme_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("python -m unittest", text)
        self.assertIn("不连接 Kubernetes", text)
        for keyword in ("RuntimeClass", "节点", "卷", "回滚", "恢复顺序"):
            self.assertIn(keyword, text)


if __name__ == "__main__":
    unittest.main()
