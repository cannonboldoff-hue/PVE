"""C11 Q4: the probe list for the EffectCraft groups brought in (D2)."""
import collections

from tools import ec_probe as p


def test_the_probe_list_is_the_58_ids_of_the_plan_and_no_fixed_decision_out():
    ids = p.c11_ids()
    assert collections.Counter(i.rsplit(".", 1)[0] for i in ids) == {"ec.transition": 17, "ec.channel": 13, "ec.key": 11, "ec.keying": 1,
                                                                    "ec.matte": 4, "ec.color": 5, "ec.utility": 7}  # 17 + 12 keying + 4 + 13 + 12 colour
    assert not set(ids) & p.C11_STAYS_OUT  # obsolete keyers, segmentation and face analysis stay out whatever a probe says
    assert not [i for i in ids if i.startswith("ec.audio.")] and "ec.generate.audiospectrum" not in ids  # CLAUDE.md: audio is never touched


def test_every_route_name_is_one_the_probe_branches_on():
    assert p.C11_ROUTES == ("clip", "green", "clip + ellipse mask", "clip + the shot as the effect's layer")
    assert [r for r in p.C11_ROUTES if "mask" in r] == ["clip + ellipse mask"] and [r for r in p.C11_ROUTES if "layer" in r] == ["clip + the shot as the effect's layer"]
