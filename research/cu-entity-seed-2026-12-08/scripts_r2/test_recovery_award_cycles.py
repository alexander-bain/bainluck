from audit_entity_link_recovery import index_names, propose


def _record(label, kind="event_concept"):
    return {"label": label, "kind": kind, "facts": {}}


def _proposal(name, records, *, resolution_date="2028-12-31"):
    finding = {"rule": {"surface": "Blue Quay", "wikidata_id": "Q9"}}
    market = {
        "name": name,
        "category": "entertainment",
        "resolution_date": resolution_date,
    }
    return propose(finding, 2, market, {}, index_names(records, []))


def test_one_cycles_category_cannot_link_to_the_series():
    series = {"Q10": _record("Blue Quay Awards")}
    assert _proposal("Blue Quay Winner: Best New Song", series) is None
    assert _proposal("2028 Blue Quay Awards Winner: Best New Song", series) is None

    seeded = {**series, "Q28": _record("2028 Blue Quay Awards")}
    assert _proposal("Blue Quay Winner: Best New Song", seeded) is None
    assert _proposal("2028 Blue Quay Awards Winner: Best New Song", seeded) == (
        "Q28",
        "award",
    )
    assert _proposal(
        "2028 Blue Quay Awards Winner: Best New Song",
        seeded,
        resolution_date="2029-01-07",
    ) == (
        "Q28",
        "award",
    )


def test_numbered_edition_uses_only_its_own_event_item():
    series = {
        "Q10": _record("Blue Quay Awards"),
        "Q31": _record("31st Annual Blue Quay Awards"),
        "Q32": _record("32nd Blue Quay Awards"),
        "Q33": _record("33rd Blue Quay Awards", "organisation"),
    }
    assert _proposal("Will Mara Quill win at the 32nd Blue Quay Awards?", series) == (
        "Q32",
        "award",
    )
    assert (
        _proposal("Will Mara Quill win at the 33rd Blue Quay Awards?", series) is None
    )
    assert (
        _proposal("Will Mara Quill win at the 30th Blue Quay Awards?", series) is None
    )
    assert _proposal("Blue Quay winner on 32nd Street", series) is None


def test_ambiguous_or_conflicting_cycle_is_declined():
    records = {
        "Q10": _record("Blue Quay Awards"),
        "Q28": _record("2028 Blue Quay Awards"),
        "Q29": _record("Blue Quay Awards 2028"),
    }
    assert _proposal("2028 Blue Quay Awards Winner: Best New Song", records) is None
    assert _proposal("2028 Blue Quay Awards 2029 Winner", records) is None


def test_named_category_item_is_not_the_ceremony():
    records = {
        "Q10": _record("Blue Quay Awards"),
        "Q28": _record("2028 Blue Quay Awards Best New Song"),
    }
    assert _proposal("2028 Blue Quay Awards Winner: Best New Song", records) is None
