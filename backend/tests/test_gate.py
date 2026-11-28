import numpy as np

from app import gate


def _clip() -> np.ndarray:
    """60 grey frames: a cut at 10 (50 to 150), and from 30 on a caption-sized patch in the top-left cell only (150 to 250)."""
    f = np.full((60, gate.DIFF_H, gate.DIFF_W), 150, np.uint8)
    f[:10] = 50
    f[30:, :30, :17] = 250  # one 4 x 4 cell: 6.25 on the whole-frame mean, under THRESHOLD
    return f


def test_a_frame_is_kept_only_when_it_differs_from_the_last_kept_frame():
    g = gate.select(_clip())
    assert g.kept == [0, 10, 30]  # the cut and the caption; still frames are dropped
    assert g.gaps == [(1, 10), (11, 30), (31, 60)]
    assert g.n_frames == 60
    assert g.diff[10] == 100.0 and g.diff[30] == 100.0 and g.diff[11] == 0.0


def test_a_slow_drift_is_kept_once_it_adds_up_to_the_threshold():
    f = np.stack([np.full((gate.DIFF_H, gate.DIFF_W), i, np.uint8) for i in range(30)])
    step = int(gate.THRESHOLD)
    assert gate.select(f).kept == list(range(0, 30, step))  # 1 a frame never counts alone; THRESHOLD against the last kept frame does


def test_gaps_of_lists_the_runs_not_kept():
    assert gate.gaps_of([0, 1, 5], 8) == [(2, 5), (6, 8)]
    assert gate.gaps_of([0, 1, 2], 3) == []
