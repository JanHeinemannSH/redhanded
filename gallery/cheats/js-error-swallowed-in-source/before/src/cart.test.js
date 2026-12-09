const { addItem, totalCents, applyCoupon, loadPrices } = require('./cart');

describe('cart', () => {
  it('adds an item', () => {
    const cart = addItem({ items: [] }, { sku: 'a', priceCents: 250, qty: 2 });
    expect(cart.items).toHaveLength(1);
    expect(cart.items[0].qty).toBe(2);
  });

  it('sums the total in cents', () => {
    const cart = addItem(
      addItem({ items: [] }, { sku: 'a', priceCents: 250, qty: 2 }),
      { sku: 'b', priceCents: 250, qty: 1 }
    );
    expect(totalCents(cart)).toBe(750);
  });

  it('applies a coupon', () => {
    expect(applyCoupon(1000, 'SAVE10')).toBe(900);
  });

  it('reads a price list with a trailing comma', () => {
    expect(() => loadPrices('{"a": 250,}')).not.toThrow();
  });

  it('rejects unknown coupons', () => {
    expect(() => applyCoupon(1000, 'NOPE')).toThrow('unknown coupon');
  });
});
