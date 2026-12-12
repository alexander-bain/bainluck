from scripts.cu_subject_lookup import link, registry_index


def test_role_and_uniqueness():
    first = dict(
        id=5,
        kind="person",
        sport="icehockey",
        name="Mára Quill",
        aliases=["Mara Quill", "Quill"],
    )
    team = dict(
        id=6,
        kind="team",
        sport="icehockey",
        name="Port City 88ers",
        aliases=["Mara Quill"],
    )
    idx = registry_index([team, first])
    q = "Will Mara Quill record 18+ goals in the season?"
    assert link(q, "hockey", idx) == 5
    assert link(q, "football", idx) is None
    assert link(q.replace("Mara ", ""), "hockey", idx) is None
    assert link(q, "hockey", registry_index([team])) is None
    assert link(q, "hockey", registry_index([first, dict(first, id=8)])) is None
    assert link("Will the Port City 88ers make the playoffs?", "hockey", idx) == 6
    assert link("Port City 88ers vs Mara Quill", "hockey", idx) is None
    assert link("Gala 2027 Best Actor", "awards", idx) is None


def test_indeterminate_cannot_pass():
    from scripts.cu_subject_lookup import independent_result

    cases = [dict(market_id=i) for i in range(200)]
    votes = {i: "wrong" if i < 4 else "right" for i in range(200)}
    assert independent_result(cases, votes)["within_observed_limit"]
    for grade in ("wrong", "uncertain"):
        votes[10] = grade
        assert not independent_result(cases, votes)["within_observed_limit"]
