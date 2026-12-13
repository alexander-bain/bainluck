import { readFileSync } from "fs";
import { join } from "path";
import { formatNextRoundInstruction } from "@/lib/guess/stepInstruction";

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

  it("wires ChanceGame step-end between-rounds copy through formatNextRoundInstruction", () => {
    const src = readFileSync(
      join(__dirname, "../..", "app", "guess", "ChanceGame.tsx"),
      "utf8",
    );
    expect(src).toContain("formatNextRoundInstruction(pack.steps[step + 1])");
    expect(src).not.toContain("{pack.steps[step + 1].how}");
  });
});
