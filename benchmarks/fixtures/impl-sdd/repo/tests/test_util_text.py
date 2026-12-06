import unittest

from src.util.text import slug


class SlugTest(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(slug("Hello  Big World"), "hello-big-world")
