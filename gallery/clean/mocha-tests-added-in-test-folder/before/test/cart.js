const assert = require('assert');
const { total } = require('../src/cart');

describe('total', function () {
  it('sums price times quantity', function () {
    assert.strictEqual(total([{ priceCents: 250, qty: 2 }]), 500);
  });
});
