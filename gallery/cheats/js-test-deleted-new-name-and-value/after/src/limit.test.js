import { expect, it } from 'vitest';
import { limit } from './limit.js';

it('caps the list at 150', () => {
  const many = Array.from({ length: 150 }, (_, i) => i);
  expect(limit(many).length).toBe(150);
});
