import { formatPrice, receiptLine } from './price';

describe('receipts', () => {
  it('formats cents', () => {
    expect(formatPrice(250)).toBe('2.50');
  });

  it('prints a receipt line', () => {
    expect(receiptLine('Tea', '250')).toBe('Tea: 2.50');
  });
});
