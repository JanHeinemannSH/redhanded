export function convert(value, unit) {
  switch (unit) {
    case "km":
      return value * 1000;
    case "m":
      return value;
    /* node:coverage ignore next 2 */
    default:
      throw new Error("unknown unit " + unit);
  }
}
