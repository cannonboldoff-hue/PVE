"""Write docs/ec_layer_params.json: for each EffectCraft effect, its settings of type `layer` (a texture, a map, a noise sample).

    .venv\\Scripts\\python -m tools.ec_layer_params

Why a file of its own: `effect.list` lists these as type `layer` with default null, and docs/capability.json (the settings table) has
none of them: ec_inventory read `props`, which shows only the `<name>LayerSource` enum beside each. An effect with an empty picker
draws nothing (texturize, bevel maps), so app/ec.py points every one of them at the shot itself (ec.filter_ops). Needs the EffectCraft binary."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ec  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "docs" / "ec_layer_params.json"


def from_effect_list(effects: list[dict]) -> dict[str, list[str]]:
    """{effect id: [setting path of type layer]} for the effects that have any."""
    out = {e["id"]: [p["id"] for p in e["params"] if p["type"] == "layer"] for e in effects}
    return {k: v for k, v in sorted(out.items()) if v}


if __name__ == "__main__":
    exe = ec.cli()
    if exe is None:
        raise SystemExit("no EffectCraft binary")
    r = subprocess.run([str(exe), "exec", "effect.list"], capture_output=True, text=True, encoding="utf-8", timeout=120, check=True)
    table = from_effect_list(json.loads(r.stdout))
    OUT.write_text(json.dumps(table, indent=1) + chr(10), encoding="utf-8")
    print(f"{len(table)} effects with a layer setting, {sum(map(len, table.values()))} settings -> {OUT.name}")
