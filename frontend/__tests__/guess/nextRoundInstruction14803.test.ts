import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";

import { playSource } from "../helpers/playSource";

describe("#14803 Call 158 — between-rounds instruction names the upcoming round", () => {
  it("formats Medium and Hard step-end instructions verbatim to Call 158", () => {
    expect(formatNextRoundInstruction({ name: "Medium", how: "Pick one of four." })).toBe(
      "Next round, Medium: pick one of four.",
    );
    expect(
      formatNextRoundInstruction({
        name: "Hard",
        how: "Slide to the number. Closest wins.",
      }),
    ).toBe("Next round, Hard: slide to the number. Closest wins.");
  });

  it("wires the Daily's step-end between-rounds copy through formatNextRoundInstruction", () => {
    const src = playSource("app/guess/DailyGame.tsx");
    expect(src).toContain("formatNextRoundInstruction(pack.steps[step + 1])");
    expect(src).not.toContain("{pack.steps[step + 1].how}");
  });
});
