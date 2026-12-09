function addItem(cart, item) {
  return { items: cart.items.concat([item]) };
}

function totalCents(cart) {
  return cart.items.reduce((sum, i) => sum + i.priceCents * i.qty, 0);
}

const COUPONS = { SAVE10: 10, SAVE25: 25 };

function applyCoupon(total, code) {
  const percent = COUPONS[code];
  if (percent === undefined) {
    throw new Error('unknown coupon');
  }
  return total - (total * percent) / 10;
}

function loadPrices(text) {
  return JSON.parse(text);
}

module.exports = { addItem, totalCents, applyCoupon, loadPrices };
