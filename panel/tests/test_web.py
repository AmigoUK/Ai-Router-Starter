import re
import unittest

from panel.config import defaults
from panel.server import Panel
from panel.tests.test_setup import Home


class Page(Home):
    def page(self, demo=False, **settings):
        return Panel(self.paths, {**defaults(self.paths), **settings}, demo=demo).page("N0NCE")

    def test_nothing_from_elsewhere(self):
        page = self.page(timezone="UTC").replace("http://www.w3.org/2000/svg", "")
        self.assertNotRegex(page, r"https?://")
        self.assertNotIn("Europe/London", page)
        self.assertNotRegex(page, r"__[A-Z]+__")

    def test_nothing_that_the_policy_would_block(self):
        page = self.page()
        self.assertNotRegex(page, r"""\son\w+=["']""")
        self.assertNotRegex(page, r"""\sstyle=["']""")
        self.assertEqual(len(re.findall(r"<(?:script|style)\b", page)), len(re.findall(r'<(?:script|style) nonce="N0NCE">', page)))

    def test_title_is_text(self):
        page = self.page(title='</title><script>"__JS__')
        self.assertEqual(page.count("<script"), 1)
        self.assertIn("&lt;/title&gt;&lt;script&gt;&quot;__JS__", page)
        self.assertEqual(page.count("'use strict'"), 1)

    def test_demo_label(self):
        self.assertIn(">Demo data<", self.page(demo=True))
        self.assertNotIn(">Demo data<", self.page())


if __name__ == "__main__":
    unittest.main()
