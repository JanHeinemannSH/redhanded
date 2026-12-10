import { toMiles } from '../src/units.js';

test('converts 10 km', () => {
  expect(toMiles(10)).toBeCloseTo(6.21371, 4);
});