import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import TeamNameLink from "@/components/TeamNameLink";

it("uses the same verified tour player page across tournaments", () => {
  for (const sportKey of ["tennis_atp_brussels", "tennis_atp_indian_wells"]) {
    const html = renderToStaticMarkup(
      <TeamNameLink name="Fils" sportKey={sportKey} teamSlug="atp-player-101" />
    );
    expect(html).toContain('href="/sport/tennis/atp/team/atp-player-101"');
    expect(html).toContain(">Fils<");
  }
});

it("leaves an unverified name or a doubles pair as text", () => {
  for (const teamSlug of [null, "fils", "doubles-team", "atp-player-0"]) {
    const html = renderToStaticMarkup(
      <TeamNameLink name="Fils" sportKey="tennis_atp" teamSlug={teamSlug} />
    );
    expect(html).toBe("<span>Fils</span>");
  }
});
