function discount(price, percent) {
  return price - (price * percent) / 100;
}

module.exports = { discount };
