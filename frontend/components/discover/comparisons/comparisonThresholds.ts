// Only group the whole digits for display. Keep the sign, decimal places
// and unit verbatim, including quantities beyond Number's safe range.
export function readableThreshold(text: string) {
  return text.replace(/^[<>≤≥] -?\d{4,}/, part => part.replace(/\B(?=(\d{3})+$)/g, ","));
}

// Keep the complete amount together before the directory splits search
// words on punctuation. Compare strings so decimals and big integers survive.
const amount = /(^|\s)(?:([<>]=?|[≤≥])\s*)?([-−+]?\d(?:[\d,.]*\d)?(?:\s*%)?)(?=[,.]?(?:\s|$))/g;

// On a mixed shelf the other cards still need the whole printed amount.
// In particular, Top 10 and Top 25 cannot supply the two halves of 10.25.
export function explicitAmounts(query: string) {
  return Array.from(query.matchAll(amount), match => match[0].trim())
    .filter(text => !/^\d+$/.test(text));
}

export function filterThresholds(query: string, columns: string[]) {
  const matched = new Set<string>();
  let valid = true;
  const rest = query.replace(amount, (token, space, sign, value) => {
    const direction = sign === ">=" ? "≥" : sign === "<=" ? "≤" : sign;
    const number = value.replace("−", "-").replace(/\s+/g, "");
    const column = columns.find(label => {
      const [op, raw] = label.split(" ");
      if (direction && direction !== op) return false;
      const displayed = readableThreshold(label).split(" ")[1];
      return [raw, displayed].some(n => n === number || n?.replace(/%$/, "") === number);
    });
    if (!column) {
      // A bare integer can still be part of the title or a contender's name.
      if (!direction && /^\d+$/.test(value)) return token;
      valid = false;
      return space;
    }
    matched.add(readableThreshold(column));
    return space;
  });
  if (!valid) return null;
  return {
    rest,
    labels: [...matched].join(" · "),
    // Only units belong in the ordinary word filter. An integer part
    // from one column must never combine with a fraction from another.
    units: columns.map(label => label.split(" ").slice(2).join(" ")),
  };
}
