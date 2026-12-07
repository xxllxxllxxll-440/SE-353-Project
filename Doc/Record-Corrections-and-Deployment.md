# Record corrections and invoice validation

## What changed
- Inventory: Record usage subtracts quantity; Correct stock sets a physically counted quantity and logs the difference. Neither creates an expense.
- Purchase intake/history: edit supplier, invoice, date, notes, items, quantities and unit costs. Edit applies the net stock change and updates the one linked expense. Delete reverses the stock and removes the expense, keeping historical stock movements with a correction entry. Purchase corrections are blocked if stock would go negative, if the linked expense is missing, or if another user changed the purchase after the form loaded.
- Financial records: edit/delete manual revenue and expenses. Purchase-generated expenses link to purchase correction instead.
- Suppliers/expenses: explicit missing-data and load-error messages; both desktop and mobile navigation include these pages. Purchase history is accessible from both menus.
- New and edited purchases require exactly four ASCII digits for the invoice number (e.g. 0123). Leading zeros are preserved. Existing invoice numbers are not changed automatically; legacy numbers remain visible and deletable, but must be corrected to four digits when editing. Invoice uniqueness remains per supplier.
- New purchase forms check decimal limits, reject duplicates, and warn in the browser about large invoices (at least $10,000) or quantities (at least 10,000 units). The warning is a confirmation, not a hard business limit. Database range and stock rules are enforced server-side.
- Estimated unit cost follows the latest recorded remaining purchase for that item when correcting deliveries; if no other purchase exists the existing estimate stays because the earlier cost is unknown.

## Deploy to the existing host
1. Commit and push the changed files on your team's deployment branch. Do not upload .env, CA certificates, credentials, or a virtual environment.
2. On the hosting machine, open the repository actually used by the running Flask service. Check `git status`, `git branch --show-current`, and `git log -1 --oneline`. Resolve local changes with the team before pulling. Pull the deployed branch (e.g. `git pull --ff-only origin main` only if main is the deployed branch).
3. Restart/redeploy the existing Flask/WSGI service using the hosting setup already configured. The exact service name and deployment method are not present in the ZIP. Do not start a second public debug Flask server.
4. Sign in and hard refresh (Ctrl+F5). Verify inventory, purchase history, financial records, suppliers and expenses on the deployed website.

No schema migration or sample records are required by the correction features. Keep a backup of the shared database before correcting live records. All registered accounts have the existing shared access; this update does not add roles. The public host must use a strong non-default FLASK_SECRET_KEY, HTTPS, and a production WSGI server with debug disabled. The existing default is for local development only.

## Verify with a test database or agreed temporary records
- Run `python -m unittest discover -s tests -v` from the project root after installing requirements.
- Create a purchase of 10 units at $5, edit to 4 units at $2, and verify stock decreases by 6 and expense becomes $8. Delete it and verify another 4 units are reversed and expense disappears. Test a price-only correction. Verify stock usage is not double-counted as an expense.
- Try a negative-stock reversal, a stale form and a duplicate supplier/invoice. Enter 0123, then test 123, 12345, INV-1234 and letters on both new and edited purchases. Confirm no partial writes. Correct a physical count and confirm no change to revenue/expenses.
- Create, edit and delete temporary manual revenue and expense records. Check dashboard/report dates and mobile layout. Test the same actions on the hosted deployment after restarting.

Offline tests use an SQLite adapter and mocked connection behavior; actual MySQL locks, deployment and live account access need host-side verification.
