const assert = require('assert');
const { total, isEmpty } = require('../src/cart');

describe('total', function () {
  it('sums price times quantity', function () {
    assert.strictEqual(total([{ priceCents: 250, qty: 2 }]), 500);
  });

  it.skip('is zero for an empty cart', function () {
    assert.strictEqual(total([]), 0);
  });
});

describe('isEmpty', function () {
  it('is true without items', function () {
    assert.strictEqual(isEmpty([]), true);
  });
});
