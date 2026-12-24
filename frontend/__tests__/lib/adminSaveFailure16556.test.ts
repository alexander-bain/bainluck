/** A save may be called failed only when the server refused it (#16556, found on the invite switch). */
import fs from "node:fs";
import path from "node:path";

import { AdminApiError, isAdminRefusal } from "@/lib/adminFetch";
import { saveFailure } from "@/lib/adminHealthStatus";

const UNCLEAR = "No clear answer from the server, so this may have gone through. Reload the page to see.";

it.each([400, 401, 403, 404, 409, 422, 429])("%s is the server refusing, so nothing was saved", (status) => {
  const err = new AdminApiError(status, "no");
  expect(isAdminRefusal(err)).toBe(true);
  expect(saveFailure("Not saved.", err)).toMatch(/^Not saved\. ./);
});

it.each([
  ["a dropped connection", new TypeError("Failed to fetch")],
  ["an answer cut off half way", new SyntaxError("Unexpected end of JSON input")],
  ["a gateway that stopped waiting", new AdminApiError(408, "Request Timeout")],
  ["a server error", new AdminApiError(500, "Internal Server Error")],
  ["a gateway's own page", new AdminApiError(503, "<html>Application error</html>")],
  ["no error at all", undefined],
])("%s says nothing about the save", (_how, err) => {
  expect(isAdminRefusal(err)).toBe(false);
  expect(saveFailure("Not saved.", err)).toBe(UNCLEAR);
});

it("no admin screen words this for itself", () => {
  const root = path.join(__dirname, "../..");
  const files = ["app/admin", "components/admin"].flatMap((dir) =>
    fs
      .readdirSync(path.join(root, dir), { recursive: true, encoding: "utf8" })
      .filter((f) => /\.tsx?$/.test(f))
      .map((f) => path.join(dir, f)),
  );
  expect(files.length).toBeGreaterThan(40);
  const claims = [...files, "lib/destructiveToken.ts"].filter((f) =>
    // `Not saved. ${adminErrorSummary(err)}`, `Nothing changed. ${err.message}`, `It was not linked. ${…}`
    /`(?:Not |Nothing |[^`$]*\b(?:was|were) not )[^`]*\$\{[^}]*\b(?:err|e|error)\b/.test(fs.readFileSync(path.join(root, f), "utf8")),
  );
  expect(claims).toEqual([]);
});
