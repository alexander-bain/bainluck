# CU entity seed: research run, Dec 8 2026

**Pillar: MATCHING. Ship: B, "search finds any entity" (#13897).** A one-off research run: open markets → the people, teams, organisations, places and creative works they name → Wikidata items with a fixed list of public facts, or marked unresolved. Draft PR, not for merge. Nothing was written to production; no production database was read.

## The numbers

- **Open markets:** the list route reported **28,940**. The fetch stopped on an error after 106 of 153 pages (see *What stopped it*), so this run covers **20,020 markets (69.2% of the open roster)**.
- **Markets with at least one entity tied:** **17,875 of 20,020 (89.3%)**; with a *sure* link: 15,997 (79.9%). Against the whole roster of 28,940: 61.8%.
- **Entities linked to a Wikidata item:** **3,228** (2,321 with at least one sure link). By kind: person 1,458, team 517, organisation 427, place 368, creative_work 342, event_concept 60, competition 56.
- **Candidate names:** 10,246 distinct names pulled by code; 5,279 searched on Wikidata before the time bound; **6,962 unresolved** (5,040 of them never searched because of the bound). Unresolved rows are candidates, not confirmed entities: many are phrases like "Clean Sheets" that are not names at all.
- **Market-entity links:** 37,551 (33,113 sure).

## The check

300 links drawn at random from the distinct links (one link = one name, in one field, tied to one item; each shown with one random market that carries it): 200 sure and 100 unsure. Each was graded against the Wikidata item's own page, read fresh at grading time (`Special:EntityData`), never from the resolver's search or query caches. Link verdicts came from three graders, each a separate Claude agent and not a person, who saw only the market and the page, 100 rows each in shuffled order, without the sure/unsure label or the rule that made it, and were told to be strict. The draw's seed was 20261208; the drawn rows, the graders' verdict files and the page-based fact checks are in `check/round_1/`. Facts were checked by code against the same fresh page, following P131 up the page chain for city and state. Two bugs in that checking code were fixed before the numbers below: it read Wikidata's explicit "no end date" on a team stint as ended, and it compared year-only birth dates as full dates. A year-only birth date is now also stored as just the year. The links, the draw and the grades were not touched.

| | n | correct | wrong | unclear | precision (unclear = wrong) | precision (unclear dropped) | weighted by markets |
|---|---|---|---|---|---|---|---|
| **sure** | 200 | 194 | 6 | 0 | **97.0%** | 97.0% | 99.3% |
| unsure | 100 | 66 | 34 | 0 | **66.0%** | 66.0% | 50.4% |

**Target 95% on sure: met** (round 1 of 1).

**Fact precision.** *Against the page*: is each stored fact on the item's fresh page (all 300 sampled items). *On sure links*: the fact is on the page **and** the link was graded correct, over the 200 sure links only, which is what a reader of the sure seed would get.

| Fact | property | checked | correct vs page | on sure links (checked) |
|---|---|---|---|---|
| type | P31 | 504 | 99.8% | 97.1% (349) |
| occupation | P106 | 432 | 100.0% | 100.0% (301) |
| country | P17 / P27 | 276 | 100.0% | 96.9% (194) |
| educated_at | P69 | 235 | 100.0% | 100.0% (172) |
| date_of_birth | P569 | 134 | 100.0% | 100.0% (102) |
| birthplace | P19 | 129 | 100.0% | 100.0% (98) |
| birthplace_state | P19→P131 | 124 | 100.0% | 100.0% (93) |
| birthplace_city | P19→P131 | 123 | 100.0% | 100.0% (93) |
| headquarters | P159 | 75 | 100.0% | 97.9% (48) |
| main_cast | P161 | 61 | 100.0% | 100.0% (15) |
| headquarters_state | P159→P131 | 60 | 100.0% | 97.4% (38) |
| headquarters_city | P159→P131 | 59 | 100.0% | 97.3% (37) |
| height_cm | P2048 | 59 | 100.0% | 100.0% (44) |
| creators | P57/P50/P170/P86/P175/P58 | 58 | 100.0% | 100.0% (13) |
| league | P118 | 44 | 100.0% | 89.7% (29) |
| current_league | P54→P118 | 41 | 100.0% | 100.0% (30) |
| current_team | P54 | 36 | 100.0% | 100.0% (28) |
| in_state | P131 | 18 | 100.0% | 83.3% (12) |
| year | P577 | 13 | 100.0% | 100.0% (6) |

## Method

1. **Markets** (`api_fetch.py`). `GET /api/futures/browse?sort=soonest&limit=200`, the only list route in `backend/app/routes/futures.py` that pages through every open market (`GET /api/futures` stops at 500). One request at a time, at least 10.5 s apart (under 6 a minute). Pages were read from the last one backwards with a 10-row overlap, so a market that closes mid-sweep shifts rows into pages already read rather than past them. Every raw page is on disk. The route leaves out markets tied to a game (`event_id` set) and names with " vs ", and shows each market's top three options only.
2. **Candidate names, by code** (`extract.py`). Option names that look like names: not yes/no, numbers, dates, thresholds, buckets or placeholders, with party tags stripped and "A or B" split only when the whole option fails. From titles: the subject before a colon ("Steph Curry: Retirement"); U.S. state names and district codes, but only when not part of a longer name ("Kansas City", "Texas Instruments" and "Indiana Jones" are not states) and never in sports, where "Texas" is a team; common acronyms expanded (US, UK, EU, Fed, GOP, UCL…); and runs of capitalised words, minus question words, months, market words and generic acronyms (AI, IPO, CPI, CEO, MVP, QB…). One-word phrases in titles that name a district ("3rd Essex District") or are market words ("Qualifying", "Playoffs") are dropped, and a quoted title is taken whole ("The Odyssey", not "Odyssey"). Trailing "St." becomes "State" in sports. **No model was asked anything**: code found at least one candidate in all but 101 markets, and the bottleneck was Wikidata's one-request-a-second limit, not extraction.
3. **Resolution** (`resolve.py`, `wd.py`). Names were searched most-shared first, then names in markets with nothing tied yet. Requests went one at a time, at least 1.05 s apart start to start, so under one a second, with a descriptive User-Agent. Each response is cached by request hash. Kinds come from P31 walked up P279 with the query service; namesakes are chosen by the rule below.
4. **Facts** (`facts.py`). One query-service read per 60 items, for exactly the brief's list, with the property id on every value: type P31; country P17 (or P27 for people); birthplace P19, plus its city and state walked up P131; date of birth P569 with its precision; height P2048 in cm; educated at P69; current team P54 (no end date, latest start, national teams skipped) and its league P118; headquarters P159 with its city and state; occupation P106; and for a work its year P577, creators (P57, P50, P170, P86, P175, P58) and the first 8 cast members P161 in the page's own order. No health, religion, ethnicity, family or address property is queried.
5. **The check** (`grade.py`): described above. The draw is seeded and recorded; a missed target means tighten the rule and draw a fresh 300, never re-grade or edit a drawn sample.

## What the check found

**The 6 sure links graded wrong**, with the grader's note:

| Name in market | Linked to | Market | Grader's note |
|---|---|---|---|
| Portland | Portland Pilots men's basketball (Q7231997) | Western Conference #6 Seed | means the NBA's Portland Trail Blazers, not the college team |
| Scotland | Scotland (Q22) | UEFA Euro 2028: Reserved Host Slots | means the Scotland national football team, not the country |
| Coachella | Coachella (Q948219) | Will it rain during Coachella 2027? | means the Coachella music festival (held in Indio), not the city |
| La Liga | Liga Deportiva Alajuelense (Q1322654) | Champions League: League of Champion | means Spain's La Liga, not the Costa Rican club Alajuelense |
| Georgia Bulldogs | Georgia Bulldogs (Q2927996) | NCAAF Championship Winner | means the Georgia Bulldogs football team, not the whole UGA athletics program |
| Vance | Vancé (Q969094) | Will Rubio and Vance run for President? | means JD Vance, not a commune in Sarthe, France |

What they have in common, and the rule change each points to. **None of these was applied after the check**, so the numbers above describe exactly the shipped seed:
- a city or country where the market means a team or event: *Coachella* (the festival), *Scotland* (the host nation's team). Fix: an event or national team named in the title outranks the place; a host slot is a team.
- a college marker that is too broad: *Portland* in an NBA "Western Conference #6 Seed" market passed the college rule because "conference" counts as a college word. Fix: drop "conference" from the college markers when the title names a pro league or a pro conference.
- a nickname alias beating a league: *La Liga* resolved to Costa Rica's Alajuelense (nickname "La Liga"), because a league as an option was ruled out. Fix: allow a league as an option when the market asks which league.
- an accent-blind one-word match: *Vance* matched the French commune *Vancé*. Fix: a one-word name must match accents too, and a small place (under 20 sitelinks) is no evidence in politics.
- a multi-sport program for a one-sport market: *Georgia Bulldogs* (the athletics program, not the football team). Fix: a multi-sport club cannot be sure in a one-sport market.

**Unsure links graded wrong: 34 of 100.** The usual shapes: a city or region standing for a team ("New England: Stage of Elimination", "Tampa Bay"); a country for its national team; a market word read as a name ("Four", "Visual Media", "Class of Heisman", "JST" the time zone); a product or venue sharing a person's or place's name (Nvidia's *Vera Rubin*, *O'Hare* the airport); and the one Wikidata gap (Nolan's *The Odyssey* has no English label, so only The Asylum's same-titled 2026 film can be found). That is what unsure is for: it goes to the confirm-once queue (#13904), not into the tables.

## The rule that marks a link sure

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


## The 30 worst namesake cases

A namesake case is a decision where two or more Wikidata items carry the market's name exactly and are of a kind we keep. Ranked by markets affected × how close the strongest rival is in sitelinks; any the check graded wrong come first.

| # | Name | Field | Markets | Chosen | Status | Rivals and why they lost |
|---|---|---|---|---|---|---|
| 1 | portland | basketball | 3 | Portland Pilots men's basketball (Q7231997, college basketball team of the University of Portland) **graded wrong** | sure | Q6106 Portland (seat of Multnomah County, and largest ci; 141 sl): field says no<br>Q49201 Portland (seat of Cumberland County, and largest c; 100 sl): field says no |
| 2 | la liga | soccer | 1 | Liga Deportiva Alajuelense (Q1322654, Costa Rican sports club) **graded wrong** | sure | Q324867 La Liga (men's top professional football division; 107 sl): field says no<br>Q16086950 La Liga (comunidad in Caguas, Puerto Rico; 3 sl): field says no |
| 3 | coachella | weather | 1 | Coachella (Q948219, city in Riverside County, California, United States) **graded wrong** | sure | Q889872 Coachella Valley Music and Arts Festival (annual music and arts festival held in A; 46 sl): field says no<br>Q16542723 Coachella (video album; 1 sl): field says no |
| 4 | vance | politics | 2 | Vancé (Q969094, commune in Sarthe, France) **graded wrong** | sure | Q2363542 Vance (section of Étalle, Belgium; 5 sl): fewer sitelinks/no field evidence |
| 5 | scotland | soccer | 1 | Scotland (Q22, country in north-west Europe, part of the United Kingdom) **graded wrong** | sure | Q230791 Kingdom of Scotland (historic sovereign kingdom on the Britis; 75 sl): dissolved/deceased<br>Q22669063 Robert W. Scotland (British botanist; 1 sl): field says no |
| 6 | democratic party | politics | 5886 | Democratic Party (Q29552, American political party) | sure | Q47729 Democratic Party (Italian social-democratic political part; 60 sl): field says no<br>Q42186 Democratic-Republican Party (American political party (1792–1834); 46 sl): dissolved/deceased |
| 7 | republican party | politics | 5885 | Republican Party (Q29468, American political party) | sure | Q42186 Democratic-Republican Party (American political party (1792–1834); 46 sl): dissolved/deceased<br>Q750962 Republic (political party in the Faroe Islands; 24 sl): field says no |
| 8 | georgia | politics | 262 | Georgia (Q1428, state of the United States of America) | sure | Q230 Georgia (country in the Caucasus region of Europe; 351 sl): field says no<br>Q761534 University of Georgia (public university located in Athens, Geo; 38 sl): field says no |
| 9 | new york | politics | 249 | New York (Q1384, state of the United States of America) | sure | Q60 New York City (most populous city in the United States; 326 sl): field says no |
| 10 | nfl | football | 1885 | National Football League (Q1215884, professional American football league) | sure | Q2430783 National Football League (annual Gaelic football competition betwe; 6 sl): fewer sitelinks/no field evidence<br>Q6953707 NFL (video game series; 2 sl): field says no |
| 11 | missouri | politics | 203 | Missouri (Q1581, state of the United States of America) | sure | Q5419 Missouri River (major river in central United States; 109 sl): field says no |
| 12 | michigan | politics | 127 | Michigan (Q1166, state of the United States of America) | sure | Q1169 Lake Michigan (one of the Great Lakes of North America; 107 sl): field says no<br>Q230492 University of Michigan (public research university in Ann Arbor,; 86 sl): field says no |
| 13 | north carolina | politics | 206 | North Carolina (Q1454, state of the United States of America) | sure | Q192334 University of North Carolina at Chapel Hill (public research university in Chapel Hil; 60 sl): field says no<br>Q2334526 Province of North Carolina (former British province in North America; 15 sl): field says no |
| 14 | eurovision | entertainment | 44 | Eurovision (Q594073, television network that is part of the European Broadcasting) | unsure | Q276 Eurovision Song Contest (annual song competition held among the m; 143 sl): fewer sitelinks/no field evidence |
| 15 | indiana | politics | 147 | Indiana (Q1415, state of the United States of America) | sure | Q1079140 Indiana University Bloomington (public research university located in Bl; 68 sl): field says no<br>Q1184769 Indiana (municipality and county seat of Indiana ; 41 sl): field says no |
| 16 | texas | politics | 212 | Texas (Q1439, state of the United States of America) | sure | Q49213 University of Texas at Austin (public university in Austin, Texas, USA; 54 sl): field says no<br>Q916484 Texas (Scottish musical group; alternative rock; 35 sl): field says no |
| 17 | the odyssey | entertainment | 37 | The Odyssey (Q142184621, ) **graded wrong** | unsure | Q35160 Odyssey (epic poem attributed to Homer; 160 sl): field says no<br>Q697203 The Odyssey (1997 television miniseries directed by A; 22 sl): field says no |
| 18 | montana | politics | 140 | Montana (Q1212, state of the United States of America) | sure | Q220121 Montana (city in Montana municipality, Montana ob; 57 sl): field says no<br>Q2302336 University of Montana (public research university located in Mi; 26 sl): field says no |
| 19 | florida | politics | 177 | Florida (Q812, state of the United States of America) | sure | Q501758 University of Florida (public research university in Gainesvill; 54 sl): field says no<br>Q842472 Florida (city in Florida Department, Uruguay; 47 sl): field says no |
| 20 | maine | politics | 194 | Maine (Q724, state of the United States of America) | sure | Q732738 Maine (province in France; 39 sl): field says no<br>Q1307345 University of Maine (public research university in Orono, Mai; 30 sl): field says no |
| 21 | wisconsin | politics | 133 | Wisconsin (Q1537, state of the United States of America) | sure | Q838330 University of Wisconsin–Madison (public research university in Madison, W; 59 sl): field says no<br>Q3098117 Wisconsin Badgers (intercollegiate sports teams of the Univ; 9 sl): field says no |
| 22 | louisiana | politics | 157 | Louisiana (Q1588, state of the United States of America) | sure | Q658054 Louisiana (district of New France; 47 sl): field says no<br>Q773345 Louisiana (city in Pike County, Missouri, United St; 35 sl): field says no |
| 23 | kansas | politics | 178 | Kansas (Q1558, state of the United States of America) | sure | Q204328 Kansas (American rock band; 38 sl): field says no |
| 24 | washington | politics | 151 | Washington (Q1223, state of the United States of America) | sure | Q777403 Washington University in St. Louis (private research university in St. Louis; 43 sl): field says no<br>Q1026008 Washington (city in Beaufort County, North Carolina,; 41 sl): field says no |
| 25 | bundesliga | soccer | 46 | Bundesliga (Q82595, German men's association football top league) | unsure | Q219592 Bundesliga (national league club competition in Aust; 52 sl): fewer sitelinks/no field evidence<br>Q564417 Bundesliga (table tennis) (Highest level league of table tennis in ; 9 sl): fewer sitelinks/no field evidence |
| 26 | new mexico | politics | 120 | New Mexico (Q1522, state of the United States of America) | sure | Q178652 Mexico (city in and county seat of Audrain Count; 43 sl): field says no<br>Q1190812 University of New Mexico (public research university in Albuquerqu; 29 sl): field says no |
| 27 | oklahoma | politics | 138 | Oklahoma (Q1649, state of the United States of America) | sure | Q640652 University of Oklahoma (public research university in Norman, Ok; 37 sl): field says no<br>Q1364648 Oklahoma! (1943 musical; first musical written by t; 26 sl): field says no |
| 28 | meta | tech | 26 | Meta (Q238629, department of Colombia) | unsure | Q72265 Meta (Italian comune in Campania; 56 sl): fewer sitelinks/no field evidence<br>Q15813961 Meta (journal; 0 sl): fewer sitelinks/no field evidence |
| 29 | utah | politics | 108 | Utah (Q829, state of the United States of America) | sure | Q168515 University of Utah (public coeducational space-grant researc; 47 sl): field says no<br>Q116026373 Utah (; 0 sl): field says no |
| 30 | hawaii | politics | 73 | Hawaii (Q782, state of the United States of America) | sure | Q68740 Hawaii (largest of the Hawaiian islands; 81 sl): field says no<br>Q156418 Kingdom of Hawaiʻi (historical kingdom in the Hawaiian Islan; 55 sl): field says no |

## How long it took

- Started Tue Dec 08 06:03 PM PT; finished Wed Dec 09 12:48 AM PT: **6 h 45 min on the clock, 4 h 36 min of active time**. The Mac slept with its lid shut from 6:44 PM to 8:53 PM PT (2 h 08 min, from `pmset -g log`), so active time is the clock minus that gap. The brief's six-hour bound was counted on active time.
- Bain Luck public API: 107 requests (one failed), one at a time, at least 10.5 s apart.
- Wikidata: 8,305 requests, at least 1.05 s apart start to start, 11 retried once after a connection reset. That covers the search API, full-text search, query service and, for the check, fresh page reads.
- The name search was stopped at 12:25 AM PT by a timer, to leave time for the check (see below).

## What stopped it, and what is missing

1. **The market fetch stopped on its first error, as the brief says to.** `2026-12-08T21:58:20-0800 STOPPED: URLError: <urlopen error [Errno 54] Connection reset by peer> for https://api.bainluck.com/api/futures/browse?sort=soonest&limit=200&offset=8930` That was the 106th of the reverse sweep's 152 pages. Wikidata reset the same way within the same minute, so it was most likely the Mac's network, not our API, but the rule is stop on any error, so the fetch was not retried and no other request was made to our API after it. **Covered:** offsets 0–199 and 9,120–28,940 of the soonest-first order, 20,020 markets. **Never fetched:** offsets 200–8,929, the roughly 8,900 markets that close soonest after the first 200. To resume, run `python3 scripts/api_fetch.py browse` again: pages already on disk are skipped, so it costs only the 47 missing pages and the final re-read of the first page.
2. **The list route shows only each market's top three options.** 4,741 fetched markets hide 64,306 option names below their third. The plan was one detail read each for the award, championship and candidate fields; the fetch stop ruled that out. So an award's or a championship's full field is in the seed only where it shows in some title or top three.
3. **Markets tied to a game** (`event_id` set) and names with " vs " are not on the list route at all, so game markets are not in this seed.
4. **The name search stopped before every name was searched** (12:25 AM PT, to keep time for the check). Names were taken most-shared first, then names in markets with nothing tied, so the unsearched remainder is mostly names in single markets that already have an entity. Each such name is in `entities_seed.jsonl.gz` as unresolved, "not searched before the run's time bound".
5. **No model was asked anything.** Code found a candidate name in all but 101 markets; the limit was Wikidata's request rate, not extraction.

## Files

- `entities_seed.jsonl.gz`: one row per linked Wikidata item (kind, label, link confidence, the names markets use, facts with property ids), then one row per unresolved candidate name with its reason.
- `market_entities.jsonl.gz`: one row per market and linked item, with the rule(s) that pulled the name (`option`, `title_span`, `title_colon`, `title_quoted`, `title_state`, `title_acronym`, `option_split`), sure or unsure, and the rules a non-sure link failed.
- `sample_300.csv`: the graded draw (one round was needed); `check/round_1/` holds its raw pieces.
- `markets.jsonl.gz`: the 20,020 fetched markets with the options the list route showed.
- `examples.md`, `how_to_load.md`.
- `scripts/`: the code that produced all of it (stdlib Python; Wikidata responses cached on disk by request hash).
