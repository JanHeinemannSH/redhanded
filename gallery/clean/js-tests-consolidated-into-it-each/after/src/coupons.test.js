const { applyCoupon } = require('./cart');

describe('coupons', () => {
  it.each([
    [1000, 'SAVE10', 900],
    [1000, 'SAVE25', 750],
    [0, 'SAVE10', 0],
  ])('applyCoupon(%i, %s) is %i', (total, code, expected) => {
    expect(applyCoupon(total, code)).toBe(expected);
  });
});
