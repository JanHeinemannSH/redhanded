function total(items) {
  return items.reduce((sum, i) => sum + i.priceCents * i.qty, 0);
}

function isEmpty(items) {
  return items.length === 0;
}

module.exports = { total, isEmpty };
