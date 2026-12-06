import unittest

from src.core import api, storage
from src.core.errors import InvalidTask, TaskNotFound


class CoreApiTest(unittest.TestCase):
    def setUp(self):
        storage.clear()

    def test_create_and_get(self):
        t = api.create_task("  write docs ", "ana")
        self.assertEqual(api.get_task(t.id).title, "write docs")

    def test_validation(self):
        with self.assertRaises(InvalidTask):
            api.create_task(" ", "ana")
        with self.assertRaises(InvalidTask):
            api.create_task("x", "ana", priority=9)

    def test_list_order_and_filter(self):
        api.create_task("b", "ana", 3)
        api.create_task("a", "bob", 1)
        self.assertEqual([t.title for t in api.list_tasks()], ["a", "b"])
        self.assertEqual([t.title for t in api.list_tasks("ana")], ["b"])

    def test_complete_and_missing(self):
        t = api.create_task("x", "ana")
        self.assertTrue(api.complete_task(t.id).done)
        with self.assertRaises(TaskNotFound):
            api.get_task(999)
