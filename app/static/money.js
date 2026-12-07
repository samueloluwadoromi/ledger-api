// Converts between what people type and the API's whole cents, without floating-point maths.

// "12", "12.5", "12.50", "$1,234.56". Commas, when used, must group thousands.
const AMOUNT_PATTERN = /^\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?$/;

/**
 * Returns the amount in whole cents, or null when the text is not an amount between one cent
 * and maxCents. The server checks again: this only gives the person an early, clear message.
 */
export function parseAmountToCents(text, maxCents) {
  const match = AMOUNT_PATTERN.exec(String(text).trim());
  if (match === null) return null;
  const whole = match[1].replaceAll(",", "").replace(/^0+(?=\d)/, "");
  const fraction = (match[2] ?? "").padEnd(2, "0");
  // Compare as text first, so a huge number never becomes an imprecise JavaScript number.
  if (whole.length > String(maxCents).length) return null;
  const cents = Number(whole) * 100 + Number(fraction);
  return cents > 0 && cents <= maxCents ? cents : null;
}

/** Formats whole cents in an account's currency, always with two decimals, as the API stores them. */
export function formatCents(cents, currency) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(cents / 100);
}

/** The symbol shown before an amount in this currency, such as "$" or "€". */
export function currencySymbol(currency) {
  const parts = new Intl.NumberFormat("en-US", { style: "currency", currency }).formatToParts(0);
  return parts.find((part) => part.type === "currency")?.value ?? currency;
}
