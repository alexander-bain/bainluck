/**
 * #13764: in dark appearance these iPhone screens measured a team's colour
 * against a white card, so a navy team was drawn almost black on a dark card.
 * The resolved colours are pinned in `BainLuckTests/DarkTeamInk13764Tests.swift`;
 * this guard pins that every screen says which appearance it is in.
 */

import { readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck");
const read = (path: string) =>
  readFileSync(join(APP, path), "utf8")
    .split("\n")
    .filter((line) => !line.trimStart().startsWith("//"))
    .join("\n");
const count = (source: string, text: string) => source.split(text).length - 1;

const SCREENS = [
  "Components/EventAtlasCricketCards11666.swift",
  "Components/EvolutionChartView.swift",
  "Components/FuturesAtlasPresentation11666.swift",
  "Components/LadderCardView.swift",
  "Views/DiscoverView.swift",
  "Views/SharedLinkArrivalView212A.swift",
  "Views/TeamDetailView.swift",
];

describe("#13764: team colours know the appearance they are drawn in", () => {
  it.each(SCREENS)("%s never measures a team colour against white only", (path) => {
    const source = read(path);
    expect(source).not.toContain("TeamTextContrast.cardColors(");
    expect(source).not.toContain("TeamTextContrast.textHexOnCard(");
    expect(source).toContain("@Environment(\\.colorScheme) private var colorScheme");
  });

  it("hands the appearance to each colour rule", () => {
    const chart = read("Components/EvolutionChartView.swift");
    expect(chart).toContain("index: index, colorScheme: colorScheme))");

    const market = read("Components/FuturesAtlasPresentation11666.swift");
    expect(market).toMatch(/EvolutionOutcomeColour\.markHex\([^)]*colorScheme: colorScheme\s*\)/);

    const discover = read("Views/DiscoverView.swift");
    expect(count(discover, "GuessCardTeamTextColour.homeHex(event, colorScheme: colorScheme)")).toBe(2);
    expect(discover).toContain("content.thresholdColor(colorScheme)");
    expect(count(discover, "content.resultColor(colorScheme)")).toBe(2);

    const cricket = read("Components/EventAtlasCricketCards11666.swift");
    expect(count(cricket, "TeamTextContrast.surfaceColors(")).toBe(3);
    expect(cricket).toContain("presentationInput(now: now, colorScheme: colorScheme)");
    expect(cricket).toContain(
      "presentationInput(selectedRowID: selectedRowID, now: now, colorScheme: colorScheme)"
    );

    expect(read("Views/SharedLinkArrivalView212A.swift")).toContain(
      "EventDetailView.teamColorHexes(event, colorScheme: colorScheme)"
    );

    const team = read("Views/TeamDetailView.swift");
    expect(team.match(/TeamDetailTeamColour\.logoTileHex\([^)]*, colorScheme: colorScheme\)/g)).toHaveLength(2);
    expect(count(team, "TeamDetailTeamColour.logoTileHex(")).toBe(2);

    const ladder = read("Components/LadderCardView.swift");
    expect(ladder).toContain("LadderCardTeamColour.badgeHex(teamStoredHex, colorScheme: colorScheme)");
    expect(ladder).toContain("teamStoredHex: team.primaryColor,");
    expect(ladder).toContain("color: badgeColor");
    expect(ladder).toContain("Circle().fill(badgeColor)");
  });
});
