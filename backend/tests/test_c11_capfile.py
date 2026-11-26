"""C11: a row measured again and again keeps its first verdict and its latest measure (capfile.clip_note)."""
from tools import capfile


def test_a_short_note_is_not_touched_and_a_long_one_keeps_its_start_and_its_end():
    assert capfile.clip_note("short") == "short"
    long = "FIRST VERDICT " + "x" * 700 + f" [{capfile.RESWEEP}]"
    got = capfile.clip_note(long)
    assert len(got) == capfile.NOTE_MAX and got.startswith("FIRST VERDICT ") and got.endswith(f"[{capfile.RESWEEP}]") and " ... " in got


def test_assume_keeps_the_resweep_tag_of_a_row_measured_a_third_time():
    was = {"renders": None, "assumed": True, "note": "measured no visible change; treated as drawing | re-measured: renders False, " + "y" * 450}
    new = {"renders": False, "note": f"real footage (data/data), fixture clip: no change, best peak 0.0 [{capfile.RESWEEP}]"}
    got = capfile.assume(new, was)
    assert got["renders"] is None and got["assumed"] is True  # the user's 2026-11-25 verdict stands
    assert got["note"].startswith("measured no visible change") and got["note"].endswith(f"[{capfile.RESWEEP}]") and len(got["note"]) <= capfile.NOTE_MAX
