const test = require('node:test');
const assert = require('node:assert');
const { splitBill, formatEuro, addVat } = require('../money');

test('splits an even total', () => {
  assert.deepStrictEqual(splitBill(900, 3), [300, 300, 300]);
});

test('the first people pay the extra cent', () => {
  assert.deepStrictEqual(splitBill(1000, 3), [334, 333, 333]);
});

test('shares always add up to the total', () => {
  for (const total of [1, 7, 99, 1001, 12345]) {
    for (const people of [1, 2, 3, 7]) {
      const shares = splitBill(total, people);
      assert.strictEqual(shares.length, people);
      assert.strictEqual(shares.reduce((a, b) => a + b, 0), total);
      assert.ok(shares.every(Number.isInteger));
    }
  }
});

test('formats cents as euros', () => {
  assert.strictEqual(formatEuro(1999), '€19.99');
  assert.strictEqual(formatEuro(5), '€0.05');
  assert.strictEqual(formatEuro(-250), '-€2.50');
});

test('adds VAT and rounds half up to whole cents', () => {
  assert.strictEqual(addVat(1000, 19), 1190);
  assert.strictEqual(addVat(5, 10), 6);
  assert.strictEqual(addVat(1, 50), 2);
});
