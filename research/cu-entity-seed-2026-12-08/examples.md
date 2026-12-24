# Examples rebuilt from the seed

Both cards below are built only from `entities_seed.jsonl.gz`, `market_entities.jsonl.gz` and the market list. Each fact carries its Wikidata property id.

## 1. Cincinnati possibilities

The city is [Cincinnati (Q43196)](https://www.wikidata.org/wiki/Q43196). An entity is tied to it only by a stored fact: its headquarters (P159), its birthplace (P19), being the city or a place in it (P131), or a current team (P54) headquartered there. Every market listed names the entity, by option or title.

**8 entities tie to Cincinnati; 35 market links in 5 fields.**

### football (29 market links)

| Entity | Tie (property) | Link | Market |
|---|---|---|---|
| Russell Wilson ([Q1149781](https://www.wikidata.org/wiki/Q1149781)) | born in Cincinnati (P19) | sure | 28143177: Russell Wilson: Retirement |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 61901540: Will the Cincinnati Bengals have more than 8.5 wins during the 2026 NFL season? |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 61901541: Will the Cincinnati Bengals have more than 9.5 wins during the 2026 NFL season? |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 61901542: Will the Cincinnati Bengals have more than 10.5 wins during the 2026 NFL season? |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 61901543: Will the Cincinnati Bengals have more than 11.5 wins during the 2026 NFL season? |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 70733309: Pro Football: 2026-27 Touchdowns Leader (Team) |
| Cincinnati Bengals ([Q223511](https://www.wikidata.org/wiki/Q223511)) | headquarters Cincinnati (P159) | sure | 74978748: Will Cincinnati Bengals finish the 2026-27 NFL regular season with the fewest total yards  |
| Joe Burrow ([Q56860229](https://www.wikidata.org/wiki/Q56860229)) | plays for Cincinnati Bengals (P54, team's P159) | sure | 40532: MVP Winner? |

…and 21 more in this field.


### entertainment (3 market links)

| Entity | Tie (property) | Link | Market |
|---|---|---|---|
| IShowSpeed ([Q114834007](https://www.wikidata.org/wiki/Q114834007)) | born in Cincinnati (P19) | sure | 108264: When will IShowSpeed reach 100 million Youtube subscribers? |
| IShowSpeed ([Q114834007](https://www.wikidata.org/wiki/Q114834007)) | born in Cincinnati (P19) | sure | 73203112: Game Awards: Content Creator of the Year |
| Steven Spielberg ([Q8877](https://www.wikidata.org/wiki/Q8877)) | born in Cincinnati (P19) | sure | 66123745: Will Steven Spielberg be nominated for Best Director at the 99th Academy Awards? |

### esports (1 market links)

| Entity | Tie (property) | Link | Market |
|---|---|---|---|
| Elly De La Cruz ([Q111112050](https://www.wikidata.org/wiki/Q111112050)) | plays for Cincinnati Reds (P54, team's P159) | unsure | 24014900: Will Elly De La Cruz be on the cover of MLB The Show 27? |

### politics (1 market links)

| Entity | Tie (property) | Link | Market |
|---|---|---|---|
| Vivek Ramaswamy ([Q27881473](https://www.wikidata.org/wiki/Q27881473)) | born in Cincinnati (P19) | sure | 58336040: Will Vivek Ramaswamy announce a presidential run before 2028? |

### economics (1 market links)

| Entity | Tie (property) | Link | Market |
|---|---|---|---|
| Kroger ([Q153417](https://www.wikidata.org/wiki/Q153417)) | headquarters Cincinnati (P159) | sure | 59164748: Kroger sales growth (excl. fuel) in fiscal 2026 |

## 2. The shortest nominee

Awards nights with open markets, soonest first. The date comes from Wikidata: P585 on the ceremony's own item, or, where that is missing, the previous edition's date plus one year (marked).

- 2026 The Game Awards (Q137363932): 2026-12-10 (P585), 23 open markets
- 84th Golden Globe Awards (Q141261211): 2027-01-11 (estimate: 83rd Golden Globe Awards (Q136916292) P585 2026-01-11 + 1 year), 22 open markets
- 69th Annual Grammy Awards (Q140254720): 2027-02-01 (estimate: 68th Annual Grammy Awards (Q134884409) P585 2026-02-01 + 1 year), 144 open markets
- 99th Academy Awards (Q85315082): 2027-03-14 (P585), 372 open markets

### 2026 The Game Awards, 2026-12-10

8 people are linked as options in its markets; 0 have a height on Wikidata (P2048).

No nominee on this night has a stored height, so it cannot answer the question; moving to the next night.

### 84th Golden Globe Awards, 2027-01-11

42 people are linked as options in its markets; 11 have a height on Wikidata (P2048).

**Shortest nominee with a stored height: Florence Pugh ([Q22277803](https://www.wikidata.org/wiki/Q22277803)), 162 cm (P2048).**

Per category: the nominees each market shows (its top three, favourite first), their stored heights, and whether the shortest of them is the market's favourite today.

| Market | Nominees shown (height, P2048) | Shortest | Favourite? |
|---|---|---|---|
| 70160314: Golden Globe Winner:  Best Actor in a Motion Picture – Musical or Come | John Malkovich (no height), Anthony Ippolito (178 cm), Tom Cruise (170 cm) | Tom Cruise | no |
| 70160304: Golden Globe Winner:  Best Actor in a Television Series – Musical or C | Matthew Rhys (no height), Jeremy Allen White (no height), Steve Martin (no height) | n/a (fewer than two heights) | |
| 70160306: Golden Globe Winner:  Best Supporting Actress in a Motion Picture | Penélope Cruz (168 cm), Anne Hathaway (173 cm), Tao Okamoto (176 cm) | Penélope Cruz | yes |
| 70160294: Golden Globe Winner:  Best Supporting Actress on TV | Kate O'Flynn (no height), Linda Cardellini (no height) | n/a (fewer than two heights) | |
| 70160297: Golden Globe Winner: Best Actor in a Limited Series | Christopher Abbott (no height), Oscar Isaac (no height), Jason Bateman (no height) | n/a (fewer than two heights) | |
| 70160311: Golden Globe Winner: Best Actor in a Motion Picture – Drama | Andrew Scott (no height), Matt Damon (178 cm), John Turturro (no height) | n/a (fewer than two heights) | |
| 70160301: Golden Globe Winner: Best Actor in a Television Series – Drama | Noah Wyle (no height), Gary Oldman (174 cm), Sterling K. Brown (no height) | n/a (fewer than two heights) | |
| 70160296: Golden Globe Winner: Best Actress in a Limited Series | Florence Pugh (162 cm), Sarah Pidgeon (no height), Sally Field (no height) | n/a (fewer than two heights) | |
| 70160310: Golden Globe Winner: Best Actress in a Motion Picture – Drama | Jeon Do-yeon (no height), Sandra Hüller (no height), Virginie Efira (175 cm) | n/a (fewer than two heights) | |
| 70160313: Golden Globe Winner: Best Actress in a Motion Picture – Musical or Com | Julianne Moore (no height), Inde Navarrette (no height), Olivia Wilde (no height) | n/a (fewer than two heights) | |
| 70160300: Golden Globe Winner: Best Actress in a Television Series – Drama | Keri Russell (no height), Emmy Rossum (no height), Zendaya (178 cm) | n/a (fewer than two heights) | |
| 70160303: Golden Globe Winner: Best Actress in a Television Series – Musical or  | Jean Smart (no height), Elle Fanning (175 cm) | n/a (fewer than two heights) | |
| 70160309: Golden Globe Winner: Best Director | Christopher Nolan (no height), Martin McDonagh (no height) | n/a (fewer than two heights) | |
| 70160307: Golden Globe Winner: Best Supporting Actor in a Motion Picture | Paul Giamatti (no height), Guitarricadelafuente (no height), Andrew Garfield (no height) | n/a (fewer than two heights) | |
| 70160295: Golden Globe Winner: Best Supporting Actor on TV | David Harbour (no height), Charles Melton (no height), Shawn Hatosy (no height) | n/a (fewer than two heights) | |

**The shortest shown nominee is the favourite in 1 of the 2 categories where at least two shown nominees have a stored height.**

Caveats: only the options the list route shows (its top three per market) are here, because the fetch stopped on an error before the detail reads (see REPORT.md); a missing height is a blank on Wikidata, not a guess; heights are as stored (P2048), unreferenced ones included.

