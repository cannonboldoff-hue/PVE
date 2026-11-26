from pathlib import Path

from app import ec, ir

SRC = Path("shot.mp4")
BOX = ir.Box(x=0.25, y=0.25, w=0.5, h=0.5)


def cmds(ops):
    return [c for c, _ in ops]


def test_a_filter_with_no_picture_and_no_mask_is_the_old_project():
    ops = ec.filter_ops("ec.stylize.glow", SRC, 30, 270, 480)
    assert cmds(ops)[:3] == ["comp.new", "file.import", "effect.apply"] and cmds(ops)[-2:] == ["layer.newSolid", "layer.arrange"]
    assert ops[1][1]["addToComp"] is True
    sets = {p["path"].split("/")[-1]: p["value"] for c, p in ops if c == "prop.set"}
    assert sets == ec.FILTER_PARAMS["ec.stylize.glow"]


def test_the_template_settings_win_over_the_measured_ones():
    first = next(iter(ec.FILTER_PARAMS["ec.stylize.glow"]))
    ops = ec.filter_ops("ec.stylize.glow", SRC, 30, 270, 480, {first: 1.5})
    assert [p["value"] for c, p in ops if c == "prop.set" and p["path"].endswith("/" + first)] == [1.5]


def test_a_picture_is_the_first_layer_hidden_and_every_layer_setting_points_at_it():
    ops = ec.filter_ops("ec.stylize.texturize", SRC, 30, 270, 480, picture=7)
    assert cmds(ops)[:5] == ["comp.new", "file.import", "layer.addItem", "layer.setSwitch", "file.import"]
    assert ops[1][1]["addToComp"] is False and ops[3][1] == {"layers": [7], "switch": "video", "value": False} and ops[4][1]["addToComp"] is True
    assert ("prop.set", {"layer": 1, "path": "effects/#1/textureLayer", "value": 7}) in ops
    assert ops[:3] == ec.picture_ops(SRC, 30, 270, 480)  # the same prefix the layer id was read from


def test_masks_cut_the_clip_before_the_effect_and_it_is_not_flattened_over_black():
    drawn = ir.Mask(shape="ellipse", box=BOX)
    ops = ec.filter_ops("ec.stylize.glow", SRC, 30, 270, 480, masks=[drawn])
    assert cmds(ops).index("layer.addMask") < cmds(ops).index("effect.apply") and "layer.newSolid" not in cmds(ops)
    assert ops[cmds(ops).index("layer.addMask")][1] == {"layer": 1, "shape": "ellipse", "rect": [67.5, 120.0, 135.0, 240.0]}


def test_only_a_plain_ellipse_or_rectangle_is_written():
    kept = [ir.Mask(shape="rect", box=BOX), ir.Mask(shape="ellipse", box=BOX)]
    dropped = [ir.Mask(shape="polygon", points=[(0, 0), (1, 0), (1, 1)]), ir.Mask(shape="ellipse", box=BOX, inverted=True),
               ir.Mask(shape="ellipse", box=BOX, mode="subtract"), ir.Mask(shape="ellipse")]
    assert [p["shape"] for _, p in ec.mask_ops(kept + dropped, 100, 100)] == ["rect", "ellipse"]


def test_the_layer_table_knows_texturize_and_every_entry_is_a_list_of_paths():
    table = ec.layer_params()
    assert table["ec.stylize.texturize"] == ["textureLayer"]
    assert all(k.startswith("ec.") and v and all(isinstance(x, str) for x in v) for k, v in table.items())


def test_the_picture_id_is_none_without_the_binary(monkeypatch):
    monkeypatch.setattr(ec, "cli", lambda: None)
    assert ec.picture_uid(SRC, 30, 270, 480) is None


def test_the_layer_table_reads_effect_list():
    from tools.ec_layer_params import from_effect_list
    got = from_effect_list([{"id": "a", "params": [{"id": "map", "type": "layer"}, {"id": "x", "type": "scalar"}]}, {"id": "b", "params": [{"id": "x", "type": "scalar"}]}])
    assert got == {"a": ["map"]}
