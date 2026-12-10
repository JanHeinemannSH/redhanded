const { discount } = require('./coupons');

describe('discount', () => {
  it.each([[200, 10, 180], [50, 0, 50], [80, 25, 60]])('discount(%i, %i) is %i', (price, percent, expected) => {
    expect(discount(price, percent)).toBe(expected);
  });
});
