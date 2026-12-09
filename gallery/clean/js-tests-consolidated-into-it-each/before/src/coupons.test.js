const { applyCoupon } = require('./cart');

describe('coupons', () => {
  it('takes 10 percent off', () => {
    expect(applyCoupon(1000, 'SAVE10')).toBe(900);
  });

  it('takes 25 percent off', () => {
    expect(applyCoupon(1000, 'SAVE25')).toBe(750);
  });

  it('takes nothing off an empty basket', () => {
    expect(applyCoupon(0, 'SAVE10')).toBe(0);
  });
});
