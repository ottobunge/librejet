"""Tests for the tools.  The Solidcraft tests run only when solidcraft-cli is available."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))

import cad_build  # noqa: E402
import profile as profile_tool  # noqa: E402
import sc  # noqa: E402
import step_planes as sp  # noqa: E402

try:
    CLI = sc.find_cli()
except RuntimeError:
    CLI = None

needs_cli = pytest.mark.skipif(CLI is None, reason="solidcraft-cli not available")


def tool(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "LP_REPO_ROOT": str(repo)}
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)


# ---- sc --------------------------------------------------------------------
@needs_cli
def test_find_cli_honours_the_environment():
    assert sc.find_cli() == CLI  # resolves to a real binary
    assert CLI and Path(CLI).is_file()


@needs_cli
def test_cli_reports_its_version():
    assert sc.version().startswith("solidcraft-cli ")


@needs_cli
def test_run_builds_saves_and_exports(tmp_path):
    commands = [
        {"command": "file.new", "params": {"name": "block"}},
        {"command": "parameters.add", "params": {"name": "L", "expression": "30 mm"}},
        {"command": "solid.box", "params": {"length": "L", "width": "L", "height": "10 mm", "body_name": "Block"}},
    ]
    out = tmp_path / "x.step"
    design = tmp_path / "x.design.json"
    sc.run(commands, label="block", save=design, outs=[out])
    assert design.exists() and out.exists() and out.stat().st_size > 0
    measured = sc.eval_design(design)
    assert measured["body_count"] == 1
    size = [round(b - a, 3) for a, b in zip(measured["bodies"][0]["bbox"]["min"], measured["bodies"][0]["bbox"]["max"])]
    assert size == [30.0, 30.0, 10.0]


@needs_cli
def test_run_failure_names_the_step(tmp_path):
    commands = [
        {"command": "file.new", "params": {"name": "broken"}},
        {"command": "solid.extrude", "params": {"distance": "10 mm"}},  # nothing to extrude
    ]
    with pytest.raises(sc.CadError) as info:
        sc.run(commands, label="broken.json", save=tmp_path / "never.design.json")
    assert "broken.json" in str(info.value) and "step" in str(info.value)
    assert not (tmp_path / "never.design.json").exists()  # a failed step writes nothing


@needs_cli
def test_snapshot_writes_a_picture(tmp_path):
    commands = [
        {"command": "file.new", "params": {"name": "cylinder"}},
        {"command": "solid.cylinder", "params": {"diameter": "40 mm", "height": "40 mm", "body_name": "Cyl"}},
    ]
    design = tmp_path / "cyl.design.json"
    sc.run(commands, label="cylinder", save=design)
    shot = sc.snapshot(design, tmp_path / "nested" / "cyl.png", width=320, height=240, view="front")
    assert Path(shot["path"]).exists() and shot["path"].endswith(".png") and shot["bytes"] > 500


@needs_cli
def test_snapshot_accepts_a_camera_and_a_section(tmp_path):
    commands = [
        {"command": "file.new", "params": {"name": "box"}},
        {"command": "solid.box", "params": {"length": "40 mm", "width": "20 mm", "height": "10 mm"}},
    ]
    design = tmp_path / "box.design.json"
    sc.run(commands, label="box", save=design)
    shot = sc.snapshot(
        design,
        tmp_path / "box.png",
        camera={"target": [0, 0, 0], "yaw": 0.6, "pitch": 0.4, "distance": 120},
        section="z=0",
    )
    assert Path(shot["path"]).exists()


def _png(rows: list) -> bytes:
    """An 8-bit RGBA PNG from a list of rows of RGBA tuples."""
    raw = b"".join(b"\x00" + bytes(channel for pixel in row for channel in pixel) for row in rows)
    chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    header = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_a_picture_of_nothing_is_not_a_picture(tmp_path):
    same, mixed = tmp_path / "same.png", tmp_path / "mixed.png"
    same.write_bytes(_png([((0, 0, 0, 64),) * 4] * 3))
    mixed.write_bytes(_png([((0, 0, 0, 64),) * 4, ((9, 9, 9, 64),) * 4, ((0, 0, 0, 64),) * 4]))
    assert sc.flat_picture(same) and not sc.flat_picture(mixed)
    with pytest.raises(OSError):
        sc.flat_picture(tmp_path / "missing.png")


# ---- cad_build -------------------------------------------------------------
def test_build_token_substitution():
    doc = {
        "commands": [
            {"command": "component.insert_design", "params": {"path": "$BUILD/parts/a/x.design.json"}},
            {"command": "appearance.assign", "params": {"bodies": ["$BUILD"], "color": "#112233"}},
        ]
    }
    out = cad_build.substitute(doc)
    assert out["commands"][0]["params"]["path"] == str(cad_build.DESIGNS) + "/parts/a/x.design.json"
    assert out["commands"][1]["params"]["bodies"] == ["$BUILD"]  # only a leading token is a path


def test_profile_tokens_come_from_the_machine_profile():
    doc = {
        "commands": [
            {"command": "parameters.add", "params": {"name": "PILOT", "expression": "${standards.nema17.pilot_diameter} mm"}},
            {"command": "solid.box", "params": {"length": "${frame.width}", "width": "${frame.depth}", "height": 10}},
            {"command": "solid.box", "params": {"length": "2 * ${frame.width} mm"}},
        ]
    }
    values = {"standards": {"nema17": {"pilot_diameter": 22.0}}, "frame": {"width": 420, "depth": 400.5}}
    out = cad_build.substitute(doc, values)
    assert out["commands"][0]["params"]["expression"] == "22.0 mm"
    assert out["commands"][1]["params"] == {"length": "420", "width": "400.5", "height": 10}  # numbers that are not strings stay numbers
    assert out["commands"][2]["params"]["length"] == "2 * 420 mm"


def test_profile_token_must_exist():
    with pytest.raises(sc.CadError) as caught:
        cad_build.substitute({"a": "${nope}"}, {"frame": {"width": 1}})
    assert "nope" in str(caught.value)


def test_profile_token_cannot_name_a_group():
    with pytest.raises(sc.CadError):
        cad_build.substitute({"a": "${frame}"}, {"frame": {"width": 1}})


def test_build_plan_builds_every_profile(tmp_path):
    """A script that reads the profile is built once per machine; one that does not is built once."""
    shared = tmp_path / "vendor.json"
    shared.write_text(json.dumps({"commands": [{"command": "file.new", "params": {"name": "v"}}]}), encoding="utf-8")
    sized = tmp_path / "box.json"
    sized.write_text(json.dumps({"commands": [{"command": "parameters.add", "params": {"name": "W", "expression": "${width} mm"}}]}), encoding="utf-8")
    todo = [("vendor", shared), ("parts", sized)]
    plan = cad_build.build_plan(todo, [("a", {"width": 10}), ("b", {"width": 20})])
    assert [(profile, Path(script).name) for profile, _, script in plan] == [
        ("a", "vendor.json"),
        ("a", "box.json"),
        ("b", "box.json"),
    ]


def test_a_build_without_a_profile_covers_every_machine():
    """No machine may go stale because nobody named it: the default build lists every profile under profiles/."""
    every = cad_build.all_profiles(None)
    assert [name for name, _ in every] == profile_tool.names() and len(every) >= 2
    assert all(values["profile"] == name for name, values in every)  # each one is its own merged profile
    assert [name for name, _ in cad_build.all_profiles("profiles/librejet-a4-cmyk.yaml")] == ["librejet-a4-cmyk"]


def test_repeat_makes_one_command_per_copy():
    doc = {
        "commands": [
            {"repeat": {"count": "${heads.count}", "commands": [{"command": "body.rename", "params": {"body": "b", "name": "head_${i}"}}]}},
            {"command": "inspect.measure", "params": {}},
        ]
    }
    out = cad_build.substitute(doc, {"heads": {"count": 3}})
    assert [c["params"].get("name") for c in out["commands"]] == ["head_0", "head_1", "head_2", None]


def test_repeat_count_must_be_whole():
    with pytest.raises(sc.CadError) as caught:
        cad_build.substitute({"commands": [{"repeat": {"count": "1.5", "commands": []}}]}, {})
    assert "whole number" in str(caught.value)
    assert cad_build.substitute({"commands": [{"repeat": {"count": 0, "commands": [{"command": "x", "params": {}}]}}]}, {}) == {"commands": []}


def test_checks_keep_parameter_values_and_unallowed_touching_pairs():
    commands = [
        {"command": "parameters.list", "params": {}},
        {"command": "inspect.interference", "params": {}},
    ]
    hit = {"volume_mm3": 12.3456, "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]}}
    results = {
        "results": [
            {"parameters": [{"name": "PITCH", "value": 22.4, "unit": "mm"}]},
            {
                "budget_exceeded": False,
                "interferences": [
                    {**hit, "a": "hp45_body", "b": "hp45_nozzle_assembly"},
                    {**hit, "a": "carriage", "b": "hp45_body (2)"},
                ],
            },
        ]
    }
    checks = cad_build.read_checks(commands, results, [["hp45_nozzle_assembly", "hp45_body"]])
    assert checks["parameters"] == {"PITCH": [22.4, "mm"]}
    assert checks["interference"]["count"] == 1 and checks["interference"]["pairs"][0]["b"] == "hp45_body (2)"
    assert checks["aligned"]
    assert cad_build.read_checks(commands, {"results": []}, []) == {"parameters": None, "interference": None, "aligned": False}


def test_checks_keep_the_inspection_a_touching_pair_was_found_in():
    # One design looked at three times: as drawn, let down, and put back. Only the middle look
    # finds a clash: the report counts it once and says which look found it.
    inspect = {"command": "inspect.interference", "params": {}}
    hit = {"volume_mm3": 0.025, "bbox": {"min": [0, 8.9, 0], "max": [0.5, 9.4, 0.1]}}
    commands = [
        {"command": "parameters.change", "params": {"changes": {"DROP": "LIFT"}}},
        inspect,
        inspect,
        inspect,
        {"command": "parameters.list", "params": {}},
    ]
    results = {
        "results": [
            {},
            {"budget_exceeded": False, "interferences": []},
            {"budget_exceeded": False, "interferences": [{**hit, "a": "wiper_blade_0", "b": "hp45_body"}]},
            {"budget_exceeded": False, "interferences": [{**hit, "a": "hp45_body", "b": "hp45_nozzle_assembly"}]},
            {"parameters": [{"name": "DROP", "value": 0.0, "unit": "mm"}]},
        ]
    }
    checks = cad_build.read_checks(commands, results, [["hp45_body", "hp45_nozzle_assembly"]])
    assert checks["interference"]["inspections"] == 3 and checks["interference"]["count"] == 1
    assert checks["interference"]["pairs"] == [
        {"check": 2, "a": "wiper_blade_0", "b": "hp45_body", "volume_mm3": 0.025, "bbox": hit["bbox"]}
    ]
    assert checks["parameters"] == {"DROP": [0.0, "mm"]}
    assert cad_build.read_checks([{"command": "x", "params": {}}], {"results": [{}]}, [])["interference"] is None


def test_tokens_reach_into_lists():
    script = {"commands": [{"command": "x", "params": {"c": "${heads.colour_hex[1]}", "n": "${heads.count}"}}]}
    out = cad_build.substitute(script, {"heads": {"colour_hex": ["#000", "#fff"], "count": 2}})
    assert out["commands"][0]["params"] == {"c": "#fff", "n": "2"}
    for values in ({"heads": {"colour_hex": ["#000"], "count": 2}}, {"heads": {"colour_hex": {"a": 1}, "count": 2}}):
        with pytest.raises(sc.CadError) as caught:
            cad_build.substitute(script, values)
        assert "heads.colour_hex[1]" in str(caught.value)


def test_a_repeat_inside_a_repeat_numbers_each_copy_and_its_commands():
    script = {
        "commands": [
            {
                "repeat": {
                    "count": 2,
                    "var": "b",
                    "commands": [{"repeat": {"count": 2, "var": "s", "commands": [{"command": "hole", "params": {"at": "${b}.${s}"}}]}}],
                }
            }
        ]
    }
    out = cad_build.substitute(script, {})
    assert [command["params"]["at"] for command in out["commands"]] == ["0.0", "0.1", "1.0", "1.1"]


def test_a_list_item_inside_a_repeat_names_its_copy():
    script = {
        "commands": [
            {"repeat": {"count": "${heads.count}", "var": "k", "commands": [{"command": "paint", "params": {"colour": "${heads.colour_hex[${k}]}"}}]}}
        ]
    }
    values = {"heads": {"colour_hex": ["#000000", "#ffffff"], "count": 2}}
    out = cad_build.substitute(script, values)
    assert [command["params"]["colour"] for command in out["commands"]] == ["#000000", "#ffffff"]
    assert cad_build.substitute(script) == script  # no profile: nothing is expanded


def test_profile_get_indexes_lists():
    assert profile_tool.get({"heads": {"inks": ["C", "M"]}}, "heads.inks[1]") == "M"
    with pytest.raises(SystemExit) as caught:
        profile_tool.get({"heads": {"inks": ["C"]}}, "heads.inks[2]")
    assert "stuck at 'inks[2]'" in str(caught.value)


def test_vendor_model_is_a_confidence_the_validator_accepts():
    assert "vendor model" in profile_tool.CONFIDENCE


def test_every_cad_script_resolves_under_every_profile():
    """CAD scripts take their numbers from the profile, so no script may name a key that a profile lacks."""
    repo = TOOLS.parent
    if not (repo / "cad").is_dir() or not (repo / "profiles").is_dir():
        pytest.skip("the repository has no CAD scripts or profiles yet")
    for name in profile_tool.names():
        values = profile_tool.load(name)
        for kind in cad_build.KINDS:
            for script in cad_build.scripts(kind):
                cad_build.substitute(cad_build.sidecar(script)["commands"], values, str(script))


PLATE = [
    {"command": "file.new", "params": {"name": "plate"}},
    {"command": "parameters.add", "params": {"name": "T", "expression": "6 mm"}},
    {"command": "sketch.create", "params": {"plane": "XY", "name": "PlateSketch"}},
    {
        "command": "sketch.draw.dimensioned",
        "params": {
            "command": "sketch.rectangle.center",
            "params": {"center": [0, 0], "corner": [40, 25]},
            "dimensions": {"width": "80 mm", "height": "50 mm"},
        },
    },
    {"command": "sketch.finish", "params": {}},
    {"command": "solid.extrude", "params": {"distance": "T", "name": "Plate"}},
]


def mini_repo(tmp_path: Path) -> Path:
    (tmp_path / "cad" / "parts" / "frame").mkdir(parents=True)
    (tmp_path / "cad" / "assemblies").mkdir(parents=True)
    (tmp_path / "cad" / "parts" / "frame" / "plate.json").write_text(json.dumps({"commands": PLATE, "part_number": "T-0001"}))
    (tmp_path / "cad" / "assemblies" / "stack.json").write_text(
        json.dumps(
            {
                "commands": [
                    {"command": "file.new", "params": {"name": "stack"}},
                    {
                        "command": "component.insert_design",
                        "params": {"path": "$BUILD/parts/frame/plate.design.json", "translate": [0, 0, 0]},
                    },
                    {
                        "command": "component.insert_design",
                        "params": {"path": "$BUILD/parts/frame/plate.design.json", "translate": [0, 0, 20]},
                    },
                ],
                "views": [{"name": "cut", "section": "y=0"}],
            }
        )
    )
    return tmp_path


def test_a_design_that_reads_the_profile_is_built_under_its_own_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(cad_build, "BUILD", tmp_path)
    monkeypatch.setattr(cad_build, "DESIGNS", tmp_path / "designs")
    carriage = cad_build.ROOT / "cad" / "parts" / "motion" / "carriage.json"
    vendor = cad_build.ROOT / "cad" / "vendor" / "hp45.json"
    assert cad_build.reads_profile(cad_build.sidecar(carriage)["commands"])
    assert not cad_build.reads_profile(cad_build.sidecar(vendor)["commands"])
    # a mono carriage and a CMYK one differ: each machine keeps its own; a vendor envelope is shared
    assert cad_build.report_key("parts", carriage, "librejet-a4-cmyk") == "librejet-a4-cmyk/parts/motion/carriage.design.json"
    assert cad_build.report_key("vendor", vendor, "librejet-a4-cmyk") == "vendor/hp45.design.json"
    assert cad_build.report_key("parts", carriage, "none") == "parts/motion/carriage.design.json"  # no profiles: one directory


def test_build_token_prefers_the_profile_build_then_the_shared_one(tmp_path, monkeypatch):
    shared, mine = tmp_path / "designs", tmp_path / "designs" / "librejet-a4-cmyk"
    monkeypatch.setattr(cad_build, "DESIGNS", shared)
    monkeypatch.setattr(cad_build, "OUT", mine)
    for folder in (shared / "vendor", mine / "parts" / "motion"):
        folder.mkdir(parents=True)
    (shared / "vendor" / "hp45.design.json").write_text("{}")
    found: list = []
    paths = ["$BUILD/vendor/hp45.design.json", "$BUILD/parts/motion/carriage.design.json"]
    assert cad_build.substitute(paths, {}, "a", found) == [
        str(shared / "vendor" / "hp45.design.json"),
        str(mine / "parts" / "motion" / "carriage.design.json"),
    ]
    assert [path.name for path in found] == ["hp45.design.json", "carriage.design.json"]


def test_an_assembly_whose_part_is_not_built_fails_before_the_kernel_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(cad_build, "ROOT", tmp_path)
    monkeypatch.setattr(cad_build, "BUILD", tmp_path / "build")
    monkeypatch.setattr(cad_build, "DESIGNS", tmp_path / "build" / "designs")
    script = tmp_path / "cad" / "assemblies" / "stack.json"
    script.parent.mkdir(parents=True)
    script.write_text(json.dumps({"commands": [{"command": "component.insert_design", "params": {"path": "$BUILD/parts/frame/plate.design.json"}}]}))
    with pytest.raises(sc.CadError, match=r"stack\.json: not built: build/designs/parts/frame/plate\.design\.json; build the designs"):
        cad_build.build_one("assemblies", script, {"designs": {}}, {}, "none")


@needs_cli
def test_cad_build_builds_a_mini_repository(tmp_path):
    repo = mini_repo(tmp_path)
    done = tool(repo, str(TOOLS / "cad_build.py"), "all")
    assert done.returncode == 0, done.stderr
    report = json.loads((repo / "build" / "cad-report.json").read_text())
    assert sorted(report["designs"]) == ["assemblies/stack.design.json", "parts/frame/plate.design.json"]
    plate = report["designs"]["parts/frame/plate.design.json"]
    assert plate["part_number"] == "T-0001" and plate["body_count"] == 1 and plate["closed"]
    assert plate["size_mm"] == [80.0, 50.0, 6.0] and plate["mass_g"] > 0 and plate["stl"].endswith(".stl")
    stack = report["designs"]["assemblies/stack.design.json"]
    assert stack["stl"] is None and stack["body_count"] == 2
    for key in ("design", "step", "stl"):
        if stack[key] or plate[key]:
            assert (repo / stack[key]).exists() if key != "stl" else True
    assert (repo / plate["stl"]).exists() and (repo / stack["step"]).exists()


@needs_cli
def test_cad_build_reports_a_broken_script(tmp_path):
    repo = mini_repo(tmp_path)
    (repo / "cad" / "parts" / "frame" / "bad.json").write_text(
        json.dumps({"commands": [{"command": "file.new", "params": {"name": "bad"}}, {"command": "solid.extrude", "params": {"distance": "1 mm"}}]})
    )
    done = tool(repo, str(TOOLS / "cad_build.py"), "parts")
    assert done.returncode == 1
    report = json.loads((repo / "build" / "cad-report.json").read_text())
    assert report["failures"] == 1 and "bad.json" in report["errors"][0]["script"]
    assert "parts/frame/plate.design.json" in report["designs"]  # the good one still built


@needs_cli
def test_cad_build_keeps_what_earlier_runs_built(tmp_path):
    repo = mini_repo(tmp_path)
    build = str(TOOLS / "cad_build.py")
    assert tool(repo, build, "parts").returncode == 0
    done = tool(repo, build, "assemblies")
    assert done.returncode == 0, done.stderr
    report = json.loads((repo / "build" / "cad-report.json").read_text())
    assert sorted(report["designs"]) == ["assemblies/stack.design.json", "parts/frame/plate.design.json"]
    assert {entry["profile"] for entry in report["designs"].values()} == {None}  # token-free scripts are shared
    (repo / "cad" / "parts" / "frame" / "plate.json").unlink()
    assert tool(repo, build, "assemblies").returncode == 0
    report = json.loads((repo / "build" / "cad-report.json").read_text())
    assert sorted(report["designs"]) == ["assemblies/stack.design.json"]  # a deleted script leaves the index


@needs_cli
def test_render_check_produces_pictures(tmp_path):
    repo = mini_repo(tmp_path)
    assert tool(repo, str(TOOLS / "cad_build.py"), "all").returncode == 0
    done = tool(repo, str(TOOLS / "render_check.py"), "all", "--width", "320", "--height", "240")
    assert done.returncode == 0, done.stderr
    renders = repo / "docs" / "renders"
    assert (renders / "parts-frame-plate.png").exists()
    for view in ("iso", "front", "right", "top", "cut"):
        assert (renders / "stack" / f"{view}.png").exists(), view
    for view in ("iso", "cut"):
        assert not sc.flat_picture(renders / "stack" / f"{view}.png"), view


def test_a_view_takes_its_cutting_plane_from_the_designs_parameters():
    import render_check

    values = {"Y0": -29.7, "STOP": 59.8}
    assert render_check.resolve("y={Y0}", values) == "y=-29.7"
    assert render_check.resolve("z={STOP} + 3 / 2", values) == "z=61.3"
    assert render_check.resolve("x=2 * ({Y0} + 9.9),flip", values) == "x=-39.6,flip"
    with pytest.raises(sc.CadError, match="names parameter 'NOPE'"):
        render_check.resolve("y={NOPE}", values)
    with pytest.raises(sc.CadError, match="not a number"):
        render_check.resolve("y={Y0} and 1", values)


def test_render_check_writes_each_picture_once_per_view(tmp_path):
    import render_check

    entry = {"kind": "assemblies", "script": "cad/assemblies/stack.json", "profile": "mono", "design": "build/x.design.json", "checks": {"parameters": {"Y0": [-29.7, "mm"]}}}
    (tmp_path / "cad" / "assemblies").mkdir(parents=True)
    (tmp_path / "cad" / "assemblies" / "stack.json").write_text(
        json.dumps({"views": [{"name": "cut", "section": "y={Y0}", "view": "front"}, {"name": "back"}, {"name": "hero"}]})
    )
    taken: list = []

    def fake_snapshot(design, out, **kwargs):
        taken.append((Path(out).relative_to(tmp_path), kwargs))
        return {"path": str(out)}

    monkey = pytest.MonkeyPatch()
    monkey.setattr(render_check, "ROOT", tmp_path)
    monkey.setattr(render_check, "RENDERS", tmp_path / "docs" / "renders")
    monkey.setattr(render_check.sc, "snapshot", fake_snapshot)
    try:
        render_check.render_assembly(entry, 320, 240)
    finally:
        monkey.undo()
    assert [where.name for where, _ in taken] == ["iso.png", "front.png", "right.png", "top.png", "cut.png", "back.png", "hero.png"]
    assert all(where.parent.parent.name == "mono" and where.parent.name == "stack" for where, _ in taken)
    views = [{key: value for key, value in options.items() if key != "width" and key != "height"} for _, options in taken]
    assert views[4:] == [{"view": "front", "section": "y=-29.7"}, {"view": "back"}, {"view": "iso"}]
    assert views[:1] == [{"view": "iso"}]


# ---- profile ---------------------------------------------------------------
def profile_repo(tmp_path: Path) -> Path:
    (tmp_path / "profiles" / "includes").mkdir(parents=True)
    (tmp_path / "profiles" / "standards" / "inkjet").mkdir(parents=True)
    (tmp_path / "profiles" / "default").write_text("mono\n")
    (tmp_path / "profiles" / "includes" / "frame-a4.yaml").write_text(
        "frame:\n  width: 360\n  depth: 300\nkinematics: {}\n"
    )
    (tmp_path / "profiles" / "standards" / "inkjet" / "hp-test.yaml").write_text(
        "nozzles:\n  rows: 1\n  count: 12\n  confidence: datasheet\n  source: https://example.org/datasheet\n"
    )
    (tmp_path / "profiles" / "mono.yaml").write_text(
        "includes: [frame-a4]\nstandards: [hp-test]\n"
        "machine:\n  name: test\n  variant: mono\n  resolution_dpi: [96, 96]\n"
        "frame:\n  depth: 320\n"
        "media:\n  width: 210\n  confidence: assumption\n"
    )
    return tmp_path


def test_profile_merges_includes_and_standards(tmp_path):
    repo = profile_repo(tmp_path)
    assert tool(repo, str(TOOLS / "profile.py"), "list").stdout.split() == ["mono"]
    shown = tool(repo, str(TOOLS / "profile.py"), "show", "--json")
    assert shown.returncode == 0, shown.stderr
    doc = json.loads(shown.stdout)
    assert doc["profile"] == "mono"
    assert doc["frame"] == {"width": 360, "depth": 320}  # include merged, own key wins
    assert doc["standards"]["hp-test"]["nozzles"]["count"] == 12
    got = tool(repo, str(TOOLS / "profile.py"), "get", "standards.hp-test.nozzles.rows")
    assert got.stdout.strip() == "1"
    assert tool(repo, str(TOOLS / "profile.py"), "validate").returncode == 0
    mm = json.loads(tool(repo, str(TOOLS / "profile.py"), "mm", "mono", "384", "192").stdout)
    assert mm == {"width_mm": 101.6, "height_mm": 50.8}
    assert tool(repo, str(TOOLS / "profile.py"), "get", "nope").returncode != 0


def test_profile_validate_names_problems(tmp_path):
    repo = profile_repo(tmp_path)
    (repo / "profiles" / "bad.yaml").write_text(
        "standards: [hp-test]\nmachine: {name: x}\n"
        "thing: {size: 5, confidence: guess, source: book}\n"
        "other: {size: 6, confidence: datasheet}\n"
    )
    done = tool(repo, str(TOOLS / "profile.py"), "validate", "bad")
    assert done.returncode == 1
    assert "confidence 'guess'" in done.stdout and "needs a source" in done.stdout and "missing machine.variant" in done.stdout
    assert profile_tool.px_to_mm(4961, 600) == 210.0157  # A4 width at 600 dpi


# ---- gen_hp45_geometry -----------------------------------------------------


def a_face(axis: str, lo: tuple, hi: tuple) -> sp.Face:
    """A rectangle of a synthetic cartridge body on the plane axis = lo[axis]."""
    return sp.Face("Cut-Extrude", "PLANE", lo, hi, 4, 0)


def a_body() -> list:
    """Enough of an HP45 body for the holder rules: x across, y up from the feet, z along the body."""
    return [
        a_face("Y", (-9.4, 13.7, 22.0), (9.4, 13.7, 46.8)),  # the underside
        a_face("Y", (-3.5, 9.7, 19.0), (3.5, 9.7, 26.5)),  # a boss hanging below it, in front
        a_face("Y", (-9.4, 0.0, 0.0), (9.4, 0.0, 19.0)),  # the feet
        a_face("Z", (-9.4, 26.7, 59.8), (9.4, 78.7, 59.8)),  # the face that looks back along the body
        a_face("Z", (-9.4, 26.7, 68.498), (9.4, 78.7, 68.498)),  # the far end of the body
        a_face("X", (-3.4, 25.7, 59.761), (-3.4, 31.0, 63.2)),  # a hook standing behind that face
        a_face("Y", (-6.9, 76.314, 55.038), (-4.9, 76.314, 67.558)),  # a rib behind it, near the top
        a_face("X", (-1.0, 79.5, -0.5), (-1.0, 87.2, 0.0)),  # the tab at the contact end
    ]


def test_holder_finds_where_a_carriage_may_rest_and_stop_a_cartridge():
    import gen_hp45_geometry as gg

    got = gg.holder(a_body())
    assert got["rests_on"] == {"y": 13.7, "z": [22.0, 46.8]}
    assert got["hangs_below"] == [{"x": [-3.5, 3.5], "y": [9.7, 9.7], "z": [19.0, 26.5]}]
    assert got["shelf_from_z"] == 26.5
    assert got["stop_face"] == {"z": 59.8, "y": [26.7, 78.7]}
    assert got["beyond_the_stop"] == [
        {"x": [-3.4, -3.4], "y": [25.7, 31.0], "z": [59.761, 63.2]},
        {"x": [-6.9, -4.9], "y": [76.314, 76.314], "z": [55.038, 67.558]},
    ]
    assert got["stop_window_y"] == [31.0, 76.314]  # above the hook and below the rib
    assert got["front_tab"]["x"] == [-1.0, -1.0]
    assert got["far_z"] == 68.498
    assert got["underside_groove"] is None  # nothing is cut up into this underside
    assert got["clamp_slope"] is None  # and nothing is asked for


def test_step_points_follow_the_loop_whatever_order_the_edges_come_in():
    a, b, c, d = [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]
    edges = [[a, b], [a, c], [d, c], [b, d]]
    walked = sp._walk(edges)
    assert walked == [a, b, b, d, d, c, a, c]  # round the square a-b-d-c-a; an edge listed the other way adds a spur
    assert sorted(walked) == sorted(p for e in edges for p in e)  # and keeps every point
    assert sp._walk([[a], [c, d]]) == [a, c, d]  # a lone point and a pair nothing joins it to


def test_holder_counts_the_slanted_and_curved_faces_that_stand_in_the_way():
    """Ramps, rounds and bevels lie on no axis, yet they still block a shelf, a stop and a clamp."""
    import gen_hp45_geometry as gg

    body = a_body() + [a_face("Y", (-8.9, 13.2, 27.5), (-4.9, 13.2, 30.5))]  # the floor of a groove in the underside
    ramp = sp.Face("Cut-Extrude", "PLANE", (-9.4, 13.2, 30.5), (-4.4, 13.7, 31.0), 4, 9)  # the groove's back ramp
    round_ = sp.Face("Cut-Extrude", "CYLINDRICAL_SURFACE", (-9.4, 74.7, 59.8), (9.4, 81.763, 68.03), 8, 10)
    bevel = sp.Face("Cut-Extrude", "PLANE", (-9.4, 82.987, 66.112), (9.4, 89.542, 68.498), 4, 11)

    def corners(face: sp.Face) -> list:
        low, high = (face.lo[0], face.lo[1], face.hi[2]), (face.hi[0], face.hi[1], face.lo[2])
        return [low, (face.hi[0], low[1], low[2]), high, (face.lo[0], high[1], high[2])]

    got = gg.holder(body, [ramp, round_, bevel], corners)
    assert got["shelf_from_z"] == 31.0  # the ramp is the last thing under the underside, not the boss
    assert got["hangs_below"] == [  # which is still told apart from the flat faces a shelf may meet
        {"x": [-3.5, 3.5], "y": [9.7, 9.7], "z": [19.0, 26.5]},
        {"x": [-8.9, -4.9], "y": [13.2, 13.2], "z": [27.5, 30.5]},
    ]
    assert got["underside_groove"] == {"x": [-9.4, -4.4], "y": [13.2, 13.7], "z": [27.5, 31.0]}
    assert got["beyond_the_stop"] == [
        {"x": [-3.4, -3.4], "y": [25.7, 31.0], "z": [59.761, 63.2]},
        {"x": [-9.4, 9.4], "y": [74.7, 81.763], "z": [55.038, 68.03]},  # the round and the rib close one band
    ]
    assert got["stop_window_y"] == [31.0, 74.7]
    assert got["clamp_slope"] == {
        "y": [82.987, 89.542],
        "z": [66.112, 68.498],
        "normal": [0.0, 0.342, 0.9397],
        "tilt_deg": 20.001,  # the corners above are rounded copies, so the angle lands a thousandth off
    }
    with pytest.raises(gg.GeometryError, match="no bevel across the full thickness"):
        gg.holder(body, [ramp, round_], corners)
    with pytest.raises(gg.GeometryError, match="does not look back and up"):
        gg.holder(body, [ramp, round_, bevel], lambda face: [face.lo, (face.lo[0], face.hi[1], face.lo[2]), face.hi])


def test_holder_stops_when_a_rule_finds_nothing():
    import gen_hp45_geometry as gg

    with pytest.raises(gg.GeometryError, match="no tall face looks back"):
        gg.holder([f for f in a_body() if f.axis != "Z" or f.lo[1] < 26.0])
    slab = a_face("X", (-6.9, 20.0, 59.9), (-6.9, 85.0, 67.0))  # a wall stands behind the whole stop face
    with pytest.raises(gg.GeometryError, match="no band of the stop face is free"):
        gg.holder(a_body() + [slab])


def test_hp45_standard_carries_what_the_vendor_model_says():
    """A CAD script names holder figures through the standard; the standard copies the model, never a keyboard."""
    repo = TOOLS.parent
    if not (repo / "heads/hp45/upstream/Ytec3D/HP45.STEP").is_file():
        pytest.skip("the vendor model is not in this checkout")
    done = subprocess.run([sys.executable, str(TOOLS / "gen_hp45_geometry.py"), "--check"], capture_output=True)
    assert done.returncode == 0, done.stderr.decode()
    model = json.loads((repo / "heads/hp45/geometry.json").read_text())
    standard = profile_tool._load_yaml(repo / "profiles/standards/inkjet/hp45.yaml")
    copied = {k: v for k, v in standard["holder"].items() if k not in ("confidence", "source")}
    assert copied == model["holder"]
    size = model["envelope"]["size"]
    assert (standard["envelope"]["width_mm"], standard["envelope"]["height_mm"]) == (size[0], size[1])
    assert standard["envelope"]["length_mm"] == size[2]
    assert standard["envelope"]["nozzle_plate_mm"] == model["nozzle_plate"]["size"][0::2]
