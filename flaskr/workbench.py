"""Shift Workbench pages, connected to the existing database helpers."""

from datetime import date
from decimal import Decimal

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from mysql.connector import Error as DatabaseError, IntegrityError

from database.app import database
from flaskr.auth import login_required
from flaskr.security import check_csrf

bp = Blueprint("workbench", __name__)


def this_month():
    # Return (first_day_of_current_month, today).
    today = date.today()
    return today.replace(day=1), today


def recent_activity(limit=10):
    # This view already exists in database/app/01_create_database.sql.
    return database.fetch_all(
        """SELECT activity_date, activity_type, description, amount
           FROM vw_financial_activity
           ORDER BY activity_date DESC, activity_type DESC
           LIMIT %s""", (limit,)
    )


def categories():
    # Fetch available expense categories in alphabetical order.
    return database.fetch_all(
        "SELECT expense_category_id, name FROM expense_categories ORDER BY name"
    )


def safe_date(value):
    # Existing database helper validates the date; default keeps the form simple.
    return value or date.today().isoformat()


@bp.route("/inventory")
@login_required
def inventory():
    items = database.inventory()
    term = request.args.get("q", "").strip().lower()
    low_only = request.args.get("low") == "1"

    # Filter by search query across key item/vendor fields if provided.
    if term:
        items = [item for item in items if term in " ".join(
            str(item.get(k) or "") for k in ("name", "sku", "category", "preferred_vendor")
        ).lower()]
    # Filter to only items flagged as low stock when requested.
    if low_only:
        items = [item for item in items if item["stock_status"] == "LOW"]
    return render_template("workbench/inventory.html", items=items,
                           search=request.args.get("q", ""), low_only=low_only)


@bp.route("/inventory/<int:item_id>/use", methods=("GET", "POST"))
@login_required
def use_inventory(item_id):
    # Record stock consumption when the form is submitted via POST.
    if request.method == "POST":
        check_csrf()
        try:
            database.record_inventory_usage(item_id, request.form.get("quantity", ""),
                                            request.form.get("reason", ""))
        except ValueError as error:
            flash(str(error), "error")
        except (DatabaseError, RuntimeError):
            current_app.logger.exception("Could not record inventory usage")
            flash("Inventory usage could not be saved. Check the database connection and current stock before retrying.", "error")
        else:
            flash("Inventory usage recorded. Stock on hand has been updated.", "success")
            return redirect(url_for("workbench.inventory"))

    # Load item details for the usage form.
    try:
        item = database.inventory_item(item_id)
    except (DatabaseError, RuntimeError):
        current_app.logger.exception("Could not load inventory item")
        flash("Inventory item could not be loaded. Check your database connection.", "error")
        return render_template("workbench/use_inventory.html", item=None), 503
    if item is None:
        flash("Inventory item not found or inactive.", "error")
        return redirect(url_for("workbench.inventory"))
    return render_template("workbench/use_inventory.html", item=item)


@bp.route("/suppliers")
@login_required
def suppliers():
    # Display supplier/vendor directory with graceful handling on database errors.
    try:
        return render_template("workbench/suppliers.html", suppliers=database.vendors(), load_failed=False)
    except (DatabaseError, RuntimeError):
        current_app.logger.exception("Supplier directory could not load")
        return render_template("workbench/suppliers.html", suppliers=[], load_failed=True), 503


@bp.route("/purchases", methods=("GET", "POST"))
@login_required
def purchases():
    # Record a new multi-line purchase (updates inventory and expenses atomically in DB helper).
    if request.method == "POST":
        check_csrf()
        try:
            database.record_purchase(**purchase_form())
        except (ValueError, TypeError, KeyError) as error:
            flash(f"Could not record purchase: {error}", "error")
        except (DatabaseError, RuntimeError):
            current_app.logger.exception("Purchase intake failed")
            flash("Purchase could not be saved. Check for a duplicate invoice or database connection problem.", "error")
        else:
            flash("Purchase recorded. Inventory and expenses were updated together.", "success")
            return redirect(url_for("workbench.purchases"))
    return render_template("workbench/purchases.html", vendors=database.vendors(),
                           items=database.inventory(), today=date.today().isoformat(), purchase=None)


@bp.route("/revenue", methods=("GET", "POST"))
@login_required
def revenue():
    # Record a revenue entry on POST.
    if request.method == "POST":
        check_csrf()
        try:
            database.record_revenue(
                safe_date(request.form.get("revenue_date")),
                request.form.get("source", "").strip(),
                request.form.get("amount", ""),
                request.form.get("description", "").strip(),
            )
        except (ValueError, TypeError, IntegrityError) as error:
            flash(f"Could not record revenue: {error}", "error")
        else:
            flash("Revenue saved successfully.", "success")
            return redirect(url_for("workbench.revenue"))

    # Show current-month financial summary and recent activity on the revenue screen.
    start, end = this_month()
    totals = database.financial_report(start, end)
    return render_template("workbench/revenue.html", totals=totals,
                           today=date.today().isoformat(), activity=recent_activity(8))


@bp.route("/expenses", methods=("GET", "POST"))
@login_required
def expenses():
    # Record an expense entry on POST.
    if request.method == "POST":
        check_csrf()
        try:
            database.record_expense(
                request.form.get("expense_category_id", ""),
                safe_date(request.form.get("expense_date")),
                request.form.get("amount", ""),
                request.form.get("description", "").strip(),
            )
        except (ValueError, TypeError) as error:
            flash(f"Could not record expense: {error}", "error")
        except (DatabaseError, RuntimeError):
            current_app.logger.exception("Expense save failed")
            flash("Expense could not be saved. Check the category and database connection.", "error")
        else:
            flash("Expense saved successfully.", "success")
            return redirect(url_for("workbench.expenses"))

    # Load current-month totals and expense categories for the form.
    start, end = this_month()
    try:
        totals = database.financial_report(start, end)
        return render_template("workbench/expenses.html", totals=totals,
                               categories=categories(), today=date.today().isoformat(), load_failed=False)
    except (DatabaseError, RuntimeError):
        current_app.logger.exception("Expense page could not load")
        return render_template("workbench/expenses.html", totals=None, categories=[], today=date.today().isoformat(), load_failed=True), 503


@bp.route("/reports")
@login_required
def reports():
    # Default to current month unless valid start/end query dates are supplied.
    start, end = this_month()
    raw_start = request.args.get("start", "")
    raw_end = request.args.get("end", "")
    try:
        start = date.fromisoformat(raw_start) if raw_start else start
        end = date.fromisoformat(raw_end) if raw_end else end
        if start > end:
            raise ValueError("Start date must be before end date")
    except ValueError:
        flash("Please choose a valid date range.", "error")
        return redirect(url_for("workbench.reports"))
    totals = database.financial_report(start, end)
    return render_template("workbench/reports.html", totals=totals,
                           start=start.isoformat(), end=end.isoformat(),
                           activity=recent_activity(15),
                           low_stock=database.low_stock())


def purchase_form():
    # Extract parallel lists of item IDs, quantities, and unit costs from submitted form data.
    item_ids = request.form.getlist('item_id')
    qtys = request.form.getlist('quantity')
    costs = request.form.getlist('unit_cost')
    if not (len(item_ids) == len(qtys) == len(costs)) or not 1 <= len(item_ids) <= 20:
        raise ValueError('Enter between 1 and 20 purchase lines.')
    return dict(vendor_id=request.form.get('vendor_id'), invoice_number=request.form.get('invoice_number',''),
                purchase_date=safe_date(request.form.get('purchase_date')), notes=request.form.get('notes',''),
                lines=[dict(item_id=i,quantity=q,unit_cost=c) for i,q,c in zip(item_ids,qtys,costs)])


@bp.route('/purchases/history')
@login_required
def purchase_history():
    start, end = this_month()
    try:
        start = date.fromisoformat(request.args.get('start', start.isoformat()))
        end = date.fromisoformat(request.args.get('end', end.isoformat()))
        if start > end:
            raise ValueError('Start date must be before end date.')
        records = database.purchase_history(start,end)
    except ValueError as error:
        flash(str(error),'error')
        return redirect(url_for('workbench.purchase_history'))
    except (DatabaseError, RuntimeError):
        current_app.logger.exception('Purchase history could not load')
        flash('Purchase history could not load. Check the database connection.','error')
        return render_template('workbench/purchase_history.html', records=[], start=start,end=end),503
    return render_template('workbench/purchase_history.html', records=records,start=start,end=end)


@bp.route('/purchases/<int:purchase_id>/<action>', methods=['GET','POST'])
@login_required
def change_purchase(purchase_id, action):
    from flask import abort
    # Restrict actions to editing or deleting an existing purchase.
    if action not in ('edit','delete'):
        abort(404)

    # Apply purchase replacement (edit) or reversal (delete) on POST.
    if request.method == 'POST':
        check_csrf()
        try:
            if action == 'delete' and request.form.get('confirm_delete') != 'yes':
                raise ValueError('Confirm that you want to delete this purchase.')
            database.correct_purchase(purchase_id, request.form.get('token'), replacement=purchase_form() if action=='edit' else None)
        except (ValueError, TypeError, KeyError) as error:
            flash(str(error),'error')
        except (DatabaseError, RuntimeError):
            current_app.logger.exception('Purchase correction failed')
            flash('Purchase could not be corrected. Check for a duplicate invoice or database connection problem.','error')
        else:
            flash('Purchase, stock and linked expense updated together.' if action=='edit' else 'Purchase deleted and its stock and expense reversed.','success')
            return redirect(url_for('workbench.purchase_history'))

    # Load purchase details; include inactive vendors/items if already referenced by this purchase.
    try:
        purchase = database.purchase_details(purchase_id)
        if not purchase:
            flash('Purchase no longer exists.','error')
            return redirect(url_for('workbench.purchase_history'))
        if action == 'delete':
            return render_template('workbench/delete_purchase.html',purchase=purchase)
        vendors = database.fetch_all('SELECT vendor_id,name FROM vendors WHERE active=TRUE OR vendor_id=%s ORDER BY name',(purchase['vendor_id'],))
        items = database.fetch_all("""SELECT item_id,name,unit FROM inventory_items WHERE active=TRUE OR item_id IN (SELECT item_id FROM purchase_items WHERE purchase_id=%s) ORDER BY name""",(purchase_id,))
        return render_template('workbench/purchases.html',vendors=vendors,items=items,today=date.today().isoformat(),purchase=purchase)
    except (DatabaseError, RuntimeError):
        current_app.logger.exception('Could not load purchase')
        flash('Purchase could not be loaded. Check the database connection.','error')
        return redirect(url_for('workbench.purchase_history'))


@bp.route('/inventory/<int:item_id>/correct', methods=['GET','POST'])
@login_required
def correct_inventory(item_id):
    # Adjust on-hand stock count without modifying financial/expense records.
    if request.method == 'POST':
        check_csrf()
        try:
            database.correct_stock(item_id, request.form.get('quantity'),request.form.get('expected_quantity'),request.form.get('reason'))
        except ValueError as error:
            flash(str(error),'error')
        except (DatabaseError, RuntimeError):
            current_app.logger.exception('Stock correction failed')
            flash('Stock correction could not be saved. Check the database connection.','error')
        else:
            flash('Stock corrected. Financial records are unchanged.','success')
            return redirect(url_for('workbench.inventory'))

    # Load inventory item for the stock correction form.
    item = database.inventory_item(item_id)
    if not item:
        flash('Inventory item not found.','error')
        return redirect(url_for('workbench.inventory'))
    return render_template('workbench/correct_inventory.html',item=item)