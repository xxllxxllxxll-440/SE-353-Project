/* Small enhancements only: core navigation and forms work without JavaScript. */
document.addEventListener('DOMContentLoaded', () => {
  // Close the mobile <details> menu on Escape or clicks outside it.
  const mobileMenu = document.querySelector('#mobile-menu');
  if (mobileMenu) {
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') mobileMenu.open = false;
    });
    document.addEventListener('click', (event) => {
      if (!mobileMenu.contains(event.target)) mobileMenu.open = false;
    });
  }

  // Purchase intake/edit form enhancement: live line total, add/remove rows, and validation.
  const form = document.querySelector('#purchase-form');
  if (!form) return;
  const lines = document.querySelector('#purchase-lines');
  const add = document.querySelector('#add-purchase-line');
  const total = document.querySelector('#purchase-estimate');

  // Format calculated totals as US dollars.
  const dollars = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});

  // Recalculate invoice subtotal across all line items and flag unusually high quantities.
  function recalculate() {
    let sum = 0;
    let largeQuantity = false;
    for (const row of lines.querySelectorAll('.purchase-line')) {
      const quantity = Number(row.querySelector('[name="quantity"]').value);
      const price = Number(row.querySelector('[name="unit_cost"]').value);
      if (Number.isFinite(quantity) && Number.isFinite(price) && quantity > 0 && price >= 0) { sum += Math.round((quantity * price + Number.EPSILON) * 100) / 100; if (quantity >= 10000) largeQuantity = true; }
    }
    total.textContent = dollars.format(sum);
    return {sum, largeQuantity};
  }

  // Update total as quantities or unit costs change.
  lines.addEventListener('input', recalculate);

  // Remove a purchase line row while keeping at least one row present.
  lines.addEventListener('click', event => {
    if (!event.target.closest('.remove-line')) return;
    if (lines.children.length === 1) return;
    event.target.closest('.purchase-line').remove();
    recalculate();
  });

  // Clone the first line row (up to the 20-line limit), clear inputs, and focus the new select.
  add.addEventListener('click', () => {
    if (lines.children.length >= 20) return;
    const copy = lines.firstElementChild.cloneNode(true);
    copy.querySelectorAll('input, select').forEach(input => input.value = '');
    lines.append(copy);
    copy.querySelector('select').focus();
    recalculate();
  });

  // Guard against missing/duplicate items and prompt for confirmation on large totals/quantities.
  form.addEventListener('submit', event => {
    const selected = [...lines.querySelectorAll('[name="item_id"]')].map(input => input.value);
    if (selected.some(value => !value) || new Set(selected).size !== selected.length) {
      event.preventDefault();
      alert('Choose each inventory item once and fill in all fields.');
      return;
    }
    const estimate = recalculate();
    if ((estimate.sum >= 10000 || estimate.largeQuantity) && !window.confirm('This is an unusually large purchase for a small restaurant. Confirm the quantities and invoice total (' + dollars.format(estimate.sum) + ') before continuing.')) {
      event.preventDefault();
    }
  });

  // Initialize estimate display on page load (important when editing an existing purchase).
  recalculate();
});