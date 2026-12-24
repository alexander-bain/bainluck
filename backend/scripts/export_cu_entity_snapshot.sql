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
