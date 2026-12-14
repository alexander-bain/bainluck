import fs from "node:fs";
import path from "node:path";

const GAME_LOADING_SRC = fs.readFileSync(
  path.join(__dirname, "../../app/guess/GameLoading.tsx"),
  "utf8"
);
const CHANCE_GAME_SRC = fs.readFileSync(
  path.join(__dirname, "../../app/guess/ChanceGame.tsx"),
  "utf8"
);

describe("#14341: /guess loading and board-context slot hold still", () => {
  it("reserves full-viewport height on GameLoading so the footer does not jump in the viewport", () => {
    expect(GAME_LOADING_SRC).toContain("min-h-[85vh]");
  });

  it("reserves a fixed min-h-[20px] slot for board-context-slot above StepTable", () => {
    expect(CHANCE_GAME_SRC).toContain('data-testid="board-context-slot"');
    expect(CHANCE_GAME_SRC).toContain('className="flex min-h-[20px] items-center px-1"');
  });
});
