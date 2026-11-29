"""FilmCraft times clip keyframes against the source, so the converter writes source times."""
from app import convert


def clip(**kw):
    keys = [{"time": convert.tk(0), "value": {"Float": 100.0}}, {"time": convert.tk(10), "value": {"Float": 120.0}}]
    return {"source_in": convert.tk(5), "speed": 2.0, **kw,
            "effects": [{"effect": "motion", "params": {"scale": {"value": {"Float": 100.0}, "keyframes": keys}, "rotation": {"value": {"Float": 0.0}}}}]}


def times(c):
    return [k["time"] for k in c["effects"][0]["params"]["scale"]["keyframes"]]


def test_keys_move_to_source_time():
    c = clip()
    convert.source_time_keys(c)
    assert times(c) == [convert.tk(5), convert.tk(25)]


def test_a_reversed_clip_is_left_as_written():
    c = clip(reverse=True)
    convert.source_time_keys(c)
    assert times(c) == [convert.tk(0), convert.tk(10)]
