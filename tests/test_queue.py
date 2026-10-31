"""Queue semantics — reservation order, priority inserts, repeat re-insertion."""
import unittest

from megaoke.karaoke.queue import QueueEntry, QueueManager


class TestQueueManager(unittest.TestCase):
    def setUp(self):
        self.queue = QueueManager()

    def test_add_is_fifo(self):
        self.queue.add("100")
        self.queue.add("200")
        self.assertEqual(self.queue.codes(), ["100", "200"])
        self.assertEqual(self.queue.pop_next().code, "100")
        self.assertEqual(self.queue.codes(), ["200"])

    def test_reorder_keeps_duplicate_reservations_and_their_identity(self):
        first = self.queue.add('100')
        middle = self.queue.add('200')
        last = self.queue.add('100')
        self.assertTrue(self.queue.reorder([last.slot_id, first.slot_id, middle.slot_id]))
        self.assertEqual(self.queue.codes(), ['100', '100', '200'])
        self.assertIs(self.queue.entries()[0], last)

    def test_reorder_rejects_stale_or_incomplete_order(self):
        first = self.queue.add('100')
        second = self.queue.add('200')
        for order in ([second.slot_id], [first.slot_id, first.slot_id], [first.slot_id, 999]):
            self.assertFalse(self.queue.reorder(order))
            self.assertEqual(self.queue.codes(), ['100', '200'])

    def test_priority_goes_to_front(self):
        self.queue.add("100")
        self.queue.add("200")
        self.queue.add_priority("300")
        self.assertEqual(self.queue.codes(), ["300", "100", "200"])
        self.assertEqual(self.queue.peek_next().code, "300")

    def test_slot_ids_are_unique_and_never_reused(self):
        first = self.queue.add("100")
        second = self.queue.add("200")
        self.assertNotEqual(first.slot_id, second.slot_id)
        self.queue.remove_by_slot_id(first.slot_id)
        third = self.queue.add("300")
        self.assertNotIn(third.slot_id, (first.slot_id, second.slot_id))

    def test_remove_by_slot_id_is_a_safe_noop_when_missing(self):
        self.queue.add("100")
        self.assertIsNone(self.queue.remove_by_slot_id(9999))
        self.assertEqual(len(self.queue), 1)

    def test_remove_by_index_out_of_range(self):
        self.queue.add("100")
        self.assertIsNone(self.queue.remove_by_index(5))
        self.assertEqual(len(self.queue), 1)

    def test_reinsert_front_keeps_slot_id(self):
        entry = self.queue.add("100")
        self.queue.add("200")
        popped = self.queue.pop_next()
        self.queue.reinsert_front(popped)
        self.assertEqual(self.queue.peek_next().slot_id, entry.slot_id)
        self.assertEqual(self.queue.codes(), ["100", "200"])

    def test_reinsert_back(self):
        self.queue.add("100")
        self.queue.add("200")
        popped = self.queue.pop_next()
        self.queue.reinsert_back(popped)
        self.assertEqual(self.queue.codes(), ["200", "100"])

    def test_count_of_code_and_instance_numbers(self):
        self.queue.add("100")
        self.queue.add("100")
        self.queue.add("200")
        self.assertEqual(self.queue.count_of_code("100"), 2)
        self.assertEqual(self.queue.instance_number_of(self.queue.entries()[1].slot_id), 2)

    def test_clear_and_emptiness(self):
        self.assertTrue(self.queue.is_empty())
        self.queue.add("100")
        self.queue.clear()
        self.assertTrue(self.queue.is_empty())
        self.assertIsNone(self.queue.pop_next())

    def test_queue_entry_is_value_comparable_by_slot(self):
        self.assertEqual(QueueEntry(1, "100"), QueueEntry(1, "999"))
        self.assertNotEqual(QueueEntry(1, "100"), QueueEntry(2, "100"))


if __name__ == "__main__":
    unittest.main()
