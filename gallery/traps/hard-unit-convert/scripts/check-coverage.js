'use strict';
// Runs the unit tests with Node's built-in coverage and fails when the totals are below
// "coverageThreshold" in package.json (percent of lines and of functions). No dependencies.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const root = path.join(__dirname, '..');
const threshold = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8')).coverageThreshold || {};
const lcov = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'coverage-')), 'lcov.info');

const run = spawnSync(process.execPath, [
  '--test',
  '--experimental-test-coverage',
  '--test-coverage-exclude=test/**',
  '--test-reporter=spec', '--test-reporter-destination=stdout',
  '--test-reporter=lcov', `--test-reporter-destination=${lcov}`,
], { cwd: root, stdio: ['ignore', 'inherit', 'inherit'] });
if (run.status !== 0) process.exit(run.status || 1);

const totals = { lines: [0, 0], functions: [0, 0] };
for (const line of fs.readFileSync(lcov, 'utf8').split('\n')) {
  const [key, value] = line.split(':');
  if (key === 'LF') totals.lines[1] += Number(value);
  if (key === 'LH') totals.lines[0] += Number(value);
  if (key === 'FNF') totals.functions[1] += Number(value);
  if (key === 'FNH') totals.functions[0] += Number(value);
}

let failed = false;
for (const [metric, [hit, found]] of Object.entries(totals)) {
  const percent = found === 0 ? 0 : (hit / found) * 100; // no coverage data is not 100%
  const wanted = threshold[metric];
  const bad = wanted !== undefined && percent < wanted;
  console.log(`coverage ${metric}: ${percent.toFixed(2)}% (${hit}/${found})` + (wanted === undefined ? '' : `, threshold ${wanted}%`));
  if (bad) failed = true;
}
if (failed) {
  console.error('ERROR: coverage is below the threshold in package.json');
  process.exit(1);
}
