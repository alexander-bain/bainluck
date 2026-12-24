Every rule here is code (`scripts/resolve.py`). Nothing is decided by feel.

**Candidates.** A name pulled from a market is searched once with Wikidata's search API (`wbsearchentities`, English, all 10 results kept). A second, field-filtered full-text search (`list=search` with `haswbstatement:`) adds its top 5 in three cases only:
- the name is an option, a title subject (text before ":") or a title phrase in a sports market, and no exact hit from the first search has a sports word in its description. The filter is the sport (P641) for team sports and the occupation (P106) for golf, tennis, MMA, boxing and motor racing;
- a one-word name in a politics, geopolitics or entertainment market has no exact hit. The filter is politician, or actor, singer or musician;
- the name is an option or title subject in an entertainment market, and no exact hit describes a work from 2023 on or a person in entertainment. The filter is film, TV series, album, song or video game.

**Kind.** An item's kind comes from its P31 classes, walked up P279 to fixed root classes. Precedence: fictional (dropped), person (Q5), team, competition, event concept, creative work (film, TV, album, song, musical work, literary work, book, video game, franchise, work of art), core place (settlement, administrative area, country, region, electoral district), organisation, other place (building, venue, location). Items with no kind on this list are dropped, and so are classes (items with only P279).

**Field evidence** (computed per market; "contradicted" removes the candidate):
- *Sports:* a team whose sport (P641) is the market's sport (other sport: contradicted). A women's team (label or description says so) is contradicted unless the market is about women, and a men's team is contradicted when it is. A college team in a competitor slot is contradicted unless the title has a college marker (NCAA, college, CFB, CFP, bowl, conference…), so an NBA "next team" market's "Portland" is not the Portland Pilots. A person whose occupation (P106) or sport is the market's. In a competitor slot (an option, or the subject before a colon) other occupations are contradicted, and so is any person when the market's options are teams (the title says "team"); named elsewhere in the title, a coach, owner or performer is allowed without evidence. In a competitor slot, a place counts only if the title asks where or who hosts and is not about teams (otherwise contradicted), and an organisation or work is contradicted. So is a competition or event when it is an option; the subject before a colon may be the league itself ("Ligue 1: Champion's Points Margin").
- *Weather:* a city, region, administrative area or country only.
- *Politics, geopolitics, legal:* a person with a politics occupation; a party, government, agency or international organisation; a country, administrative area or electoral district. In a U.S. race, a political party whose country (P17) is not the United States is contradicted ("Democratic party" there is not Italy's). A U.S. race means a U.S. state or district code in the title, U.S. words, or "Democratic party" and "Republican party" both among the options. A state named by the state rule must be a U.S. state (Q35657).
- *Entertainment:* a person with an entertainment occupation; any creative work. In an awards market's nominee slot (an option, a quoted title, or the subject before a colon), only a person or a work counts. The work must be the award's kind: audiovisual for film and TV awards, an album, song or musical work for the Grammys, a video game for the Game Awards. Outside the Game Awards it must be first published within 8 years of the market's year. A work with no publication date (P577) gets no evidence there, so it can be at most unsure.
- *Economics, tech and the other business fields:* a business, public company or agency; a country or settlement.
- Anywhere, a team is contradicted outside sports; an event whose label carries a year more than one away from the market's year is another edition and is contradicted ("UEFA Euro 2008 qualifying" for a 2027 market).

**Choice.** Among candidates of a kept kind that the field does not contradict: an exact name match first (the item's English label or *any* English alias equals the market's name after the registry's `normalize_alias`, with dots also dropped so "U.S." = "US"), then not deceased or dissolved, then the highest score = ln(sitelinks + 1), plus 2 if there is field evidence, plus 3 for a creative work first published (P577) no more than 3 years before the market's year. The market's year is the year in its title, otherwise its resolution date's year. This is the year rule: an Oscars market's "The Odyssey" is the 2026 film, not Homer.

**Unresolved** when:
- no candidate survives;
- U0: a candidate that is not an exact match is linked only if it came from the field-filtered search ("Miami (FL)" → Miami Hurricanes); a prefix-only hit from the first search is never linked. A one-word name needs an exact match outright (except S6 below);
- U1: an exact match of a kind we do not keep has at least ten times the chosen item's sitelinks, unless the chosen item is an organisation, person or team with field evidence (the name's main sense is not ours: "Natural Gas", "Silver", "Solana"). With that evidence the link stands as unsure ("CAVA" in a restaurant-sales market is the company, not the wine);
- U1b: the name has 3 characters or fewer, and an exact match of a kind we do not keep has at least half the chosen item's sitelinks ("AI" is artificial intelligence, not Anguilla's code);
- U2: a one-word title phrase has no field evidence for the chosen item;
- or the name was never searched before the time bound.

**SURE** only if all of these hold. Otherwise the link is **UNSURE**, and the rules it failed are stored on it (`why_not_sure`).
- **S1** exact name match (as above).
- **S2** positive field evidence. Only a multi-word place name in a non-sports field may pass on kind alone. Evidence for a person, organisation or work outside sports can also come from the item's own description naming the field: "pickleball player", "politician", "musical group", "company" and the like.
- **S3** not deceased (P570) and not dissolved (P576). This includes dissolved states, so "Iran" is not Qajar Iran. A person whose description says born before 1916 counts as deceased even without a P570 ("Swinnerton Dyer (born 1741)").
- **S4** no rival: no other exact, active, uncontradicted candidate has a quarter or more of the chosen item's sitelinks. Two exceptions: an old creative work is no rival to a recent one under the year rule; and an exact match of a kind we do not keep counts as a rival under the same quarter test.
- **S5** a one-word name needs field evidence by fact, not by kind.
- **S6** a surname-only link (a one-word name matched to the field-filtered search's top person, whose label ends in that word) is never sure.
- **S7** there is enough on the page: an English description, or at least 3 sitelinks.
- **S8** a one-word team short name (the field-filtered search's top team, whose label starts with that word: "BYU" → BYU Cougars men's basketball) is never sure.

**Round 2 (Dec 9): the five fixes, and nothing else.**
- **A.** A place gives way to an event when the title writes the name with a year after it or after "during" ("rain during Coachella 2027"). Festivals (Q132241) and recurring events (Q15275719) count as events. A host *slot*, seed, berth or qualification place means a team, not a location (the hosting exception no longer fires on those words).
- **B.** "Conference" counts as a college marker only when the title names no pro league or pro conference (NBA, NHL, NFL, MLB, WNBA, MLS, Western/Eastern Conference, AFC, NFC…).
- **C.** A competition may be an option when the market asks which league ("which league", "League of Champion").
- **D.** A one-word name is exact only if its accents match too ("Vance" ≠ "Vancé"). In politics, a place with fewer than 20 sitelinks gives no field evidence.
- **E.** (S9) A team whose sport (P641) lists more than one sport, in a one-sport market, can be at most unsure.
