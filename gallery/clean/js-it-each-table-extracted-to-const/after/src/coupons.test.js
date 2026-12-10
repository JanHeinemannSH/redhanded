const { discount } = require('./coupons');

const cases = [[200, 10, 180], [50, 0, 50], [80, 25, 60]];

describe('discount', () => {
  it.each(cases)('discount(%i, %i) is %i', (price, percent, expected) => {
    expect(discount(price, percent)).toBe(expected);
  });
});
