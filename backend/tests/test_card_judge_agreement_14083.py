"""Generated rows only. Exercise the same command used for a locked ballot."""

import hashlib
import json

import pytest

from scripts.evals import card_judge_agreement as judge


def prepare(tmp_path, observed, expected):
    ballot, owner = tmp_path / "ballot", tmp_path / "owner"
    ballot.write_text(json.dumps(observed))
    owner.write_text(json.dumps(expected))
    return [str(ballot), hashlib.sha256(ballot.read_bytes()).hexdigest(), str(owner)]


def row(i, grade):
    return {"key": f"example-{i}", "grade": grade}


def test_all_25_cells_and_endpoints(tmp_path, capsys):
    observed, expected = [], []
    for i, left in enumerate(judge.GRADES):
        for j, right in enumerate(judge.GRADES):
            key = i * 5 + j
            observed.append(row(key, right))
            expected.append(row(key, left))
    observed.append(row(25, "drop"))
    expected.append(row(25, "keep"))
    args = prepare(tmp_path, observed[::-1], expected)
    assert judge.main(args) == 0
    output = capsys.readouterr()
    assert not output.err and "example" not in output.out
    result = json.loads(output.out)
    assert result["order"] == ["great", "keep", "fix", "drop", "dull"]
    assert result["exact"] == 5 and result["use_or_not"] == 13
    assert result["n"] == result["distinct_cards"] == 26
    assert result["exact_95_interval"] == pytest.approx([0.0851, 0.3788], abs=0.001)
    assert result["interval_method"] == "Wilson"
    grid = [[1] * 5 for _ in range(5)]
    grid[1][3] += 1
    assert result["owner_rows_judge_columns"] == grid


def test_repeat_stays_in_one_cluster(tmp_path, capsys):
    expected = [row(k, "fix") for k in ("a@1", "a@2", "b", "c")]
    observed = [*expected[:2], row("b", "dull"), row("c", "great")]
    for items in (expected, expected[::-1]):
        assert judge.main(prepare(tmp_path, observed, items)) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["distinct_cards"] == 3 and result["n"] == 4
        assert result["exact"] == 2 and result["use_or_not"] == 3
        assert result["interval_method"] == "card cluster bootstrap"
        assert result["exact_95_interval"] == [0, 1]


def test_no_owner_access_before_lock(tmp_path):
    ballot = tmp_path / "example"
    ballot.write_text("[]")
    with pytest.raises(ValueError, match="lock mismatch"):
        judge.compare(ballot, "f" * 64, tmp_path / "missing")


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [row(1, None)],
        [row(1, "other")],
        [row(2, "fix")],
        [row(1, "keep")] * 2,
        [{"key": " ", "grade": "great"}],
        [dict(row(1, "fix"), note="private")],
        [row(1, ["keep"])],
        [row("x@0", "drop")],
        {"key": "bad"},
        [row(1, "fix"), row(2, "keep")],
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_refusal_prints_no_inputs(tmp_path, capsys, bad, reverse):
    pair = [bad, [row(1, "fix")]]
    args = prepare(tmp_path, *(pair[::-1] if reverse else pair))
    assert judge.main(args) == 1
    out = capsys.readouterr()
    assert (
        not out.out and out.err == "Comparison refused. Check lock, keys and grades.\n"
    )


def test_duplicate_json_fields_are_not_overwritten():
    with pytest.raises(ValueError, match="Repeated field"):
        judge._read(b'[{"key":"sample","grade":"fix","grade":"keep"}]')
