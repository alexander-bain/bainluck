# Job 19 · Development disagreements and the next archive read

I replayed the four Job 16 comparisons on the 50 saved profiles, then checked every disagreement against the writer's retained input, the frozen development market, and the field's rubric. The score rows below describe the observed disagreements. They are seven saved-profile errors, fourteen reference errors, and seven open definitions.

The rev10 profiles were written on November 27. Their input archive was exported November 25 at 04:59 UTC. Eleven disputed markets settled after that export and before the development draw. All eleven retained their older outcome inputs in the rev10 replay. The time on the writer output is the replay time. Where a reference is marked wrong for liveness, the development snapshot itself is valid for its own date.

| Field | Case ID | Verdict | Why |
| --- | ---: | --- | --- |
| Junk flags | 52755572 | Saved profile wrong | Its input shows multiple above-threshold cuts on the same shipment total. |
| Junk flags | 59699683 | Saved profile wrong | Its input shows category cutoffs on a single storm intensity scale. |
| Junk flags | 60768883 | Saved profile wrong | Its input contains increasing vote-share thresholds on the same measure. |
| Junk flags | 62178322 | Reference wrong | The structural parser merges upward and downward price cuts after discarding the comparison direction. |
| Junk flags | 63115854 | Saved profile wrong | Its input shows successive above-threshold cuts with one percentage unit and measurement window. |
| Junk flags | 65527711 | Saved profile wrong | Its two inputs differ only by the deadline date. |
| Liveness | 70202961 | Reference wrong | The replay used the older competitive inputs. Settlement was after their export. |
| Liveness | 71014802 | Reference wrong | The replay confirms no price. The draw later records a competitive price on the still-open market. |
| Liveness | 71954246 | Reference wrong | The captured inputs show competing outcomes before the market settled. |
| Liveness | 72070182 | Reference wrong | The archived active spread predates settlement in the development snapshot. |
| Liveness | 72070903 | Reference wrong | Both prices in the input were live before the subsequent settlement. |
| Liveness | 72180198 | Reference wrong | The earlier near-certain price supported dead. The market settled after the input export. |
| Liveness | 72185876 | Reference wrong | The near-even input was retained. The recorded settlement comes later. |
| Liveness | 72233783 | Reference wrong | The retained active total was captured before the settlement. |
| Liveness | 72243339 | Reference wrong | The original competitive over and under precede settlement. |
| Liveness | 72296557 | Reference wrong | The early price supports extreme. The resolved reference belongs to the later snapshot. |
| Liveness | 72319361 | Reference wrong | The retained first-half market still showed active prices before settlement. |
| Liveness | 72319599 | Reference wrong | The competitive pre-settlement prices agree with active. |
| Liveness | 72338972 | Reference wrong | The older near-even-side price is 28%. The development snapshot has moved to 3.5% on that side. |
| Frame | 61789809 | Definition leaves it open | The measure, threshold, comparison and unit agree. The rubric does not say whether a named regular season maps to annual or an unspecified window. |
| Entities | 52755572 | Saved profile wrong | The named automaker is the subject of the measured shipments and the writer returned no named subject. |
| Entities | 61352940 | Definition leaves it open | The player matches. Whether the league in the season qualifier must also appear is unspecified. |
| Entities | 61380597 | Saved profile wrong | The team matches its registered alias. The writer missed the named tournament whose stage is the outcome. |
| Entities | 61495265 | Definition leaves it open | The person matches. The reference also requires the league named as competition context. |
| Entities | 61789809 | Definition leaves it open | The person matches. The rubric leaves the treatment of the league in a season qualifier open. |
| Entities | 68042632 | Definition leaves it open | The country fixes the population being measured. The entity rule does not expressly require country scopes. |
| Entities | 68980425 | Definition leaves it open | The seed requires the state that identifies the primary. The writer names candidates and the rule leaves the treatment of place scope open. |
| Entities | 70149579 | Definition leaves it open | The only seed name is the election jurisdiction. The place requirement expressly covers legislative districts, leaving this scope unspecified. |

## What the current exam can grade

The Checker's five normal label fields, two limited comparators and ten fields awaiting a key describe the current sealed export. Job 16 counted evidence obtainable for a development subset. Its eleven fields include two partial structural checks, four matched-time liveness references, and one recurrence reference without a saved profile. The ten overlapping fields are coverage, with the limitations below, rather than ten validated accuracy measures. [Checker's field table](https://github.com/alexander-bain/bainluck/issues/13898#issuecomment-7607399689)

| Field | Which claim holds and why |
| --- | --- |
| Topic | The current key has no path. Linked sport, named election office and the daily high-temperature form supply 40 partial development references. |
| Subtopic | The current key has no path. The league registry and explicit election offices supply 34 development references. The open vocabulary still needs a key for other cases. |
| Geography | The normal human key is available. The 20 archive-derived league and district references help on that slice. |
| Temporal class | The current key has no path. Explicit deadlines, fixture or election evidence and a daily measurement supply 53 development references. |
| Event date | The normal human key is available. The 21 development references used trusted schedules or the election calendar. All 15 schedule-derived days also matched the Eastern date used by the label guide on these rows. |
| Recurrence | The current key has no path. The one daily-high reference has no saved profile to compare. |
| Stakes | The owner key is the accuracy reference. The seven district cases compare against a fixed rubric value. |
| Breadth | The owner key is the accuracy reference. The seven district cases compare against a fixed rubric value. |
| Oddity | Both find no archived answer. |
| Arc | Both find no archived answer. |
| Junk flags | The Checker's limited-comparator description holds. Frozen options supply structural evidence on 200 rows. The mixed-direction case shows why reusing the producer's detector needs independent checking. |
| Liveness | The current key has no input. The writer's definition is a snapshot category computed from status and the closest-to-even price. Matching-time evidence can supply that reference. The four confirmed no-price checks qualify. The 13 disagreements demonstrate why the cross-date rate cannot grade that field. |
| Subject ref | Both lack a canonical ID key. The seed's 21 plausible title IDs help a grader find candidates. The archive lacks a crosswalk to the writer's legacy IDs. |
| Frame | The Checker's limited-comparator description holds. The three literal examples, two with saved profiles, do not establish a rule for the season horizon. |
| Series key | Both require an independent recurring-family key. |
| Story key | Both require an independent story-membership key. |
| Entities | The Checker's human names path supplies the accuracy key. Job 16 has no independently checked title sets and its 10/18 compares with provisional seed names. The audit found two genuine omissions and six cases with unclear entity scope. |

## Exact development export for the owner's approval after 1.1

The 150 IDs are the non-pilot rows of the hash-verified development snapshot, SHA-256 `31495cc0e36de1705bc8bc093336f67db794fb29a5e35322d9abc426a56cec6b`. The statement returns one row per requested ID, even if the market or an actual CU v2 profile is missing. It preserves the profile's writer revision and timestamp inside the object and reads the separate story key. These rows would be the current saved versions when exported. They may differ in age from the 50-profile pilot.

The exact statement returned 150 rows on the disposable local copy, which held 99 of the markets and zero saved profiles. A local fixture returned the numeric v2 profile and story key and left v1, a string schema version, empty metadata, and absent markets without a profile. The production request waits for the owner.

```sql
BEGIN TRANSACTION READ ONLY;
WITH requested(market_id) AS (
    SELECT unnest(ARRAY[
        5, 231, 232, 412, 53673, 53674, 108237, 108239, 108254, 108273,
        108494, 109287, 109403, 109407, 109484, 113358, 114173, 114285, 131259, 5455924,
        6173044, 6949704, 12572082, 13791886, 16754823, 19531201, 20566631, 27467317, 27558448, 31266899,
        52755535, 52755801, 56762760, 56862751, 56916361, 57017758, 57368169, 58015855, 58492234, 58492236,
        58495125, 58495138, 59001887, 59097798, 59164650, 59172754, 59236212, 59566030, 60087187, 60473222,
        60505521, 60516806, 60527872, 60607595, 60607659, 60627565, 60629708, 60634618, 60634622, 60709228,
        60710686, 60775183, 61053353, 61329157, 61373118, 61373121, 61373122, 61384719, 61384775, 61461528,
        61871786, 62368092, 62368093, 62368095, 63104780, 63119268, 63119270, 63119277, 63119278, 63263361,
        63416414, 63617277, 63617285, 63695720, 63695724, 65059801, 65527502, 65578982, 66191813, 67356149,
        67706231, 67804406, 67804421, 67903133, 68229431, 68349783, 68472373, 68610407, 68806126, 68971481,
        69212490, 69431716, 69851819, 69903978, 69904010, 69960984, 69998064, 70088849, 70150472, 70160161,
        70160372, 70170781, 70208633, 70239540, 70374921, 70400892, 70534887, 70732772, 70732877, 70732946,
        70733064, 70733228, 70780669, 70780861, 70833937, 71070824, 71190409, 71196163, 71397282, 71517497,
        71558648, 71609185, 71828814, 71878451, 71977005, 71994095, 72067050, 72286840, 72300882, 72462048,
        72495065, 72559511, 72750492, 72769867, 72770923, 72780993, 72782388, 72790315, 72839030, 72839062
    ]::integer[])
)
SELECT
    r.market_id,
    m.id IS NOT NULL AS market_found,
    CASE WHEN jsonb_typeof(m.market_metadata -> 'discover_llm') = 'object'
              AND m.market_metadata #> '{discover_llm,schema_version}' = '2'::jsonb
         THEN m.market_metadata -> 'discover_llm'
    END AS saved_profile,
    m.story_key AS saved_story_key
FROM requested AS r
LEFT JOIN futures_markets AS m ON m.id = r.market_id
ORDER BY r.market_id;
COMMIT;
```

## Job 8 entity snapshot read

This is the same five-column register read from Job 8. The local check returned 3,407 fixture entities with the expected column names.

```sql
-- Export these five fields into the loader's JSON registry snapshot.
SELECT
    e.id,
    e.kind,
    e.sport_key AS sport,
    e.canonical_name AS name,
    COALESCE(
        json_agg(DISTINCT a.alias ORDER BY a.alias)
            FILTER (WHERE a.alias IS NOT NULL),
        '[]'::json
    ) AS aliases
FROM entities AS e
LEFT JOIN entity_aliases AS a ON a.entity_id = e.id
GROUP BY e.id, e.kind, e.sport_key, e.canonical_name
ORDER BY e.id;
```
