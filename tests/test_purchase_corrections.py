"""Offline SQL transaction tests (SQLite adapter; live MySQL testing still required)."""
import sqlite3
import unittest
from decimal import Decimal
from unittest.mock import patch
from database.app import database
from test_record_corrections import Connection, Cursor


class PurchaseCursor(Cursor):
    def fetchall(self):
        return [dict(row) for row in self.cur.fetchall()]


class PurchaseConnection(Connection):
    def cursor(self, dictionary=False):
        return PurchaseCursor(self)


class PurchaseTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            PRAGMA foreign_keys=ON;
            CREATE TABLE vendors (vendor_id INTEGER PRIMARY KEY,name TEXT,active INTEGER);
            CREATE TABLE inventory_items (item_id INTEGER PRIMARY KEY,quantity_on_hand NUMERIC CHECK(quantity_on_hand>=0),active INTEGER,estimated_unit_cost NUMERIC);
            CREATE TABLE purchases (purchase_id INTEGER PRIMARY KEY,vendor_id INTEGER REFERENCES vendors(vendor_id),invoice_number TEXT,purchase_date TEXT,total_amount NUMERIC,notes TEXT,UNIQUE(vendor_id,invoice_number));
            CREATE TABLE purchase_items (purchase_item_id INTEGER PRIMARY KEY,purchase_id INTEGER REFERENCES purchases(purchase_id),item_id INTEGER REFERENCES inventory_items(item_id),quantity NUMERIC,unit_cost NUMERIC,line_total NUMERIC,UNIQUE(purchase_id,item_id));
            CREATE TABLE expenses (expense_id INTEGER PRIMARY KEY,purchase_id INTEGER UNIQUE REFERENCES purchases(purchase_id),expense_date TEXT,amount NUMERIC,description TEXT);
            CREATE TABLE inventory_transactions (item_id INTEGER REFERENCES inventory_items(item_id),purchase_id INTEGER REFERENCES purchases(purchase_id),movement_type TEXT,quantity_change NUMERIC,reason TEXT,source_key TEXT UNIQUE);
            INSERT INTO vendors VALUES (1,'Supplier',1),(2,'Other',1);
            INSERT INTO inventory_items VALUES (1,13,1,5),(2,8,1,3),(3,7,0,4);
            INSERT INTO purchases VALUES (1,1,'1001','2026-12-01',50,'Delivery'),(2,1,'1002','2026-12-01',6,'Later');
            INSERT INTO purchase_items VALUES (1,1,1,10,5,50),(2,2,2,2,3,6);
            INSERT INTO expenses VALUES (1,1,'2026-12-01',50,'Vendor purchase 1001'),(2,2,'2026-12-01',6,'Vendor purchase 1002');
            INSERT INTO inventory_transactions VALUES (1,1,'PURCHASE',10,'Received','PURCHASE_ITEM:1'),(1,NULL,'ADJUSTMENT',-2,'Used','USAGE:1'),(2,2,'PURCHASE',2,'Received','PURCHASE_ITEM:2');
        ''')
        self.connection = PurchaseConnection(self.db)
        self.patch = patch.object(database,'get_connection',return_value=self.connection)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.db.close)

    def scalar(self,sql):
        return self.db.execute(sql).fetchone()[0]

    def token(self,purchase_id=1):
        return database.purchase_details(purchase_id)['token']

    def replacement(self,quantity='4',cost='2',invoice='1001',lines=None):
        return dict(vendor_id=1,invoice_number=invoice,purchase_date='2026-12-02',notes='Corrected',lines=lines if lines is not None else [dict(item_id=1,quantity=quantity,unit_cost=cost)])

    def test_edit_quantity_and_price(self):
        database.correct_purchase(1,self.token(),replacement=self.replacement())
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),7)
        self.assertEqual(self.scalar('SELECT total_amount FROM purchases WHERE purchase_id=1'),8)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),8)
        self.assertEqual(self.scalar('SELECT expense_date FROM expenses WHERE purchase_id=1'),'2026-12-02')
        self.assertEqual(self.scalar('SELECT SUM(quantity_change) FROM inventory_transactions WHERE purchase_id=1'),4)
        self.assertEqual(self.scalar('SELECT quantity_change FROM inventory_transactions WHERE source_key="USAGE:1"'),-2)
        self.assertEqual(self.scalar('SELECT estimated_unit_cost FROM inventory_items WHERE item_id=1'),2)

    def test_price_only(self):
        database.correct_purchase(1,self.token(),replacement=self.replacement('10','8'))
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),13)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),80)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory_transactions'),3)

    def test_change_items(self):
        database.correct_purchase(1,self.token(),replacement=self.replacement(lines=[dict(item_id=2,quantity='5',unit_cost='4')]))
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),3)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=2'),13)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),20)
        self.assertEqual(self.scalar('SELECT estimated_unit_cost FROM inventory_items WHERE item_id=2'),3)

    def test_delete_after_edit_preserves_movements(self):
        database.correct_purchase(1,self.token(),replacement=self.replacement())
        database.correct_purchase(1,self.token())
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),3)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM purchases'),1)
        self.assertEqual(self.scalar('SELECT SUM(amount) FROM expenses'),6)
        self.assertEqual(self.scalar('SELECT SUM(quantity_change) FROM inventory_transactions WHERE item_id=1'),-2)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory_transactions WHERE purchase_id=1'),0)

    def test_insufficient_stock_blocks_delete_and_edit(self):
        self.db.execute('UPDATE inventory_items SET quantity_on_hand=2 WHERE item_id=1'); self.db.commit()
        for replacement in [None,self.replacement()]:
            with self.assertRaises(ValueError): database.correct_purchase(1,self.token(),replacement=replacement)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),50)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),2)

    def test_stale_purchase_token(self):
        token=self.token()
        database.correct_purchase(1,token,replacement=self.replacement())
        with self.assertRaises(ValueError): database.correct_purchase(1,token)
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),8)

    def test_duplicate_invoice_rolls_back(self):
        with self.assertRaises(sqlite3.IntegrityError): database.correct_purchase(1,self.token(),replacement=self.replacement(invoice='1002'))
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),50)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),13)

    def test_movement_failure_rolls_back(self):
        self.connection.fail='INSERT INTO inventory_transactions'
        with self.assertRaises(RuntimeError): database.correct_purchase(1,self.token(),replacement=self.replacement())
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),50)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),13)
        self.assertEqual(self.scalar('SELECT quantity FROM purchase_items WHERE purchase_id=1'),10)

    def test_missing_linked_expense(self):
        self.db.execute('DELETE FROM expenses WHERE purchase_id=1'); self.db.commit()
        with self.assertRaises(ValueError): database.correct_purchase(1,self.token())
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),13)

    def test_input_validation(self):
        for qty,cost in [('0','1'),('-1','1'),('0.001','1'),('1','NaN'),('9999999999.99','2')]:
            with self.subTest(qty=qty,cost=cost),self.assertRaises(ValueError): database.correct_purchase(1,self.token(),replacement=self.replacement(qty,cost))
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'),50)

    def test_correct_stock_up_down_and_stale(self):
        database.correct_stock(1,'15','13','Count correction')
        with self.assertRaises(ValueError): database.correct_stock(1,'7','13','Stale count')
        database.correct_stock(1,'0','15','Count correction')
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),0)
        self.assertEqual(self.scalar('SELECT SUM(amount) FROM expenses'),56)
        self.assertEqual(self.scalar('SELECT SUM(quantity_change) FROM inventory_transactions WHERE source_key LIKE "STOCK:%"'),-13)

    def test_stock_invalid_and_failure(self):
        for value in ['-1','0.001','NaN']:
            with self.assertRaises(ValueError): database.correct_stock(1,value,'13','Count')
        self.connection.fail='INSERT INTO inventory_transactions'
        with self.assertRaises(RuntimeError): database.correct_stock(1,'3','13','Count')
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'),13)

    def test_invalid_invoice_edit_does_not_write(self):
        for invoice in ('', '123', '12345', 'INV-1234', '12ab', ' 1234', '1234 ', '１２３４', '12.3'):
            with self.subTest(invoice=invoice), self.assertRaisesRegex(ValueError, 'exactly 4 digits'):
                database.correct_purchase(1, self.token(), replacement=self.replacement(invoice=invoice))
        self.assertEqual(self.scalar('SELECT invoice_number FROM purchases WHERE purchase_id=1'), '1001')
        self.assertEqual(self.scalar('SELECT amount FROM expenses WHERE purchase_id=1'), 50)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'), 13)

    def test_legacy_invoice_can_be_corrected(self):
        self.db.execute("UPDATE purchases SET invoice_number='INV-1234' WHERE purchase_id=1")
        self.db.commit()
        database.correct_purchase(1, self.token(), replacement=self.replacement(invoice='0123'))
        self.assertEqual(self.scalar('SELECT invoice_number FROM purchases WHERE purchase_id=1'), '0123')
        self.assertEqual(self.scalar('SELECT description FROM expenses WHERE purchase_id=1'), 'Vendor purchase 0123')

    def test_legacy_invoice_can_be_deleted(self):
        self.db.execute("UPDATE purchases SET invoice_number='INV-1234' WHERE purchase_id=1")
        self.db.commit()
        database.correct_purchase(1, self.token())
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM purchases WHERE purchase_id=1'), 0)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory_items WHERE item_id=1'), 3)
