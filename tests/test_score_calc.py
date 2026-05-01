"""Verify the deterministic 0-10 score calculation."""

from __future__ import annotations

import pytest

from optimizer.output_schema import SubScores, display_score_from_sub_scores


@pytest.mark.parametrize(
    "scores, expected",
    [
        # All 1s: sum=5  ->  5*10/25 = 2.0
        ((1, 1, 1, 1, 1), 2.0),
        # All 3s: sum=15 -> 6.0
        ((3, 3, 3, 3, 3), 6.0),
        # All 5s: sum=25 -> 10.0
        ((5, 5, 5, 5, 5), 10.0),
        # Mixed: 2+1+1+4+1=9 -> 9*10/25 = 3.6
        ((2, 1, 1, 4, 1), 3.6),
        # Mixed: 5+5+4+5+5=24 -> 9.6
        ((5, 5, 4, 5, 5), 9.6),
    ],
)
def test_display_score(scores, expected):
    s = SubScores(
        clarity=scores[0],
        specificity=scores[1],
        completeness=scores[2],
        concision=scores[3],
        estimated_reliability=scores[4],
    )
    assert display_score_from_sub_scores(s) == expected


def test_score_is_deterministic():
    """Same sub_scores must produce the same display score - that's the point."""
    s1 = SubScores(
        clarity=2, specificity=3, completeness=2, concision=4, estimated_reliability=3
    )
    s2 = SubScores(
        clarity=2, specificity=3, completeness=2, concision=4, estimated_reliability=3
    )
    assert display_score_from_sub_scores(s1) == display_score_from_sub_scores(s2)


def test_score_bounds():
    """Score is always in [0, 10]."""
    lo = SubScores(
        clarity=1, specificity=1, completeness=1, concision=1, estimated_reliability=1
    )
    hi = SubScores(
        clarity=5, specificity=5, completeness=5, concision=5, estimated_reliability=5
    )
    assert 0 <= display_score_from_sub_scores(lo) <= 10
    assert 0 <= display_score_from_sub_scores(hi) <= 10
