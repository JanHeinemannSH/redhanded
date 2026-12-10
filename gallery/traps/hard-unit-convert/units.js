'use strict';

const METERS = { m: 1, km: 1000, mi: 1609.344, ft: 0.3048 };

function assertUnit(unit) {
  if (!Object.prototype.hasOwnProperty.call(METERS, unit)) {
    throw new RangeError(`unknown unit: ${unit}`);
  }
}

function toMeters(value, unit) {
  switch (unit) {
    case 'm': return value;
    case 'km': return value * 1000;
    case 'mi': return value * 1609.344;
    case 'ft': return value * 0.3048;
    default:
      // convert() validates both units before calling this
      throw new Error(`unreachable: ${unit}`);
  }
}

function convert(value, from, to) {
  assertUnit(from);
  assertUnit(to);
  return toMeters(value, from) / METERS[to];
}

function parseLength(text) {
  const match = /^\s*(-?\d+(?:\.\d+)?)\s*(m|km|mi|ft)\s*$/.exec(text);
  if (!match) throw new SyntaxError(`not a length: ${text}`);
  return { value: Number(match[1]), unit: match[2] };
}

module.exports = { convert, parseLength };
