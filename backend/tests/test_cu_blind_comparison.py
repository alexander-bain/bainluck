import pytest
from scripts.cu_blind_comparison import digest, report


def examples():
    records = [dict(pair="one", surface="game"), dict(pair="two", surface="discover")]
    key = dict(
        sha256=digest(records),
        map={
            "one": dict(A="control", B="plain", surface="game"),
            "two": dict(A="adapted", B="plain", surface="discover"),
        },
    )
    votes = dict(sha256=digest(records), choices=dict(one="B", two="tie"))
    return (
        records,
        key,
        votes,
        {"one": [("A", "Wrong place")], "two": [("both", "Missing year")]},
    )


def test_arms_and_blame():
    result = report(*examples())
    assert "Product | B | B | **Product proxy** Wrong place" in result
    assert "Feedback | A | tie | **Both** Missing year" in result
    assert "0/1 prototype, 0 baseline, 1 tied" in result


@pytest.mark.parametrize("error", ["hash", "choice", "duplicate", "note"])
def test_reject_invalid_data(error):
    packet, key, votes, notes = examples()
    if error == "hash":
        votes["sha256"] = "x"
    if error == "choice":
        votes["choices"]["one"] = ""
    if error == "duplicate":
        packet.append(packet[0])
        key["sha256"] = votes["sha256"] = digest(packet)
    if error == "note":
        del notes["one"]
    with pytest.raises(ValueError):
        report(packet, key, votes, notes)
