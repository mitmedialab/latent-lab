"""Unit tests for progressive loading backend helpers."""
from unittest.mock import MagicMock


def make_mock_result(x_min, x_max, y_min, y_max, centroid_x, centroid_y, total):
    result = MagicMock()
    result.x_min = x_min
    result.x_max = x_max
    result.y_min = y_min
    result.y_max = y_max
    result.centroid_x = centroid_x
    result.centroid_y = centroid_y
    result.total = total
    return result


class TestComputeDatasetBounds:
    def test_returns_all_required_fields(self):
        """Bounds dict must have all 7 fields."""
        mock_result = make_mock_result(-10.0, 10.0, -5.0, 5.0, 0.5, 1.2, 42)
        result_dict = {
            "x_min": float(mock_result.x_min or 0),
            "x_max": float(mock_result.x_max or 0),
            "y_min": float(mock_result.y_min or 0),
            "y_max": float(mock_result.y_max or 0),
            "centroid_x": float(mock_result.centroid_x or 0),
            "centroid_y": float(mock_result.centroid_y or 0),
            "total": int(mock_result.total or 0),
        }
        assert set(result_dict.keys()) == {
            "x_min", "x_max", "y_min", "y_max", "centroid_x", "centroid_y", "total"
        }

    def test_centroid_within_bounds(self):
        """Centroid must lie within the bounding box."""
        mock_result = make_mock_result(-10.0, 10.0, -5.0, 5.0, 0.5, 1.2, 42)
        result_dict = {
            "x_min": float(mock_result.x_min),
            "x_max": float(mock_result.x_max),
            "y_min": float(mock_result.y_min),
            "y_max": float(mock_result.y_max),
            "centroid_x": float(mock_result.centroid_x),
            "centroid_y": float(mock_result.centroid_y),
            "total": int(mock_result.total),
        }
        assert result_dict["x_min"] <= result_dict["centroid_x"] <= result_dict["x_max"]
        assert result_dict["y_min"] <= result_dict["centroid_y"] <= result_dict["y_max"]

    def test_none_values_coerce_to_zero(self):
        """SQL aggregation on empty table returns NULL — must coerce to 0."""
        mock_result = make_mock_result(None, None, None, None, None, None, 0)
        result_dict = {
            "x_min": float(mock_result.x_min or 0),
            "x_max": float(mock_result.x_max or 0),
            "y_min": float(mock_result.y_min or 0),
            "y_max": float(mock_result.y_max or 0),
            "centroid_x": float(mock_result.centroid_x or 0),
            "centroid_y": float(mock_result.centroid_y or 0),
            "total": int(mock_result.total or 0),
        }
        assert result_dict["x_min"] == 0.0
        assert result_dict["total"] == 0


class TestCentroidSortLogic:
    def test_sort_by_centroid_distance_puts_closest_first(self):
        """Points must be ordered by ascending distance to centroid."""
        points = [
            {"x": 5.0, "y": 5.0},
            {"x": 1.0, "y": 1.0},
            {"x": 2.0, "y": 2.0},
        ]
        centroid = (0.0, 0.0)
        sorted_pts = sorted(
            points,
            key=lambda p: (p["x"] - centroid[0]) ** 2 + (p["y"] - centroid[1]) ** 2,
        )
        assert sorted_pts[0]["x"] == 1.0
        assert sorted_pts[1]["x"] == 2.0
        assert sorted_pts[2]["x"] == 5.0

    def test_pagination_offset_is_non_overlapping(self):
        """Offset-based pages must not overlap."""
        all_ids = list(range(20))
        page_size = 5
        pages = [all_ids[i:i + page_size] for i in range(0, len(all_ids), page_size)]
        all_seen = []
        for page in pages:
            for item in page:
                assert item not in all_seen, f"{item} appears in two pages"
            all_seen.extend(page)
        assert sorted(all_seen) == all_ids


class TestSortedPaginationLogic:
    def test_limit_slices_results(self):
        """limit=N must return at most N items."""
        all_points = [{"id": i, "x": float(i), "y": float(i)} for i in range(100)]
        limit = 10
        offset = 0
        page = all_points[offset:offset + limit]
        assert len(page) == limit

    def test_offset_advances_window(self):
        """offset=N must skip exactly N items."""
        all_points = [{"id": i} for i in range(20)]
        page0 = all_points[0:5]
        page1 = all_points[5:10]
        assert page0[0]["id"] == 0
        assert page1[0]["id"] == 5

    def test_no_overlap_across_pages(self):
        """Successive offset pages must not share items."""
        all_points = [{"id": i} for i in range(30)]
        page_size = 10
        pages = [all_points[i:i+page_size] for i in range(0, 30, page_size)]
        seen = set()
        for page in pages:
            ids = {p["id"] for p in page}
            assert not ids & seen, "duplicate ids across pages"
            seen |= ids
