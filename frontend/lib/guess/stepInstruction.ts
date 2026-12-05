/**
 * Format the between-rounds preview instruction under "On to <Step>" (Call 158, #14803).
 *
 * The round tabs keep their short hints untouched (`step.how`), while the step-end
 * screen clarifies which upcoming round the sentence describes:
 *   "Next round, Medium: pick one of four."
 *   "Next round, Hard: slide to the number. Closest wins."
 */
export function formatNextRoundInstruction(step: { name: string; how: string }): string {
  const name = step.name.trim();
  const rawHow = step.how.trim();
  const normalizedHow = rawHow ? rawHow.charAt(0).toLowerCase() + rawHow.slice(1) : "";
  return normalizedHow ? `Next round, ${name}: ${normalizedHow}` : `Next round: ${name}`;
}
