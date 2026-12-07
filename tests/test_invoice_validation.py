"""Invoice validation tests: no live DB connection is required."""
import unittest
from unittest.mock import patch
from database.app import database


class InvoiceValidationTests(unittest.TestCase):
    def setUp(self):
        self.lines = [dict(item_id=1, quantity='5', unit_cost='2')]

    def test_valid_invoice_identifiers_preserve_leading_zeros(self):
        for invoice in ('0000', '0001', '0123', '1234', '9999'):
            with self.subTest(invoice=invoice):
                result = database._purchase_input(1, invoice, '2026-12-02', self.lines, '')
                self.assertEqual(result[1], invoice)

    def test_invalid_purchase_invoice_rejected_before_database(self):
        invalid = ('', '1', '123', '12345', 'INV-1234', 'abcd', '12a4', '12 4',
                   ' 1234', '1234 ', '1234\n', '+123', '-123', '1.23', '1e03',
                   '１２３４', '١٢٣٤', None, 1234)
        with patch.object(database, 'get_connection') as connect:
            for invoice in invalid:
                with self.subTest(invoice=invoice), self.assertRaisesRegex(ValueError, 'exactly 4 digits'):
                    database.record_purchase(1, invoice, '2026-12-02', self.lines)
            connect.assert_not_called()
