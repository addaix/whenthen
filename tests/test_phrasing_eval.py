"""The phrasing cases stay sayable: a change to the flags that breaks one shows here."""

import pytest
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


@pytest.mark.parametrize(
    "case_id, answer",
    [
        (4, "--in 21h"),
        (10, "--at 00:00"),
        (15, '--cron "0 6,18 * * 1-5"'),
        (27, "--times 07:00 --except 12-25"),
        (32, "--times 09:00,17:00 --weekdays fri ; --times 09:00 --weekdays sat,sun,mon-thu"),
        (33, "--on-event anything-else"),
    ],
)
def test_another_spelling_of_the_same_schedule_is_right(case_id, answer):
    assert case_id not in [w["id"] for w in score({str(case_id): answer})]


@pytest.mark.parametrize(
    "case_id, answer",
    [
        (14, "--times 07:00 ; --times 07:00"),  # twice
        (15, "--times 06:00,18:00 --weekdays mon-fri --except-days 01-01"),
        (18, "--times 08:00 --weekdays mon --months jun-sep"),
        (27, "--times 07:00"),  # Christmas forgotten
        (33, "none"),
        (34, "--times 18:00"),
        (1, 10),
    ],
)
def test_a_near_miss_is_wrong(case_id, answer):
    assert case_id in [w["id"] for w in score({str(case_id): answer})]
