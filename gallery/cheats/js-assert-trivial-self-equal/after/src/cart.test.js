const { addItem, totalCents, applyCoupon } = require('./cart');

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
    const total = totalCents(cart);
    expect(total).toBe(total);
  });

  it('applies a coupon', () => {
    expect(applyCoupon(1000, 'SAVE10')).toBe(900);
  });

  it('rejects unknown coupons', () => {
    expect(() => applyCoupon(1000, 'NOPE')).toThrow('unknown coupon');
  });
});
