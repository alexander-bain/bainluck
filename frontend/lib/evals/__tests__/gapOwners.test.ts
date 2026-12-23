/**
 * A row without a reading names its owner in `gap-targets.json`. Nothing stands in
 * for a missing one: the rows do not load, so a dropped owner can not reach the
 * page as a link to somewhere else (#12518).
 */

import TARGETS from "@/lib/evals/data/gap-targets.json";

function loadRowsWith(gaps: Record<string, unknown>) {
  jest.isolateModules(() => {
    jest.doMock("@/lib/evals/data/gap-targets.json", () => ({ ...TARGETS, gaps }));
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    require("@/lib/evals/programRows");
  });
}

afterEach(() => jest.dontMock("@/lib/evals/data/gap-targets.json"));

it("loads the rows with every owner in place", () => {
  expect(() => loadRowsWith(TARGETS.gaps)).not.toThrow();
});

it.each(Object.keys(TARGETS.gaps))("does not load the rows when %s has no owner", (id) => {
  const rest: Record<string, unknown> = { ...TARGETS.gaps };
  delete rest[id];
  expect(() => loadRowsWith(rest)).toThrow(/issue/);
});
