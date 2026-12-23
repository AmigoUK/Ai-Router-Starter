import unittest
from delivery import accepts
from routing import Budget, choose, rank, ORDER


class Routing(unittest.TestCase):
    def test_protect_overrides_economy(self):
        budgets = {p: Budget(v, 50) for p, v in zip(ORDER["code"], (55, 20, 70, 90))}
        ranked, scores = rank("code", budgets, economy=True)
        self.assertAlmostEqual(scores["gemini"], 83)
        self.assertAlmostEqual(scores["zai"], 41)
        self.assertEqual(ranked[0], "zai")

    def test_boundaries(self):
        self.assertEqual([Budget(x, 50).level for x in (50, 25, 24)], [0, 1, 2])
        self.assertEqual(Budget(90, 1).level, 0)
        with self.assertRaises(ValueError):
            Budget(101, 0)

    def test_author(self):
        p, log = choose("review", {}, authors={"codex"})
        self.assertEqual(log[0][2], "author")
        self.assertEqual(p, "zai")

    def test_wait(self):
        p, _ = choose("review", {"claude": Budget(19, 50)},
                      authors={"zai"}, blocked={"codex", "gemini"})
        self.assertIsNone(p)

    def test_minimum(self):
        for left, expected in [(2, "zai"), (3, "codex")]:
            p, _ = choose("review", {"codex": Budget(left, 50)}, authors=set())
            self.assertEqual(p, expected)


class Delivery(unittest.TestCase):
    original = {"A": (480, 540)}

    def test_boundary(self):
        self.assertTrue(accepts(self.original, [("A", (480, 540), 540)]))

    def test_shifted_deadline(self):
        self.assertFalse(accepts(self.original, [("A", (480, 570), 538)]))

    def test_late(self):
        self.assertFalse(accepts(self.original, [("A", (480, 540), 558)]))

    def test_missing_or_duplicate(self):
        row = ("A", (480, 540), 530)
        for rows in ([], [row, row], [("B", (480, 540), 530)]):
            self.assertFalse(accepts(self.original, rows))
