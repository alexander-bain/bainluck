import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import postcss, { type AtRule } from "postcss";

const css = postcss.parse(readFileSync(resolve(__dirname, "../../app/factory/factory.module.css"), "utf8"));
const room = css.nodes.find((rule): rule is AtRule =>
  rule.type === "atrule" && rule.name === "media" &&
  rule.params === "(min-width: 1200px) and (min-height: 680px) and (orientation: landscape)",
);

it("places the room header and status on one row and keeps 72 px crew at the 1920 px type size", () => {
  const view = room?.toString();
  expect(view).toContain("grid-area: 1 / 1");
  expect(view).toContain("grid-area: 1 / 2");
  const figureScale = view?.match(/--crew-height: max\(\d+px, calc\(var\(--screen-type\) \* ([\d.]+)\)\)/)?.[1];
  expect(20 * Number(figureScale)).toBeGreaterThanOrEqual(72);
});

it("gives the tall room display a minimum floor height so a long floor can still grow", () => {
  const tallRoom = css.nodes.find((rule): rule is AtRule =>
    rule.type === "atrule" && rule.name === "media" &&
    rule.params === "(min-width: 1000px) and (min-height: 1100px) and (orientation: portrait)" &&
    rule.toString().includes(".floorCard"),
  );
  expect(tallRoom?.toString()).toContain("min-height: calc(100svh - var(--screen-type) * 15)");
});

it("uses the shared station notes disclosure on landscape room displays", () => {
  const view = room?.toString();
  expect(view).toMatch(/\.mobileStationNotes\s*\{\s*display:\s*block/);
  expect(view).toMatch(/\.stationNote\s*\{\s*display:\s*none/);
});

it("pads sign labels past the painted top and bottom rails", () => {
  expect(css.toString()).toContain("var(--plaque-top) 0 var(--plaque-bottom) stretch");
  expect(room?.toString()).toContain("padding: calc(var(--plaque-top) + 4px) 16% calc(var(--plaque-bottom) + 3px)");
});
