"""Hotspot detection: pure functions, no database.

A hotspot is a connected cluster of grid cells where each cell's count of
unique students reaches the threshold `max(MIN_STUDENTS, PCT% of active
students)`. Cells are binned exactly like the web heatmap (apps/web/lib/heatmap.ts)
so the boxes line up with the overlay the teacher sees.
"""

from collections import deque
from dataclasses import dataclass
from typing import Literal

MIN_STUDENTS = 3
# Whole percent, so the threshold test stays in integer arithmetic and a cell
# exactly on the boundary always qualifies (15% of 40 is 6, not 6.000000001).
PCT = 15

Connectivity = Literal[4, 8]
_NEIGHBOURS: dict[int, tuple[tuple[int, int], ...]] = {
    4: ((-1, 0), (1, 0), (0, -1), (0, 1)),
    8: tuple((dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (dr, dc) != (0, 0)),
}


@dataclass(frozen=True)
class Mark:
    participant_id: str
    x: float | None
    y: float | None
    whole_slide: bool


@dataclass(frozen=True)
class Hotspot:
    grid_size: int
    # The cell rectangle: first column/row and how many columns/rows it spans.
    col: int
    row: int
    cols: int
    rows: int
    # Point marks inside the cluster's cells, plus every whole-slide mark
    # (a whole-slide mark adds its weight to every cell).
    mark_count: int
    # Distinct students across all of the cluster's cells (a union, not a sum).
    unique_students: int
    # How many of those students are counted through a whole-slide mark.
    whole_slide_students: int

    @property
    def key(self) -> str:
        """Identifies the hotspot within one slide and grid size. Snapshots use
        it to name a hotspot without trusting a bbox sent by the browser."""
        return f"{self.col}.{self.row}.{self.cols}.{self.rows}"

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """(x, y, w, h), normalised to [0, 1]."""
        s = self.grid_size
        return (self.col / s, self.row / s, self.cols / s, self.rows / s)


def cell_index(value: float, size: int) -> int:
    """Same rule as the web heatmap: floor(v × size), and 1.0 goes in the last cell."""
    return min(max(int(value * size), 0), size - 1)


def threshold(active_students: int, min_students: int = MIN_STUDENTS, pct: int = PCT) -> int:
    """The smallest unique-student count a cell needs to be hot."""
    return max(min_students, -(-pct * active_students // 100))  # ceil without floats


def detect(
    marks: list[Mark],
    grid_size: int,
    active_students: int,
    *,
    min_students: int = MIN_STUDENTS,
    pct: int = PCT,
    connectivity: Connectivity = 8,
) -> list[Hotspot]:
    """Hotspots on one slide, most students first."""
    size = grid_size
    need = threshold(active_students, min_students, pct)

    whole = {m.participant_id for m in marks if m.whole_slide}
    whole_marks = sum(1 for m in marks if m.whole_slide)
    cell_students: list[set[str]] = [set(whole) for _ in range(size * size)]
    cell_marks = [0] * (size * size)
    for m in marks:
        if m.whole_slide or m.x is None or m.y is None:
            continue
        i = cell_index(m.y, size) * size + cell_index(m.x, size)
        cell_students[i].add(m.participant_id)
        cell_marks[i] += 1

    hot = [len(students) >= need for students in cell_students]
    seen = [False] * (size * size)
    found: list[Hotspot] = []
    for start in range(size * size):
        if not hot[start] or seen[start]:
            continue
        seen[start] = True
        queue, cluster = deque([start]), []
        while queue:
            i = queue.popleft()
            cluster.append(i)
            r, c = divmod(i, size)
            for dr, dc in _NEIGHBOURS[connectivity]:
                nr, nc = r + dr, c + dc
                j = nr * size + nc
                if 0 <= nr < size and 0 <= nc < size and hot[j] and not seen[j]:
                    seen[j] = True
                    queue.append(j)

        rows = [i // size for i in cluster]
        cols = [i % size for i in cluster]
        students = set().union(*(cell_students[i] for i in cluster))
        found.append(
            Hotspot(
                grid_size=size,
                col=min(cols),
                row=min(rows),
                cols=max(cols) - min(cols) + 1,
                rows=max(rows) - min(rows) + 1,
                mark_count=sum(cell_marks[i] for i in cluster) + whole_marks,
                unique_students=len(students),
                whole_slide_students=len(whole & students),
            )
        )
    return sorted(found, key=lambda h: (-h.unique_students, h.row, h.col))
