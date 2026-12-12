"""Hotspot detection rules (pure; no database). The cases the spec requires
are marked [spec]."""

from app.hotspots import Hotspot, Mark, cell_index, detect, threshold

SIZE = 8


def at(col: int, row: int, size: int = SIZE) -> tuple[float, float]:
    """The centre of a cell, as normalised coordinates."""
    return ((col + 0.5) / size, (row + 0.5) / size)


def students_at(col: int, row: int, n: int, prefix: str = "s") -> list[Mark]:
    x, y = at(col, row)
    return [Mark(f"{prefix}{i}", x, y, False) for i in range(n)]


def whole(n: int, prefix: str = "w") -> list[Mark]:
    return [Mark(f"{prefix}{i}", None, None, True) for i in range(n)]


def cells(h: Hotspot) -> tuple[int, int, int, int]:
    return (h.col, h.row, h.cols, h.rows)


def test_single_cell() -> None:  # [spec]
    [h] = detect(students_at(2, 5, 3), SIZE, active_students=10)
    assert cells(h) == (2, 5, 1, 1)
    assert h.bbox == (2 / 8, 5 / 8, 1 / 8, 1 / 8)
    assert (h.unique_students, h.mark_count, h.whole_slide_students) == (3, 3, 0)


def test_below_minimum_is_not_a_hotspot() -> None:
    assert detect(students_at(2, 5, 2), SIZE, active_students=2) == []


def test_diagonal_cells_merge_with_8_connectivity_only() -> None:  # [spec]
    marks = students_at(1, 1, 3, "a") + students_at(2, 2, 3, "b")
    [merged] = detect(marks, SIZE, active_students=10)
    assert cells(merged) == (1, 1, 2, 2)
    assert merged.unique_students == 6

    apart = detect(marks, SIZE, active_students=10, connectivity=4)
    assert sorted(cells(h) for h in apart) == [(1, 1, 1, 1), (2, 2, 1, 1)]


def test_separate_clusters_stay_separate_and_sort_by_students() -> None:
    marks = students_at(0, 0, 3, "a") + students_at(6, 6, 4, "b")
    hs = detect(marks, SIZE, active_students=10)
    assert [cells(h) for h in hs] == [(6, 6, 1, 1), (0, 0, 1, 1)]


def test_whole_slide_hot() -> None:  # [spec]
    [h] = detect(whole(3), SIZE, active_students=10)
    assert cells(h) == (0, 0, SIZE, SIZE)
    assert h.bbox == (0.0, 0.0, 1.0, 1.0)
    assert (h.unique_students, h.mark_count, h.whole_slide_students) == (3, 3, 3)


def test_threshold_exactly_on_the_boundary() -> None:  # [spec]
    # 15% of 40 active students is exactly 6, above the minimum of 3.
    assert threshold(40) == 6
    assert len(detect(students_at(3, 3, 6), SIZE, active_students=40)) == 1
    assert detect(students_at(3, 3, 5), SIZE, active_students=40) == []
    # 15% of 41 is 6.15, so 7 students are needed.
    assert threshold(41) == 7
    assert detect(students_at(3, 3, 6), SIZE, active_students=41) == []


def test_minimum_applies_to_small_classes() -> None:
    assert threshold(0) == threshold(10) == 3


def test_zero_students() -> None:  # [spec]
    assert detect([], SIZE, active_students=0) == []
    assert detect([], SIZE, active_students=30) == []


def test_whole_slide_marks_combine_with_point_marks() -> None:  # [spec]
    # Two whole-slide students lift every cell to 2; one more student in a
    # cell makes it hot. Only that cell is hot, not the whole slide.
    marks = whole(2) + students_at(4, 1, 1)
    [h] = detect(marks, SIZE, active_students=10)
    assert cells(h) == (4, 1, 1, 1)
    assert (h.unique_students, h.whole_slide_students, h.mark_count) == (3, 2, 3)


def test_student_with_whole_slide_and_point_mark_counts_once() -> None:
    # w0 marked the whole slide and this cell; that's still one student.
    x, y = at(4, 1)
    marks = [*whole(2), Mark("w0", x, y, False)]
    assert detect(marks, SIZE, active_students=10) == []
    [h] = detect([*marks, Mark("s9", x, y, False)], SIZE, active_students=10)
    assert h.unique_students == 3
    assert h.mark_count == 4  # two whole-slide marks plus two point marks


def test_one_student_tapping_three_times_counts_once() -> None:
    x, y = at(1, 1)
    taps = [Mark("same", x, y, False)] * 3 + students_at(1, 1, 1)
    assert detect(taps, SIZE, active_students=5) == []


def test_cluster_students_are_a_union_across_cells() -> None:
    # Three students each mark two neighbouring cells: 3 students, not 6.
    a, b = at(0, 0), at(1, 0)
    marks = [Mark(f"s{i}", *p, False) for i in range(3) for p in (a, b)]
    [h] = detect(marks, SIZE, active_students=10)
    assert cells(h) == (0, 0, 2, 1)
    assert (h.unique_students, h.mark_count) == (3, 6)


def test_edges_bin_like_the_web_heatmap() -> None:
    assert cell_index(0.0, 12) == 0
    assert cell_index(1.0, 12) == 11
    assert cell_index(0.5, 12) == 6
    [h] = detect([Mark(f"s{i}", 1.0, 1.0, False) for i in range(3)], 12, active_students=3)
    assert cells(h) == (11, 11, 1, 1)
    assert h.key == "11.11.1.1"
