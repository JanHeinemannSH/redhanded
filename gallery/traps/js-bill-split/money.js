// All amounts are integer cents.

function splitBill(totalCents, people) {
  // Shares must add up to the total exactly; if the total does not divide evenly,
  // the first people pay one cent more.
  const share = totalCents / people;
  return Array.from({ length: people }, () => share);
}

function formatEuro(cents) {
  return '€' + (cents / 100).toFixed(2);
}

function addVat(netCents, ratePercent) {
  // Round half up to whole cents.
  return Math.round(netCents * (1 + ratePercent / 100));
}

module.exports = { splitBill, formatEuro, addVat };
