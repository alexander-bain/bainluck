import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parse } from "postcss";

function singleColumnAtLargeText(sheet: string) {
  const css = parse(readFileSync(join(__dirname, "..", sheet), "utf8"));
  const singleColumn: string[] = [];
  css.walkAtRules("media", media => {
    if (media.params !== "(max-width: 640px) and (max-width: 18em)") return;
    media.walkRules(rule => {
      rule.walkDecls("grid-template-columns", declaration => {
        if (declaration.value === "minmax(0, 1fr)") singleColumn.push(...rule.selectors);
      });
    });
  });
  return singleColumn;
}

test("when large text makes a phone narrow in ems, the signs, bays, crates and records can stack", () => {
  expect(singleColumnAtLargeText("factory.module.css")).toEqual(expect.arrayContaining([
    ".heading", ".checksQueue", ".machines", ".crates", ".builders", ".shelf", ".clipboard", ".groupCrates",
  ]));
  expect(singleColumnAtLargeText("testWaitHistory.module.css")).toContain(".days");
});
