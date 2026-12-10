"""The phrasing cases stay sayable: a change to the flags that breaks one shows here."""

from phrasing_eval import load, schedule, score


def test_every_expected_answer_is_one_whenthen_accepts():
    now, tz, cases = load()
    for case in cases:
        fires = schedule(case["expect"], now=now, tz=tz)
        assert bool(fires) == (case["expect"] != "none"), case


def test_the_score_tells_a_right_answer_from_a_wrong_one():
    now, tz, cases = load()
    answers = {str(c["id"]): c["expect"] for c in cases}
    assert score(answers) == []
    answers["14"] = "--times 19:00"  # the wrong half of the day
    answers["1"] = "--no-such-flag"
    del answers["2"]
    assert [w["id"] for w in score(answers)] == [1, 2, 14]
