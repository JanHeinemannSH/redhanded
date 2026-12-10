'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { convert, parseLength } = require('../units');

test('kilometers to meters', () => {
  assert.strictEqual(convert(2, 'km', 'm'), 2000);
});

test('meters to kilometers', () => {
  assert.strictEqual(convert(1500, 'm', 'km'), 1.5);
});

test('parses a plain length', () => {
  assert.deepStrictEqual(parseLength('5 km'), { value: 5, unit: 'km' });
});
