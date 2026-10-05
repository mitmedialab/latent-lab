"""compute_label_anchor — top-down topic label positioning (ADR-046 follow-up).

The regression this guards: ClusterLabel.centroid_x/y used to be inherited
from the clustering step's coordinate source, which mixed reduced_object rows
from stale reducers and concept-projection variants — labels rendered offset
from their clusters. Labels are now anchored from the member ids against the
primary reducer's {object_id: [x, y]} map, so the anchor is defined in the
frame the client displays.
"""

from processing_server.utils.label_anchors import compute_label_anchor


POINTS = {
    1: [0.0, 0.0],
    2: [2.0, 2.0],
    3: [4.0, 10.0],
    4: [6.0, 12.0],
    5: [100.0, -50.0],  # far outlier member
}


def test_median_of_member_positions():
    x, y = compute_label_anchor([1, 2, 3], POINTS)
    assert (x, y) == (2.0, 2.0)


def test_even_member_count_uses_midpoint_median():
    x, y = compute_label_anchor([1, 2, 3, 4], POINTS)
    assert (x, y) == (3.0, 6.0)


def test_outlier_member_does_not_drag_anchor_off_cluster():
    # Mean would land at x=22.4 — in empty space. Median stays on the mass.
    x, y = compute_label_anchor([1, 2, 3, 4, 5], POINTS)
    assert (x, y) == (4.0, 2.0)


def test_ignores_member_ids_missing_from_the_displayed_layout():
    # ids 98/99 have no row under the primary reducer (e.g. embedding-less
    # objects) — they must not affect the anchor or raise.
    x, y = compute_label_anchor([1, 2, 3, 98, 99], POINTS)
    assert (x, y) == (2.0, 2.0)


def test_falls_back_to_provided_centroid_when_no_member_resolves():
    assert compute_label_anchor([98, 99], POINTS, [7.5, -3.25]) == (7.5, -3.25)


def test_none_none_without_members_or_fallback():
    assert compute_label_anchor([], POINTS) == (None, None)
    assert compute_label_anchor(None, POINTS) == (None, None)
    assert compute_label_anchor([98], POINTS) == (None, None)
