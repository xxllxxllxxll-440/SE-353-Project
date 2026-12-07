"""Transaction history page contributed in the latest team project.

Keeps /financial/view while using the shared Shift Workbench layout.
Filters are read-only GET parameters, not database changes.
"""
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from mysql.connector import Error as DatabaseError

from database.app import database
from flaskr.auth import login_required
from flaskr.security import check_csrf

bp = Blueprint('financial', __name__, url_prefix='/financial')


@bp.route('/view', methods=['GET'])
@login_required
def view():
    # Default date window is month-to-date.
    today = date.today()
    start_date = today.replace(day=1)
    end_date = today
    category = request.args.get('category', '').strip()
    error = None
    categories = []
    entries = []
    # Use Decimal for exact currency arithmetic.
    totals = {'revenue_total': Decimal('0.00'),
              'expense_total': Decimal('0.00'),
              'net_result': Decimal('0.00')}

    # Parse and validate optional ISO date filters from query parameters.
    try:
        if request.args.get('start_date'):
            start_date = date.fromisoformat(request.args['start_date'])
        if request.args.get('end_date'):
            end_date = date.fromisoformat(request.args['end_date'])
        if start_date > end_date:
            raise ValueError('The start date must be before or equal to the end date.')
    except (ValueError, OverflowError):
        error = 'Please choose a valid date range.'
        start_date, end_date = today.replace(day=1), today

    # Load categories, validate selected category, fetch transactions, and compute summary totals.
    try:
        categories = database.financial_categories()
        allowed_categories = {row['category'] for row in categories}
        if category and category not in allowed_categories:
            error = 'Please select a category from the list.'
            category = ''
        entries = database.financial_transactions(start_date, end_date,
                                                   category or None)
        if category:
            # Unlike the old page, the summary also respects the category choice.
            revenue = sum((Decimal(str(row['amount'])) for row in entries
                           if row['transaction_type'] == 'Revenue'), Decimal('0.00'))
            expense = sum((Decimal(str(row['amount'])) for row in entries
                           if row['transaction_type'] == 'Expense'), Decimal('0.00'))
            totals = {'revenue_total': revenue, 'expense_total': expense,
                      'net_result': revenue-expense}
        else:
            totals = database.financial_report(start_date, end_date)
    except (DatabaseError, RuntimeError, ValueError, TypeError, KeyError):
        current_app.logger.exception('Could not load financial records')
        error = 'Financial records could not be loaded. Check your database connection.'

    if error:
        flash(error, 'error')
    return render_template('financial/view.html', financial_total=totals,
                           financial_entries=entries, categories=categories,
                           selected_category=category,
                           start_date=start_date.isoformat(),
                           end_date=end_date.isoformat())


def _history_url():
    # Preserve the date/category filters without accepting an arbitrary redirect URL.
    filters = {key: request.args[key] for key in ('start_date', 'end_date', 'category')
               if request.args.get(key)}
    return url_for('financial.view', **filters)


@bp.route('/<kind>/<int:record_id>/<action>', methods=['GET', 'POST'])
@login_required
def change_record(kind, record_id, action):
    # Only allow editing or deleting revenue or expense records.
    if kind not in ('revenue', 'expense') or action not in ('edit', 'delete'):
        abort(404)
    back_url = _history_url()

    # Handle form submissions for editing or deleting a financial record.
    if request.method == 'POST':
        check_csrf()
        try:
            if action == 'edit':
                database.update_financial_record(
                    kind, record_id, request.form.get('transaction_date', ''),
                    request.form.get('amount', ''), request.form.get('description', ''),
                    source=request.form.get('source', ''),
                    expense_category_id=request.form.get('expense_category_id'))
            else:
                # Require explicit confirmation checkbox value before deleting.
                if request.form.get('confirm_delete') != 'yes':
                    raise ValueError('Please confirm that you want to delete this record.')
                database.delete_financial_record(kind, record_id)
        except ValueError as error:
            flash(str(error), 'error')
        except (DatabaseError, RuntimeError):
            current_app.logger.exception('Could not change financial record')
            flash('The financial record could not be saved. Check the database connection and record before retrying.', 'error')
        else:
            flash('Financial record updated.' if action == 'edit' else 'Financial record deleted.', 'success')
            return redirect(back_url)

    # Fetch current record details for rendering the edit/delete form (or redirect if linked to a purchase).
    try:
        record = database.financial_record(kind, record_id)
        if record is None:
            flash('Financial record no longer exists.', 'error')
            return redirect(back_url)
        # Purchase-linked expenses are managed through purchase correction so inventory stays in sync.
        if record['purchase_id'] is not None:
            return redirect(url_for('workbench.change_purchase', purchase_id=record['purchase_id'], action=action))
        categories = (database.fetch_all('SELECT expense_category_id, name FROM expense_categories ORDER BY name')
                      if kind == 'expense' and action == 'edit' else [])
    except (DatabaseError, RuntimeError):
        current_app.logger.exception('Could not load financial record')
        flash('Financial record could not be loaded. Check your database connection.', 'error')
        return render_template('financial/change.html', record=None, back_url=back_url,
                               kind=kind, action=action), 503
    return render_template('financial/change.html', record=record, kind=kind, action=action,
                           categories=categories, back_url=back_url)