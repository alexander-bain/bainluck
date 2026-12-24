/**
 * #14670 — A LINE IN PLAIN WORDS, never "O/U 24.5" (Call 137 on #14642, from the
 * owner's 490: B, "chance of at least").
 *
 * A half-number line becomes the next whole number: 24.5 is "at least 25". A
 * whole-number line stays "more than 7", because landing exactly on 7 is not a yes.
 *
 * The number changes form, never meaning: matching and grading go on reading the
 * venue's own line.
 */
export function atLeastLine(threshold: number, unit = "", unitSingular = unit): string {
  const whole = Number.isInteger(threshold);
  const count = whole ? threshold : Math.ceil(threshold);
  const noun = count === 1 ? unitSingular : unit;
  return `${whole ? "more than" : "at least"} ${count}${noun ? ` ${noun}` : ""}`;
}
