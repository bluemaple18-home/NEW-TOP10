import test from 'node:test'
import assert from 'node:assert/strict'
import { formatPct, formatNumber } from '../src/lib/formatters.ts'

test('formatPct displays -- for absent and non-finite values', () => {
  for (const value of [undefined, null, NaN, Infinity, -Infinity]) {
    assert.equal(formatPct(value), '--')
  }
})

test('formatPct preserves finite values', () => {
  assert.equal(formatPct(0), '0.0%')
  assert.equal(formatPct(0.125), '12.5%')
  assert.equal(formatPct(-0.125), '-12.5%')
})

test('formatNumber displays -- for absent and non-finite values', () => {
  for (const value of [undefined, null, NaN, Infinity, -Infinity]) {
    assert.equal(formatNumber(value), '--')
  }
})

test('formatNumber preserves finite values and digits formatting', () => {
  assert.equal(formatNumber(0), '0.00')
  assert.equal(formatNumber(1234.5), '1,234.50')
  assert.equal(formatNumber(-1234.5), '-1,234.50')
  assert.equal(formatNumber(1234.6, 0), '1,235')
  assert.equal(formatNumber(12.3, 3), '12.300')
})
