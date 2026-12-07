"""Offline tests for usage and financial correction SQL/transaction behavior.
Run from the project root: python -m unittest discover -s tests -v
SQLite is an in-memory test double, not a substitute for testing live MySQL.
"""
import sqlite3
import unittest
from decimal import Decimal
from unittest.mock import patch
from database.app import database


class Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.cur = conn.db.cursor()

    def execute(self, sql, args=()):
        self.conn.calls.append((sql, args))
        if self.conn.fail and self.conn.fail in sql:
            raise RuntimeError('simulated database failure')
        self.cur.execute(sql.replace(' FOR UPDATE', '').replace('%s', '?'),
                         tuple(str(v) if isinstance(v, Decimal) else v for v in args))

    def fetchone(self):
        row = self.cur.fetchone()
        if row is None:
            return None
        result = dict(row)
        if 'quantity_on_hand' in result:
            result['quantity_on_hand'] = Decimal(str(result['quantity_on_hand']))
        return result

    def close(self):
        self.cur.close()


class Connection:
    def __init__(self, db, fail=None):
        self.db = db
        self.fail = fail
        self.calls = []
        self.committed = self.rolled_back = self.closed = False

    def start_transaction(self):
        self.db.execute('BEGIN')

    def cursor(self, dictionary=False):
        return Cursor(self)

    def commit(self):
        self.db.commit()
        self.committed = True

    def rollback(self):
        self.db.rollback()
        self.rolled_back = True

    def close(self):
        self.closed = True


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE inventory_items (item_id INTEGER PRIMARY KEY, quantity_on_hand NUMERIC CHECK(quantity_on_hand >= 0), active INTEGER);
            CREATE TABLE inventory_transactions (item_id INTEGER, purchase_id INTEGER, movement_type TEXT, quantity_change NUMERIC, reason TEXT, source_key TEXT UNIQUE);
            CREATE TABLE revenue (revenue_id INTEGER PRIMARY KEY, revenue_date TEXT, source TEXT, amount NUMERIC, description TEXT, external_reference TEXT);
            CREATE TABLE expenses (expense_id INTEGER PRIMARY KEY, expense_date TEXT, expense_category_id INTEGER, amount NUMERIC, description TEXT, purchase_id INTEGER);
            CREATE TABLE expense_categories (expense_category_id INTEGER PRIMARY KEY, name TEXT);
            INSERT INTO inventory_items VALUES (1,10,1),(2,0,1),(3,8,0);
            INSERT INTO revenue VALUES (1,'2026-12-01','Restaurant sales',100,'Sales','external-1');
            INSERT INTO expenses VALUES (1,'2026-12-01',1,40,'Utilities',NULL),(2,'2026-12-01',2,25,'Purchase',7);
            INSERT INTO expense_categories VALUES (1,'Utilities'),(2,'Inventory Purchases');
        ''')
        self.connection = Connection(self.db)
        self.patch = patch.object(database, 'get_connection', return_value=self.connection)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.db.close)

    def scalar(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def test_usage_reduces_stock_and_logs_negative_movement(self):
        self.assertEqual(database.record_inventory_usage(1,'3.25','Prep'), Decimal('6.75'))
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'), 6.75)
        row = self.db.execute('SELECT * FROM inventory_transactions').fetchone()
        self.assertEqual((row['quantity_change'], row['movement_type'], row['reason'], row['purchase_id']), (-3.25,'ADJUSTMENT','Prep',None))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM expenses'), 2)
        self.assertTrue(self.connection.committed and self.connection.closed)
        self.assertIn('FOR UPDATE', self.connection.calls[0][0])

    def test_usage_exact_stock_and_repeated_usage(self):
        database.record_inventory_usage(1,'2','Prep')
        database.record_inventory_usage(1,'8','Prep')
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'), 0)
        self.assertEqual(self.scalar('SELECT COUNT(DISTINCT source_key) FROM inventory_transactions'),2)

    def test_usage_rejects_overdraw(self):
        with self.assertRaises(ValueError): database.record_inventory_usage(1,'10.01','Prep')
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),10)
        self.assertTrue(self.connection.rolled_back)

    def test_usage_invalid_quantity_and_reason(self):
        for qty in ['0','-1','NaN','Infinity','0.001','10000000000','abc','']:
            with self.subTest(qty=qty), self.assertRaises(ValueError): database.record_inventory_usage(1,qty,'Prep')
        with self.assertRaises(ValueError): database.record_inventory_usage(1,'1',' ')
        self.assertEqual(self.connection.calls, [])

    def test_usage_inactive_or_missing(self):
        for item in [3,999]:
            with self.assertRaises(ValueError): database.record_inventory_usage(item,'1','Prep')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory_transactions'),0)

    def test_usage_rolls_back_on_movement_failure(self):
        self.connection.fail = 'INSERT INTO inventory_transactions'
        with self.assertRaises(RuntimeError): database.record_inventory_usage(1,'3','Prep')
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),10)
        self.assertTrue(self.connection.rolled_back and self.connection.closed)

    def test_edit_revenue_preserves_external_reference(self):
        database.update_financial_record('revenue',1,'2026-12-02','125.50','Corrected',source='Event revenue')
        row = self.db.execute('SELECT * FROM revenue').fetchone()
        self.assertEqual(tuple(row), (1,'2026-12-02','Event revenue',125.5,'Corrected','external-1'))
        self.assertTrue(self.connection.committed)

    def test_edit_expense(self):
        database.update_financial_record('expense',1,'2026-12-03','55.50','Corrected',expense_category_id='2')
        self.assertEqual(tuple(self.db.execute('SELECT * FROM expenses WHERE expense_id=1').fetchone()), (1,'2026-12-03',2,55.5,'Corrected',None))
        self.assertEqual(self.scalar('SELECT SUM(amount) FROM expenses'),80.5)

    def test_delete_revenue_and_expense_with_overlapping_ids(self):
        database.delete_financial_record('revenue',1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM revenue'),0)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM expenses'),2)
        database.delete_financial_record('expense',1)
        self.assertEqual(self.scalar('SELECT SUM(amount) FROM expenses'),25)

    def test_purchase_linked_expense_cannot_be_edited_or_deleted(self):
        with self.assertRaises(ValueError): database.update_financial_record('expense',2,'2026-12-02','1','Wrong',expense_category_id=1)
        with self.assertRaises(ValueError): database.delete_financial_record('expense',2)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE expense_id=2'),25)
        self.assertTrue(self.connection.rolled_back)

    def test_unknown_record_and_category(self):
        with self.assertRaises(ValueError): database.delete_financial_record('revenue',999)
        with self.assertRaises(ValueError): database.delete_financial_record('unknown',1)
        with self.assertRaises(ValueError): database.update_financial_record('expense',1,'2026-12-02','1','Wrong',expense_category_id=999)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE expense_id=1'),40)

    def test_invalid_financial_inputs(self):
        for amount in ['-1','NaN','Infinity','1.005','10000000000','']:
            with self.assertRaises(ValueError): database.update_financial_record('revenue',1,'2026-12-02',amount,source='Sales')
        with self.assertRaises(ValueError): database.update_financial_record('revenue',1,'2026-02-30','1',source='Sales')
        with self.assertRaises(ValueError): database.update_financial_record('revenue',1,'2026-12-02','1',source=' ')
        with self.assertRaises(ValueError): database.update_financial_record('expense',1,'2026-12-02','1','',expense_category_id=1)
        self.assertEqual(self.connection.calls, [])

    def test_history_and_financial_totals_reflect_corrections(self):
        def fetch_all(sql, params=()):
            return [dict(row) for row in self.db.execute(sql.replace('%s', '?'), params)]
        def fetch_one(sql, params=()):
            return fetch_all(sql, params)[0]
        database.update_financial_record('revenue',1,'2026-12-02','125.50',source='Sales')
        database.delete_financial_record('expense',1)
        with patch.object(database, 'fetch_all', side_effect=fetch_all), patch.object(database, 'fetch_one', side_effect=fetch_one):
            records = database.financial_transactions('2026-12-01','2026-12-31')
            self.assertEqual([(r['transaction_type'],r['transaction_id'],r['purchase_id']) for r in records], [('Revenue',1,None),('Expense',2,7)])
            self.assertEqual(database.financial_report('2026-12-01','2026-12-31'), {'revenue_total':125.5,'expense_total':25,'net_result':100.5})
            self.assertEqual(len(database.financial_transactions('2026-12-01','2026-12-31','Sales')),1)

    def test_financial_failure_rolls_back(self):
        self.connection.fail = 'UPDATE revenue'
        with self.assertRaises(RuntimeError): database.update_financial_record('revenue',1,'2026-12-02','50',source='Sales')
        self.assertEqual(self.scalar('SELECT amount FROM revenue'),100)
        self.assertTrue(self.connection.rolled_back and self.connection.closed)


if __name__ == '__main__':
    unittest.main()
