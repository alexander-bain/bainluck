/**
 * #1206: the nightly check takes the server's list as what the app shows while typing.
 * That is right only as long as the app draws the list as it comes, collections left out.
 */
import { existsSync, readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../../ios/Bain Luck/Bain Luck");
const MODEL = join(APP, "ViewModels/SearchViewModel.swift");
const VIEW = join(APP, "Views/SearchView.swift");
const ANSWER = join(APP, "Models/SearchModels.swift");

const d = [MODEL, VIEW, ANSWER].every((file) => existsSync(file)) ? describe : describe.skip;

d("the app's search list while typing (#1206)", () => {
  it("is the server's list, in the server's order", () => {
    const model = readFileSync(MODEL, "utf8");
    const filled = model.match(/^\s*(?:self\.)?suggestions = .*$/gm)?.map((line) => line.trim());
    expect(new Set(filled)).toEqual(
      new Set(["suggestions = []", "suggestions = response.suggestions", "self.suggestions = suggestions"]),
    );
    expect(readFileSync(VIEW, "utf8")).toContain("ForEach(viewModel.suggestions) { suggestion in");
  });

  it("does not know the collections that the website puts in front", () => {
    const answer = readFileSync(ANSWER, "utf8").match(/struct TypeaheadResponse: [^{]*\{([^}]*)\}/)?.[1] ?? "";
    expect(answer).toContain("let suggestions: [TypeaheadSuggestion]");
    expect(answer).not.toMatch(/collections/i);
  });
});
