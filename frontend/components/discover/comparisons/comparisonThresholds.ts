// Only group the whole digits for display. Keep the sign, decimal places
// and unit verbatim, including quantities beyond Number's safe range.
export function readableThreshold(text: string) {
  return text.replace(/^[<>≤≥] -?\d{4,}/, part => part.replace(/\B(?=(\d{3})+$)/g, ","));
}

// Parse the query once, before punctuation gets stripped by the word filter.
// USD is the server's canonical unit for both $ and US$.
const amount = /(^|\s)(?:([<>]=?|[≤≥])\s*)?(?:([-−+]?)(US\$|\p{Sc})\s*)?([-−+]?\.?\d(?:[\d,.]*\d)?)(?=[,.]?(?:\s|$)|[%°\p{Sc}])/gu;

function unitOf(label: string) {
  return label.endsWith("%") ? "%" : label.split(" ").slice(2).join(" ");
}

// A printed unit can be several words. Recognize symbols and unit codes
// even if no table offers that unit. A place like Cedar cannot supply °C.
function suffixOf(tail: string, units: string[], bare: boolean) {
  if (/^\p{L}\./u.test(tail)) return undefined; // Dotted initials belong to a name.
  const symbol = /^(?:%|°\p{L}*|\p{Sc}|\p{Lu}{1,3})(?=\s|$|[,.])/u.exec(tail)?.[0];
  const printed = units.find(unit => tail.startsWith(unit) && /^(?:[\s,.]|$)/.test(tail.slice(unit.length)));
  // An unmarked integer followed by an acronym can be a topic like “Top 10 AP”.
  if (!printed && bare && symbol && /^\p{Lu}{2,3}$/u.test(symbol)) return undefined;
  return printed ?? symbol;
}

export function thresholdSearch(query: string, labels: string[]) {
  const units = [...new Set(labels.map(unitOf).filter(Boolean))].sort((a, b) => b.length - a.length);
  const amounts = Array.from(query.matchAll(amount), match => {
    const [token, space, sign, prefixSign, currency, digits] = match;
    const start = match.index + space.length;
    const end = match.index + token.length;
    const tail = query.slice(end).trimStart();
    const bare = /^\d+$/.test(token.trim());
    const suffix = suffixOf(tail, units, bare);
    const stop = suffix ? query.length - tail.length + suffix.length : end;
    const text = query.slice(start, stop);
    const prefix = currency === "$" || currency === "US$" ? "USD" : currency;
    const direction = sign === ">=" ? "≥" : sign === "<=" ? "≤" : sign;
    const number = ((prefixSign || "") + digits).replace("−", "-").replace(/^(-?)\./, (_, sign) => sign + "0.");
    // Only explicit numeric notation constrains other card types. Words
    // after a plain rank still belong to the topic or contender search.
    const marked = !bare || /^[%°\p{Sc}]/u.test(tail);
    return { start, stop, text, prefix, suffix, direction, number, marked };
  });

  // On a mixed shelf, Top 10 and Top 25 cannot supply two halves of $10.25.
  const explicit = amounts.filter(a => a.marked).map(a => a.text);

  function filter(columns: string[]) {
    const matched = new Set<string>();
    let rest = "";
    let cursor = 0;
    for (const a of amounts) {
      const column = columns.find(label => {
        const [op, raw] = label.split(" ");
        const unit = unitOf(label);
        if (a.direction && a.direction !== op) return false;
        if ((a.prefix && a.prefix !== unit) || (a.suffix && a.suffix !== unit)) return false;
        const displayed = readableThreshold(label).split(" ")[1];
        return [raw, displayed].some(n => n.replace(/%$/, "") === a.number);
      });
      if (!column) {
        // A bare integer can still be a year or part of a name.
        if (/^\d+$/.test(a.text)) continue;
        return null;
      }
      matched.add(readableThreshold(column));
      rest += query.slice(cursor, a.start);
      cursor = a.stop;
    }
    return { rest: rest + query.slice(cursor), labels: [...matched].join(" · "), units: columns.map(unitOf) };
  }

  return { explicit, filter };
}
