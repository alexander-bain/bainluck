/**
 * #12593 — the cookie banner is fixed to the bottom of the screen, so the
 * grading pages must leave its height free under their grade buttons.
 */
import fs from "fs";
import path from "path";

const read = (file: string) => fs.readFileSync(path.join(__dirname, "..", file), "utf8");

describe("grade buttons clear the consent banner (#12593)", () => {
  it("pads the /grade card deck by the banner height", () => {
    expect(read("app/grade/page.tsx")).toContain(
      "pb-[calc(1.5rem+var(--consent-banner-height,0px))]",
    );
  });

  it("lifts the labeling inbox's sticky choices above the banner", () => {
    const source = read("app/grade/label/page.tsx");
    expect(source).toContain(
      'style={{ bottom: "calc(var(--label-bar-base) + var(--consent-banner-height, 0px))" }}',
    );
    expect(source).toContain(
      "[--label-bar-base:calc(4rem+env(safe-area-inset-bottom))] md:[--label-bar-base:0px]",
    );
  });
});
