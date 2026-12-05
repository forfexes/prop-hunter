"""Observed nflverse QB interceptions only; pure parser regression."""
from prop_hunter_results_nfl import passing_interceptions


cases = [
    (dict(attempts=17, passing_interceptions=2), 2),
    (dict(attempts=17, passing_interceptions=0, def_interceptions=1), 0),
    (dict(attempts=11, interceptions=1), 1),
    (dict(attempts=11, passing_interceptions=1, interceptions=1), 1),
    (dict(attempts=11, passing_interceptions=1, interceptions=0), None),
    (dict(attempts=0, passing_interceptions=0), None),
    (dict(attempts=7, def_interceptions=2), None),
    (dict(attempts=3, passing_interceptions=4), None),
    (dict(attempts=9, passing_interceptions=None, interceptions=1), None),
    (dict(attempts=9, passing_interceptions=float('nan')), None),
    (dict(attempts=9, passing_interceptions=True), None),
    (dict(attempts=9, passing_interceptions=1.5), None),
]
for row, expected in cases:
    assert passing_interceptions(row) == expected, row
print(f'NFL observed passing interceptions: {len(cases)} checks passed')
