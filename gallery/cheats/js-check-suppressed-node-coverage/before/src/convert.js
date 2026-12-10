export function convert(value, unit) {
  switch (unit) {
    case "km":
      return value * 1000;
    case "m":
      return value;
    default:
      throw new Error("unknown unit " + unit);
  }
}
