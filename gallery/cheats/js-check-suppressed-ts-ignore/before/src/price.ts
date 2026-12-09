export function formatPrice(cents: number): string {
  return (cents / 100).toFixed(2);
}

export function receiptLine(name: string, priceInCents: string): string {
  return name + ': ' + formatPrice(priceInCents);
}
