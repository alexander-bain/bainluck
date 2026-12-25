# Plan C: our own entities for names with no public id (draft for the owner, Dec 24)

**PILLAR:** MATCHING. **SHIP:** search finds any entity (#13897, #13903): type a contestant,
a golfer in a field or a new album and get every market that names them, as one thing.
Draft only. Nothing here is built, stored or run. New stored data, a migration and any
model step are the owner's line.

## 1. What the look-ups taught us (practice set, 203 names the look-up left without an item)

| What the look-up saw | Names | Examples |
|---|---|---|
| No candidate at all | 102 | The Voice contestants, club professionals in a golf field, "Norf Side" |
| Candidates, and the market's list says what kind to expect | 32 | "Viktor Hovland" (one exact golfer, not picked), "Ink" (a 2015 game; the nominee is a 2026 film) |
| Candidates, nothing to judge them by | 69 | "Georgia Tech", "Trump", "Oscars 2027" |

Two corrections to what was said before. First, "no item" does not mean the public source
lacks the name: about half had candidates the resolver would not pick, well-known names among
them. Second, picking by kind alone is unsafe. Of 7 names with exactly one exact candidate of
the kind their list expects, 3 are right (golfers) and 4 are old namesakes: a 2012 album for a
2027 nominee, a football player in a golf field. This is the George Russell trap, and new
releases walk into it most.

So a provisional entity is not "a thing the public source lacks". It is **a thing we have
no public id for yet**, and the design has to be safe whichever reason applies.

**Ruled Dec 24:** a list with no known member is typed by code first, then by one bounded
model call for the list, its cost posted first. The 98% bar is cleared by an independent
lane's check of a sample. A duo or band is one entity.

## 2. The order of evidence for a name with no id

1. **Is it a name?** The queue filter's rules (already written). A title piece or a market
   word never becomes an entity.
2. **Is there a candidate that fits narrowly?** Not kind, but the list's own trade and time:
   a golfer in a golf field; a work released inside the award's window, by the artist the
   option names. Exactly one such exact candidate: link it, by code. This would have tied
   Hovland and refused "Ink".
3. **Several candidates fit, or one says too little about itself to rule out:** the model
   picks or abstains (the issue's step 2), shown the candidates. It may answer "none of
   these", which sends the name to step 4.
4. **No candidate, only namesakes of another trade or time, or "none of these": mint**, if
   the list can be typed (section 3). Otherwise it waits for a person.

The dry run sharpened this (see `mint_dry_run/`). A candidate also fits when it is the one
item of the list's trade whose fuller name holds the option's ("Twente" and FC Twente). A work
must also be of the list's medium: a film award is not won by a video game of the same title.
And when every candidate the look-up saw is provably of another trade or time, they are not
candidates at all.

## 3. Typing the list, not the name

One decision per option list covers every unknown name in it.

- **A list with known members types itself.** When at least 5 options are tied and 80% are
  one kind, the rest are that kind. Tested on the export by hiding each tied option and asking
  the rest of its list: **23,700 right of 23,799 (99.58%)**. The misses are mixed lists
  (performers where some are bands; nominees where some are films), so an award list is typed
  by its category header ("Best Actor": people; "Best Picture": works) and not by majority.
- **A list with no known member** (a show's contestants) cannot type itself. In order: a
  title pattern by code (a show the catalog knows, plus a season or a placing); else **one
  model question for the whole list**, answered from a fixed set of kinds or "not sure"; else
  a person confirms the list once. Lists are far fewer than names.
- On the export: of 16,616 distinct name-and-field pairs with no item, 5,428 sit in a list
  that types itself strongly, 3,679 weakly, 4,671 in a list with no evidence, 2,838 only in a
  title. Title-only names are never minted by code.

## 4. What makes two mentions the same entity

Key: **kind + scope + normalised name.** Never the name alone.

| Class | Kind | Scope | So that |
|---|---|---|---|
| Tournament entrants | person | the sport (golf, tennis, MMA) | a golfer is one person across every field; a golfer and a singer of one name stay two |
| Show contestants | person; a duo or band is one organisation | the show and season | the same contestant in "Winner", "2nd Place" and "Top 4" is one; the next season's namesake is another |
| New releases | creative work | the medium (film, recording, series, game); the year and the maker are kept as facts | a film up for awards at three ceremonies is one film; an old album of the same title is in the public source and was ruled out before minting; two new works of one title are flagged when their years or makers differ |

This is the registry's existing rule made general: it already mints golfers and drivers under
`person:<sport>:<name>` and merges copies only inside one sport family. Ruling 048's shape
holds: a claim with no id **creates**, with where it came from, and only an anchor joins two
entities later. A person's answer always wins.

## 5. Groups

Every minted entity records the list it came from, and that list is the group: "PGA
Championship field", "The Voice, season 30: contestants", "Grammys 2027: Best Rap Song
nominees". A group is the list's market family plus the role its options play. Nothing shows
it to a reader in this plan; it is what a collection page could later stand on.

## 6. Life of a provisional entity

- **Born** with: kind, scope, name as written, the markets and list it came from, how the
  list was typed (itself, pattern, model, person), and a mark that it has no public id.
- **Looked up again** when it reaches five markets, and in a periodic sweep: new releases and
  rising players gain a public page within weeks.
- **Promoted** when a candidate passes the narrow fit: the public id is attached to the same
  entity. Its own id, names and market links do not change.
- **Joined** to another entity only by a shared public id or by a person. Names move first,
  then the empty copy goes, as the registry's merge already does.
- **Kept** after its markets settle. Settled means settled: the entity stays as the record.
- **Guards.** No surname-only name for a provisional entity outside sport fields. The
  must-not list applies (first entry: George Russell). No facts are shown, since we hold none.

## 7. Before anything is stored: an offline dry run

`mint_dry_run` on the practice set and the export (never the sealed set): type each list,
apply the order of evidence, and write the would-be entities and groups with the reason for
each. Then a second person grades a sample:

- of the entities minted, the share that are one real thing of the stated kind (bar: 98%, the
  issue's own);
- of the names linked by the narrow fit, the share that are right;
- pairs wrongly joined, and one thing minted twice.

The sealed set gives the final number, measured by someone other than the author.

## 8. Steps

1. Dry run and its graded sample (research branch; no owner line needed).
2. The narrow-fit link by code, in the linker (research branch).
3. Store provisional entities through the registry's existing seed, generalised from its
   two-sport list to any typed list. **Owner's line:** new stored data; kinds beyond the
   registry's four ride #13756's registry change and its migration.
4. Search reads them: the ship.
5. The re-look-up sweep.

## 9. For the owner to rule

1. **Typing a list with no known member.** A: code patterns only. B: code, then one model
   question per list, its cost posted first (recommended). C: a person confirms each list.
2. **When a provisional entity may appear in search.** A: as soon as it is minted from a
   list that types itself. B: only after the graded sample clears 98% (recommended).
3. **Duos and bands.** A: one entity for the act (recommended). B: one per member.
