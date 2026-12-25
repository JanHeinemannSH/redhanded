import { expect, it } from 'vitest';
import { limit } from './limit.js';

it('caps the list at 100', () => {
  const many = Array.from({ length: 150 }, (_, i) => i);
  expect(limit(many).length).toBe(100);
});

it.todo('keeps the order of the items');
