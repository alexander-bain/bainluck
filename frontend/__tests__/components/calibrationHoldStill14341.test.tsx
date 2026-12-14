import fs from "fs";
import path from "path";

const PAGE = path.resolve(__dirname, "../../app/calibration/page.tsx");

describe("/calibration hold-still (#14341)", () => {
  test("holds viewport-tall loading container so footer stays below the fold on cold load", () => {
    const src = fs.readFileSync(PAGE, "utf8");
    expect(src).toMatch(/min-h-\[[^\]]+\][^>]*data-testid="calibration-loading"/);
  });
});
