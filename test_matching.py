import sqlite3
import unittest
from dataclasses import replace
from pathlib import Path

from matching import Intent, Quote, rank_quotes


class MatchingTests(unittest.TestCase):
    intent = Intent(1, "BUY", 1_000_000, 1003, 100, allow_partial=True)
    quote = Quote(1, 1, 1001, 400_000, 5, 80)

    def test_partial_match(self):
        result = rank_quotes(self.intent, [self.quote], 30)
        self.assertEqual(result.matches[0].recommended_quantity, 400_000)
        self.assertEqual(result.uncovered_quantity, 600_000)

    def test_price_then_time(self):
        later = replace(self.quote, id=2, price_mills=1002, quantity=600_000, submitted_ms=4)
        earlier = replace(later, id=3, submitted_ms=2)
        result = rank_quotes(self.intent, [later, earlier, self.quote], 30)
        self.assertEqual([row.quote.id for row in result.matches], [1, 3, 2])
        self.assertEqual([row.recommended_quantity for row in result.matches], [400_000, 600_000, 0])

    def test_no_quotes(self):
        result = rank_quotes(self.intent, [], 30)
        self.assertEqual(result.matches, [])
        self.assertEqual(result.uncovered_quantity, 1_000_000)

    def test_all_or_none_quote_skipped_when_only_partial_remainder_fits(self):
        full = replace(self.quote, id=2, price_mills=1002, quantity=800_000, allow_partial=False)
        flexible = replace(full, id=3, submitted_ms=6, allow_partial=True)
        result = rank_quotes(self.intent, [flexible, full, self.quote], 30)
        self.assertEqual([item.recommended_quantity for item in result.matches], [400_000, 0, 600_000])

    def test_filters_ineligible_quotes(self):
        quotes = [
            replace(self.quote, expires_ms=30),
            replace(self.quote, price_mills=1004),
            replace(self.quote, status="WITHDRAWN"),
            replace(self.quote, intent_id=2),
        ]
        self.assertEqual(rank_quotes(self.intent, quotes, 30).matches, [])
        self.assertEqual(rank_quotes(self.intent, [self.quote], 100).matches, [])

    def test_full_quantity_required(self):
        intent = replace(self.intent, allow_partial=False)
        self.assertEqual(rank_quotes(intent, [self.quote], 30).matches, [])

    def test_reserved_and_filled_reduce_availability(self):
        intent = replace(self.intent, filled_quantity=300_000, reserved_quantity=500_000)
        result = rank_quotes(intent, [self.quote], 30)
        self.assertEqual(result.matches[0].recommended_quantity, 200_000)
        self.assertEqual(result.uncovered_quantity, 0)


class SchemaTests(unittest.TestCase):
    def test_foreign_key_and_quantity_constraints(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            db.execute("INSERT INTO organizations (id, name, role) VALUES (1, 'Demo Taker', 'TAKER')")
            stmt = """INSERT INTO intents
                (taker_org_id, etf_code, side, quantity, limit_mills, created_ms, expires_ms)
                VALUES (?, '510300', 'BUY', ?, 1003, 0, 100)"""
            db.execute(stmt, (1, 100))
            for values in [(999, 100), (1, 0)]:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(stmt, values)


if __name__ == "__main__":
    unittest.main()
