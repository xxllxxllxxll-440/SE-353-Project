"""Database layer for the classroom prototype.

Cole's Flask/backend application will import this.
It does not implement login, authorization, or a production-ready public API.
"""
import os
import re
from contextlib import contextmanager
from uuid import uuid4
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import mysql.connector
from dotenv import load_dotenv

# Imports for Flask (g is for data storage)
from flask import current_app, g

load_dotenv(Path(__file__).parent / ".env")
CENTS = Decimal("0.01")


def money(value):
    """Convert an amount to a non-negative, two-decimal Decimal."""
    try:
        x = Decimal(str(value)).quantize(CENTS, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Amount must be a valid number") from exc
    if not x.is_finite() or x < 0:
        raise ValueError("Amount cannot be negative")
    return x


def positive_qty(value):
    """Convert a positive quantity to a two-decimal Decimal."""
    try:
        x = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Quantity must be a valid number") from exc
    if not x.is_finite() or x <= 0:
        raise ValueError("Quantity must be greater than zero")
    return x


def valid_date(value):
    """Return a date or ISO date string in canonical YYYY-MM-DD format."""
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


def get_connection():
    """Connect to the shared Aiven database with CA verification enabled."""
    expected = ["DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_SSL_CA"]
    missing = [k for k in expected if not os.getenv(k)]
    if missing:
        raise RuntimeError("Add these fields to .env: " + ", ".join(missing))
    ca = Path(os.environ["DB_SSL_CA"]).expanduser()
    if not ca.is_file():
        raise RuntimeError("DB_SSL_CA must point to your downloaded Aiven CA certificate")
    return mysql.connector.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.getenv("DB_NAME", "restaurant_project"),
        ssl_ca=str(ca),
        ssl_disabled=False,
        ssl_verify_cert=True,
        ssl_verify_identity=True,
        connection_timeout=10,
        autocommit=False,
    )

# Setup connection for Flask
# Establishes a new connection only on the first call, otherwise reuses it
def get_db():
    """Get a database connection for the current Flask application context."""
    if "db" not in g:
        g.db = get_connection()

    return g.db

# Ends connection for Flask
def close_db(e=None):
    """Close the database connection at the end of the application context."""
    db = g.pop("db", None)

    if db is not None:
        db.close()

def fetch_all(sql, params=()):
    """Execute a query and return every matching row as a dictionary."""
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute(sql, params)
            return cursor.fetchall()
        finally:
            cursor.close()
    finally:
        conn.close()


def fetch_one(sql, params=()):
    """Execute a query and return the first row, or None when no rows match."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def connection_check():
    """Report the active database and MySQL server version."""
    return fetch_one("SELECT DATABASE() AS database_name, VERSION() AS mysql_version")


def inventory():
    """Return active inventory items with category, vendor, and stock status."""
    return fetch_all("""SELECT i.item_id, i.sku, i.name, c.name AS category,
                            v.name AS preferred_vendor, i.unit, i.quantity_on_hand,
                            i.reorder_level, i.estimated_unit_cost,
                            CASE WHEN i.quantity_on_hand <= i.reorder_level
                                THEN 'LOW' ELSE 'OK' END AS stock_status
                       FROM inventory_items i
                       JOIN inventory_categories c ON c.category_id=i.category_id
                       LEFT JOIN vendors v ON v.vendor_id=i.preferred_vendor_id
                       WHERE i.active=TRUE ORDER BY i.name""")


def low_stock():
    """Return inventory items that are at or below their reorder level."""
    return fetch_all("SELECT * FROM vw_low_stock ORDER BY item_name")


def vendors():
    """Return active vendors ordered by name."""
    return fetch_all("SELECT vendor_id, name, phone, email FROM vendors WHERE active=TRUE ORDER BY name")


def financial_report(start, end):
    """Summarize revenue, expenses, and net result for a date range."""
    start, end = valid_date(start), valid_date(end)
    if start > end:
        raise ValueError("Start date must not be after end date")
    return fetch_one("""SELECT
        (SELECT COALESCE(SUM(amount),0) FROM revenue
         WHERE revenue_date BETWEEN %s AND %s) AS revenue_total,
        (SELECT COALESCE(SUM(amount),0) FROM expenses
         WHERE expense_date BETWEEN %s AND %s) AS expense_total,
        (SELECT COALESCE(SUM(amount),0) FROM revenue
         WHERE revenue_date BETWEEN %s AND %s) -
        (SELECT COALESCE(SUM(amount),0) FROM expenses
         WHERE expense_date BETWEEN %s AND %s) AS net_result""",
        (start, end, start, end, start, end, start, end))


def financial_transactions(start, end, category=None):
    """Return combined revenue and expense transactions, optionally filtered by category."""
    start, end = valid_date(start), valid_date(end)

    if start > end:
        raise ValueError("Start date must not be after end date")

    sql = """SELECT * FROM (
            SELECT
                revenue_id AS transaction_id,
                NULL AS purchase_id,
                revenue_date AS transaction_date,
                'Revenue' AS transaction_type,
                source AS category,
                description,
                amount
            FROM revenue
            WHERE revenue_date BETWEEN %s AND %s

            UNION ALL

            SELECT
                e.expense_id AS transaction_id,
                e.purchase_id,
                e.expense_date AS transaction_date,
                'Expense' AS transaction_type,
                ec.name AS category,
                e.description,
                e.amount
            FROM expenses e
            JOIN expense_categories ec
                ON e.expense_category_id = ec.expense_category_id
            WHERE e.expense_date BETWEEN %s AND %s
        ) AS transactions"""

    params = [start, end, start, end]

    # Optional category filter
    if category is not None:
        sql += " WHERE category = %s"
        params.append(category)

    sql += " ORDER BY transaction_date DESC, transaction_type, transaction_id DESC"

    return fetch_all(sql, tuple(params))

# Pulls financial categories for selections.
def financial_categories():
    """Return revenue sources and expense category names for report filters."""
    return fetch_all("""SELECT category FROM (
            SELECT name AS category
            FROM expense_categories

            UNION

            SELECT DISTINCT source AS category
            FROM revenue
        ) AS categories
        ORDER BY category""")


def dashboard(start, end):
    """Combine date-range financial totals with inventory and vendor counts."""
    totals = financial_report(start, end)
    counts = fetch_one("""SELECT
        (SELECT COUNT(*) FROM inventory_items WHERE active=TRUE) AS inventory_count,
        (SELECT COUNT(*) FROM vw_low_stock) AS low_stock_count,
        (SELECT COUNT(*) FROM vendors WHERE active=TRUE) AS vendor_count""")
    return {**counts, **totals}


def record_purchase(vendor_id, invoice_number, purchase_date, lines, notes=""):
    """Receive a purchase with ONE atomic transaction:
    purchase + purchase lines + inventory increases + movements + one expense.
    A duplicate vendor/invoice fails and changes nothing (safe against retries).
    lines example: [{"item_id":1,"quantity":"5","unit_cost":"3.50"}].
    """
    vendor_id, invoice_number, when, normalized, total, notes = _purchase_input(vendor_id, invoice_number, purchase_date, lines, notes)
    seen = {line[0] for line in normalized}
    conn = get_connection()
    try:
        conn.start_transaction()
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute("SELECT vendor_id FROM vendors WHERE vendor_id=%s AND active=TRUE", (vendor_id,))
            if cursor.fetchone() is None:
                raise ValueError("Vendor not found or inactive")
            # Lock items in a consistent order for concurrent purchase requests.
            for item_id in sorted(seen):
                cursor.execute("SELECT item_id FROM inventory_items WHERE item_id=%s AND active=TRUE FOR UPDATE", (item_id,))
                if cursor.fetchone() is None:
                    raise ValueError(f"Inventory item {item_id} was not found or is inactive")
            cursor.execute("""INSERT INTO purchases
                (vendor_id, invoice_number, purchase_date, total_amount, notes)
                VALUES (%s,%s,%s,%s,%s)""",
                (vendor_id, invoice_number, when, total, notes))
            purchase_id = cursor.lastrowid
            for item_id, qty, cost, line_total in normalized:
                cursor.execute("""INSERT INTO purchase_items
                    (purchase_id,item_id,quantity,unit_cost,line_total)
                    VALUES (%s,%s,%s,%s,%s)""",
                    (purchase_id, item_id, qty, cost, line_total))
                line_id = cursor.lastrowid
                cursor.execute("""UPDATE inventory_items
                    SET quantity_on_hand=quantity_on_hand+%s,
                        estimated_unit_cost=%s WHERE item_id=%s""", (qty, cost, item_id))
                cursor.execute("""INSERT INTO inventory_transactions
                    (item_id,purchase_id,movement_type,quantity_change,reason,source_key)
                    VALUES (%s,%s,'PURCHASE',%s,%s,%s)""",
                    (item_id, purchase_id, qty, f"Received invoice {invoice_number}", f"PURCHASE_ITEM:{line_id}"))
            cursor.execute("""INSERT INTO expenses
                (expense_category_id,purchase_id,expense_date,amount,description)
                SELECT expense_category_id,%s,%s,%s,%s FROM expense_categories
                WHERE name='Inventory Purchases'""",
                (purchase_id, when, total, f"Vendor purchase {invoice_number}"))
            if cursor.rowcount != 1:
                raise ValueError("Expense category 'Inventory Purchases' missing; run sample data setup")
            conn.commit()
            return {"purchase_id": purchase_id, "total_amount": str(total), "items_received": len(normalized)}
        finally:
            cursor.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_expense(expense_category_id, expense_date, amount, description):
    """Create a standalone expense and return its new expense ID."""
    if not str(description).strip():
        raise ValueError("Expense description is required")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""INSERT INTO expenses
                (expense_category_id,purchase_id,expense_date,amount,description)
                VALUES (%s,NULL,%s,%s,%s)""",
                (int(expense_category_id), valid_date(expense_date), money(amount), str(description).strip()))
            conn.commit()
            return cursor.lastrowid
        finally:
            cursor.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_revenue(revenue_date, source, amount, description="", external_reference=None):
    """Create a revenue record and return its new revenue ID."""
    if not str(source).strip():
        raise ValueError("Revenue source is required")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        try:
            cursor.execute("""INSERT INTO revenue
                (revenue_date,source,amount,description,external_reference)
                VALUES (%s,%s,%s,%s,%s)""",
                (valid_date(revenue_date), str(source).strip(), money(amount), description, external_reference))
            conn.commit()
            return cursor.lastrowid
        finally:
            cursor.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def write_transaction():
    """Commit related changes together, or roll them all back on failure."""
    conn = get_connection()
    try:
        conn.start_transaction()
        cursor = conn.cursor(dictionary=True)
        try:
            yield cursor
        finally:
            cursor.close()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _decimal_input(value, label, minimum):
    """Validate exact cents/stock units and the DECIMAL(12,2) database range."""
    try:
        number = Decimal(str(value))
        if (not number.is_finite() or number < minimum or
                number > Decimal('9999999999.99') or number != number.quantize(CENTS)):
            raise ValueError
        return number.quantize(CENTS)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{label} must be between {minimum} and 9999999999.99, with at most two decimal places.") from exc


def _text_input(value, label, max_length, required=False):
    """Normalize required text input and enforce a maximum character length."""
    value = str(value or '').strip()
    if required and not value:
        raise ValueError(f"{label} is required.")
    if len(value) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters.")
    return value


def inventory_item(item_id):
    """Return one active inventory item, or None when it does not exist."""
    return fetch_one("""SELECT item_id, name, sku, unit, quantity_on_hand, reorder_level
                        FROM inventory_items WHERE item_id=%s AND active=TRUE""", (item_id,))


def record_inventory_usage(item_id, quantity, reason):
    """Deduct stock and record the movement atomically, without adding an expense."""
    qty = _decimal_input(quantity, 'Quantity used', CENTS)
    reason = _text_input(reason, 'Reason', 255, required=True)
    with write_transaction() as cursor:
        cursor.execute("""SELECT quantity_on_hand FROM inventory_items
                          WHERE item_id=%s AND active=TRUE FOR UPDATE""", (item_id,))
        item = cursor.fetchone()
        if item is None:
            raise ValueError('Inventory item not found or inactive.')
        if qty > item['quantity_on_hand']:
            raise ValueError('Quantity used cannot exceed the stock on hand.')
        cursor.execute("""UPDATE inventory_items SET quantity_on_hand=quantity_on_hand-%s
                          WHERE item_id=%s AND active=TRUE""", (qty, item_id))
        cursor.execute("""INSERT INTO inventory_transactions
                          (item_id,purchase_id,movement_type,quantity_change,reason,source_key)
                          VALUES (%s,NULL,'ADJUSTMENT',%s,%s,%s)""",
                       (item_id, -qty, reason, f'USAGE:{uuid4().hex}'))
        return item['quantity_on_hand'] - qty


# Only fixed SQL is selected by type; never interpolate a user-supplied table name.
_FINANCIAL_SELECT = {
    'revenue': """SELECT revenue_id AS transaction_id, revenue_date AS transaction_date,
                         source, amount, description, NULL AS purchase_id
                  FROM revenue WHERE revenue_id=%s""",
    'expense': """SELECT expense_id AS transaction_id, expense_date AS transaction_date,
                         expense_category_id, amount, description, purchase_id
                  FROM expenses WHERE expense_id=%s""",
}


def financial_record(kind, record_id):
    """Return one revenue or expense record by its record type and ID."""
    if kind not in _FINANCIAL_SELECT:
        raise ValueError('Unknown financial record type.')
    return fetch_one(_FINANCIAL_SELECT[kind], (record_id,))


def _lock_editable_record(cursor, kind, record_id):
    """Lock and fetch a standalone financial record, rejecting purchase-linked expenses."""
    if kind not in _FINANCIAL_SELECT:
        raise ValueError('Unknown financial record type.')
    cursor.execute(_FINANCIAL_SELECT[kind] + ' FOR UPDATE', (record_id,))
    record = cursor.fetchone()
    if record is None:
        raise ValueError('Financial record no longer exists.')
    if record['purchase_id'] is not None:
        raise ValueError('Purchase-linked expenses cannot be changed independently of their inventory delivery.')
    return record


def update_financial_record(kind, record_id, transaction_date, amount, description='',
                            source='', expense_category_id=None):
    """Update a standalone revenue or expense record in one transaction."""
    if kind not in _FINANCIAL_SELECT:
        raise ValueError('Unknown financial record type.')
    when = valid_date(transaction_date)
    amount = _decimal_input(amount, 'Amount', Decimal('0.00'))
    description = _text_input(description, 'Description', 255, required=(kind == 'expense'))
    if kind == 'revenue':
        source = _text_input(source, 'Revenue source', 100, required=True)
    else:
        try:
            expense_category_id = int(expense_category_id)
            if expense_category_id <= 0:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise ValueError('Please choose a valid expense category.') from exc
    with write_transaction() as cursor:
        _lock_editable_record(cursor, kind, record_id)
        if kind == 'revenue':
            cursor.execute("""UPDATE revenue SET revenue_date=%s, source=%s, amount=%s,
                              description=%s WHERE revenue_id=%s""",
                           (when, source, amount, description, record_id))
        else:
            cursor.execute('SELECT expense_category_id FROM expense_categories WHERE expense_category_id=%s',
                           (expense_category_id,))
            if cursor.fetchone() is None:
                raise ValueError('Please choose a valid expense category.')
            cursor.execute("""UPDATE expenses SET expense_date=%s, expense_category_id=%s,
                              amount=%s, description=%s WHERE expense_id=%s AND purchase_id IS NULL""",
                           (when, expense_category_id, amount, description, record_id))


def delete_financial_record(kind, record_id):
    """Delete a standalone revenue or expense record in one transaction."""
    with write_transaction() as cursor:
        _lock_editable_record(cursor, kind, record_id)
        if kind == 'revenue':
            cursor.execute('DELETE FROM revenue WHERE revenue_id=%s', (record_id,))
        else:
            cursor.execute('DELETE FROM expenses WHERE expense_id=%s AND purchase_id IS NULL', (record_id,))


# Purchase corrections use the same precision and limits as purchase intake.
def _purchase_input(vendor_id, invoice_number, purchase_date, lines, notes):
    """Validate and normalize purchase header and line input."""
    if not 1 <= len(lines) <= 20:
        raise ValueError('Enter between 1 and 20 purchase lines.')
    # Keep invoice identifiers as text so leading zeros are preserved.
    if not isinstance(invoice_number, str) or re.fullmatch(r"[0-9]{4}", invoice_number) is None:
        raise ValueError('Invoice number must contain exactly 4 digits (for example, 0123).')
    invoice = invoice_number
    notes = _text_input(notes, 'Notes', 255)
    when = valid_date(purchase_date)
    vendor_id = int(vendor_id)
    normalized, seen = [], set()
    for line in lines:
        item_id = int(line['item_id'])
        if item_id in seen:
            raise ValueError('List each item only once per purchase.')
        seen.add(item_id)
        qty = _decimal_input(line['quantity'], 'Quantity', CENTS)
        cost = _decimal_input(line['unit_cost'], 'Unit cost', Decimal('0'))
        line_total = (qty * cost).quantize(CENTS, rounding=ROUND_HALF_UP)
        _decimal_input(line_total, 'Line total', Decimal('0'))
        normalized.append((item_id, qty, cost, line_total))
    total = sum((x[3] for x in normalized), Decimal('0'))
    _decimal_input(total, 'Invoice total', Decimal('0'))
    return vendor_id, invoice, when, normalized, total, notes


def purchase_history(start, end):
    """Return purchases in a date range with their vendor names."""
    return fetch_all("""SELECT p.purchase_id,p.invoice_number,p.purchase_date,p.total_amount,
                        v.name AS vendor_name FROM purchases p JOIN vendors v ON v.vendor_id=p.vendor_id
                        WHERE p.purchase_date BETWEEN %s AND %s
                        ORDER BY p.purchase_date DESC,p.purchase_id DESC""", (valid_date(start), valid_date(end)))


def _purchase_lines(cursor, purchase_id):
    """Load all purchase lines for a purchase, ordered by item ID."""
    cursor.execute("""SELECT item_id,quantity,unit_cost,line_total FROM purchase_items
                      WHERE purchase_id=%s ORDER BY item_id""", (purchase_id,))
    return cursor.fetchall()


def _purchase_token(purchase, lines):
    """Create a stable hash of a purchase and its lines for optimistic edit checks."""
    import hashlib
    import json
    values = [purchase[k] for k in ('purchase_id','vendor_id','invoice_number','purchase_date','total_amount','notes')]
    values += [[row[k] for k in ('item_id','quantity','unit_cost','line_total')] for row in lines]
    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()


def purchase_details(purchase_id):
    """Return a purchase with its lines and change-detection token."""
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute('SELECT * FROM purchases WHERE purchase_id=%s', (purchase_id,))
            purchase = cursor.fetchone()
            if purchase is None:
                return None
            lines = _purchase_lines(cursor, purchase_id)
            purchase['lines'] = lines
            purchase['token'] = _purchase_token(purchase, lines)
            return purchase
        finally:
            cursor.close()
    finally:
        conn.close()


def correct_purchase(purchase_id, expected_token, *, replacement=None):
    """Edit/delete a delivery, its expense, and stock in a single transaction.
    Preserve movements; append a delta instead of rewriting historical usage.
    """
    new = _purchase_input(**replacement) if replacement is not None else None
    with write_transaction() as cursor:
        cursor.execute('SELECT * FROM purchases WHERE purchase_id=%s FOR UPDATE', (purchase_id,))
        purchase = cursor.fetchone()
        if purchase is None:
            raise ValueError('Purchase no longer exists.')
        old_lines = _purchase_lines(cursor, purchase_id)
        if not expected_token or expected_token != _purchase_token(purchase, old_lines):
            raise ValueError('This purchase has changed. Reload the record before correcting it.')
        if not old_lines:
            raise ValueError('This purchase has no item records. Check it in the database before correcting it.')
        cursor.execute('SELECT expense_id FROM expenses WHERE purchase_id=%s FOR UPDATE', (purchase_id,))
        expense = cursor.fetchone()
        if expense is None:
            raise ValueError('The linked expense is missing. Check this purchase in the database first.')
        if new:
            vendor, invoice, when, new_lines, total, notes = new
            cursor.execute('SELECT vendor_id FROM vendors WHERE vendor_id=%s AND (active=TRUE OR vendor_id=%s)', (vendor,purchase['vendor_id']))
            if cursor.fetchone() is None:
                raise ValueError('Supplier not found or inactive.')
        else:
            new_lines = []
        old = {r['item_id']: Decimal(str(r['quantity'])) for r in old_lines}
        updated = {r[0]: r[1] for r in new_lines}
        affected = sorted(old.keys() | updated.keys())
        deltas = {}
        for item_id in affected:
            cursor.execute('SELECT quantity_on_hand,active FROM inventory_items WHERE item_id=%s FOR UPDATE', (item_id,))
            item = cursor.fetchone()
            if item is None or (item_id not in old and not item['active']):
                raise ValueError(f'Inventory item {item_id} is unavailable.')
            delta = updated.get(item_id, Decimal('0')) - old.get(item_id, Decimal('0'))
            remaining = Decimal(str(item['quantity_on_hand'])) + delta
            if remaining < 0:
                raise ValueError(f'Correction would make item {item_id} stock negative. Reconcile the actual stock before correcting the purchase.')
            _decimal_input(remaining, 'Remaining stock', Decimal('0'))
            deltas[item_id] = delta
        if new:
            cursor.execute('UPDATE purchases SET vendor_id=%s,invoice_number=%s,purchase_date=%s,total_amount=%s,notes=%s WHERE purchase_id=%s', (vendor,invoice,when,total,notes,purchase_id))
            cursor.execute('UPDATE expenses SET expense_date=%s,amount=%s,description=%s WHERE purchase_id=%s', (when,total,f'Vendor purchase {invoice}',purchase_id))
        else:
            # Keep original movement history but remove the FK before deleting the purchase.
            cursor.execute('UPDATE inventory_transactions SET purchase_id=NULL WHERE purchase_id=%s', (purchase_id,))
            cursor.execute('DELETE FROM expenses WHERE purchase_id=%s', (purchase_id,))
        cursor.execute('DELETE FROM purchase_items WHERE purchase_id=%s', (purchase_id,))
        for item_id,qty,cost,line_total in new_lines:
            cursor.execute('INSERT INTO purchase_items (purchase_id,item_id,quantity,unit_cost,line_total) VALUES (%s,%s,%s,%s,%s)', (purchase_id,item_id,qty,cost,line_total))
        for item_id,delta in deltas.items():
            if delta:
                cursor.execute('UPDATE inventory_items SET quantity_on_hand=quantity_on_hand+%s WHERE item_id=%s', (delta,item_id))
                cursor.execute("""INSERT INTO inventory_transactions (item_id,purchase_id,movement_type,quantity_change,reason,source_key)
                              VALUES (%s,%s,'ADJUSTMENT',%s,%s,%s)""", (item_id,purchase_id if new else None,delta,f'Purchase {purchase_id} {"corrected" if new else "deleted"}',f'CORRECTION:{uuid4().hex}'))
        if not new:
            cursor.execute('DELETE FROM purchases WHERE purchase_id=%s', (purchase_id,))
        # Keep the estimated cost aligned with the last recorded remaining delivery.
        # If none remains, preserve the existing estimate (no earlier cost is known).
        for item_id in affected:
            cursor.execute('SELECT unit_cost FROM purchase_items WHERE item_id=%s ORDER BY purchase_id DESC LIMIT 1 FOR UPDATE', (item_id,))
            latest = cursor.fetchone()
            if latest is not None:
                cursor.execute('UPDATE inventory_items SET estimated_unit_cost=%s WHERE item_id=%s', (latest['unit_cost'],item_id))


def correct_stock(item_id, quantity, expected_quantity, reason):
    """Set actual stock while verifying the previously observed quantity and recording the delta."""
    target = _decimal_input(quantity, 'Actual quantity', Decimal('0'))
    expected = _decimal_input(expected_quantity, 'Previous stock', Decimal('0'))
    reason = _text_input(reason, 'Reason', 255, required=True)
    with write_transaction() as cursor:
        cursor.execute('SELECT quantity_on_hand FROM inventory_items WHERE item_id=%s AND active=TRUE FOR UPDATE', (item_id,))
        item = cursor.fetchone()
        if item is None:
            raise ValueError('Inventory item not found or inactive.')
        current = Decimal(str(item['quantity_on_hand']))
        if current != expected:
            raise ValueError('Stock has changed. Reload and check the current quantity before correcting it.')
        delta = target-current
        if delta:
            cursor.execute('UPDATE inventory_items SET quantity_on_hand=%s WHERE item_id=%s', (target,item_id))
            cursor.execute("""INSERT INTO inventory_transactions (item_id,purchase_id,movement_type,quantity_change,reason,source_key)
                              VALUES (%s,NULL,'ADJUSTMENT',%s,%s,%s)""", (item_id,delta,reason,f'STOCK:{uuid4().hex}'))
        return target
