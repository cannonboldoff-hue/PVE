"""tools/contact_sheet.py: one labelled row per shot, floating picture and effect, in start order (hand-built template, synthetic clip)."""
from app import ir
from app.clients import ff
from tools import contact_sheet as cs


def _template() -> ir.Template:
    return ir.expand({"v": 1, "key": "k", "n_frames": 30,
                      "slots": [{"id": "s01", "start": 0, "end": 20, "camera": "zoom_in"}, {"id": "s02", "start": 20, "end": 30, "media": "photo"}],
                      "transitions": [{"after_slot": "s01", "type": "glow", "start": 18, "end": 22}],
                      "overlays": [{"id": "o01", "kind": "picture", "start": 5, "end": 15, "masks": [{"shape": "circle", "inverted": True}]}],
                      "effects": [{"id": "e01", "type": "vignette", "start": 2, "end": 8}]})


def test_rows_name_what_is_on_screen_in_start_order():
    assert cs.rows(_template()) == [("s01 | video | single | camera zoom_in | then glow", 0, 20),
                                    ("e01 effect vignette", 2, 8),
                                    ("o01 picture photo | mask circle inverted | 0 keys", 5, 15),
                                    ("s02 | photo | single", 20, 30)]


def test_the_sheet_has_a_strip_per_row(tmp_path):
    mp4 = tmp_path / "reel.mp4"
    ff.run(["-f", "lavfi", "-i", "testsrc2=size=544x960:rate=30", "-frames:v", "30", "-pix_fmt", "yuv420p", mp4])
    assert cs.sheet(mp4, _template()).shape == (4 * (cs.TILE[1] + 4), cs.SHOWN * cs.TILE[0] + cs.LABEL_W, 3)
