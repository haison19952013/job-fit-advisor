"""Years of relevant experience, computed by code from the periods the model quoted.

The model reads the CV and lists the stretches of work or research that matter for the posting,
each with its dates and whether it is `direct` (the work the posting asks for) or `adjacent`
(related). It does not add up years: overlapping dates (a degree and a research job at the same
time, two jobs in one year) would be counted twice, and a run-to-run slip in arithmetic would
move the score. Here every month is counted once, and a month that is both direct and adjacent
counts as direct.
"""

from datetime import date

from src.backend.schemas.contracts import Period

ADJACENT_WEIGHT = 0.5  # a month of related work counts as half a month of direct work


def _index(month: str) -> int:
    year, mon = month.split("-")
    return int(year) * 12 + int(mon) - 1


def months_of(period: Period, today: date) -> set[int]:
    """The calendar months a period covers, both ends included; none if it ends before it
    starts, and nothing after the current month."""
    start = _index(period.start)
    end = today.year * 12 + today.month - 1 if period.end == "present" else _index(period.end)
    end = min(end, today.year * 12 + today.month - 1)
    return set(range(start, end + 1))


def relevant_years(periods: list[Period], today: date | None = None) -> float:
    today = today or date.today()
    direct: set[int] = set()
    adjacent: set[int] = set()
    for p in periods:
        (direct if p.relevance == "direct" else adjacent).update(months_of(p, today))
    adjacent -= direct
    return round((len(direct) + ADJACENT_WEIGHT * len(adjacent)) / 12, 1)
