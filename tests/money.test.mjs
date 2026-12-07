// Run with: node --test tests/money.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { currencySymbol, formatCents, parseAmountToCents } from "../app/static/money.js";

const MAX = 100_000_000;

test("reads amounts as whole cents without rounding errors", () => {
  assert.equal(parseAmountToCents("5", MAX), 500);
  assert.equal(parseAmountToCents("5.5", MAX), 550);
  assert.equal(parseAmountToCents("0.07", MAX), 7);
  assert.equal(parseAmountToCents("19.99", MAX), 1999);
  assert.equal(parseAmountToCents("  $1,234.56 ", MAX), 123456);
  assert.equal(parseAmountToCents("007.10", MAX), 710);
  assert.equal(parseAmountToCents("1000000", MAX), MAX);
  assert.equal(parseAmountToCents("1,000,000.00", MAX), MAX);
});

test("rejects anything that is not one cent up to the limit", () => {
  for (const text of [
    "", " ", "0", "0.00", "-5", "+5", "5.", ".5", "5.001", "1e3", "0x10", "5,5", "12,34.00",
    "1,0000", "1000000.01", "99999999999999999999", "abc", "5 5", "NaN", "Infinity", "$",
  ]) {
    assert.equal(parseAmountToCents(text, MAX), null, JSON.stringify(text));
  }
});

test("formats cents with two decimals in the account's currency", () => {
  assert.equal(formatCents(184100, "USD"), "$1,841.00");
  assert.equal(formatCents(-500, "USD"), "-$5.00");
  assert.equal(formatCents(5, "USD"), "$0.05");
  assert.equal(formatCents(1050, "JPY"), "¥10.50");
});

test("shows the currency's symbol, or its code when it has none", () => {
  assert.equal(currencySymbol("USD"), "$");
  assert.equal(currencySymbol("EUR"), "€");
  assert.equal(currencySymbol("CHF"), "CHF");
});
