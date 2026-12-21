"""Tests for the job: the frame sequence the printer is sent."""
from __future__ import annotations

import pytest

import pages
from librejet.job import build_job
from librejet.lpw1 import lpw1
from librejet.raster import load_pbm


def capabilities(machine) -> dict:
    """The printer's capabilities, as the reference vectors hold them."""
    return {
        "protocol": 1,
        "model": machine.name,
        "serial": "LJ-000001",
        "firmware": {"name": "lpfw", "version": "0.1.0"},
        "kind": machine.kind,
        "colors": [list(colours) for colours in machine.colour_sets],
        "planes": list(machine.inks),
        "dpi": list(machine.dpi),
        "swath": {"kind": "raster", "rows": machine.swath_rows},
        "page": {"width_px": machine.page_width_px, "height_px": machine.page_height_px},
        "printable": {
            "x0": 0,
            "y0": 0,
            "width": machine.page_width_px,
            "height": machine.page_height_px,
        },
        "bits_per_pixel": 1,
        "planes_interleaved": True,
        "trays": [{"id": tray} for tray in machine.trays],
        "duplex": False,
    }


def a_page(machine, tmp_path, name="page.pbm", ink_rows=(5,)):
    """A page of the size the machine prints, with a few rows of ink."""
    path = pages.blank_page(
        tmp_path / name, machine.page_width_px, machine.page_height_px, ink_rows=ink_rows
    )
    return load_pbm(path)


def test_the_mono_job_is_the_frame_sequence_the_printer_expects(mono, tmp_path):
    job = build_job(mono, {"K": a_page(mono, tmp_path)})
    frames = list(lpw1.iter_frames(job.stream()))
    names = [frame.name for frame in frames]
    assert names[0] == "JOB_START"
    assert names[1] == "PAGE"
    assert names[-2:] == ["JOB_END", "COMMIT"]
    assert names[2:-2] == ["SWATH"] * 24  # 7016 rows in swaths of 300
    assert [lpw1.decode_body(frame.type, frame.payload)["job_id"] for frame in frames] == [1] * len(
        frames
    )


def test_the_page_header_of_the_mono_job(mono, tmp_path):
    job = build_job(mono, {"K": a_page(mono, tmp_path)})
    frames = list(lpw1.iter_frames(job.stream()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert body["width_px"] == 4961
    assert body["height_px"] == 7016
    assert body["plane_set"] == lpw1.PLANE_SET_K
    assert body["plane_count"] == 1
    assert body["side"] == lpw1.SIDE_FRONT
    assert body["tray"] == 1
    assert body["job_id"] == 1 and body["page_no"] == 1


def test_the_swaths_of_the_mono_job_cover_the_page(mono, tmp_path):
    job = build_job(mono, {"K": a_page(mono, tmp_path)})
    frames = list(lpw1.iter_frames(job.stream()))
    swaths = [lpw1.decode_body(lpw1.T_SWATH, frame.payload) for frame in frames[2:-2]]
    assert swaths[0]["row"] == 0
    assert swaths[-1]["row"] + swaths[-1]["rows"] == 7016
    for index, swath in enumerate(swaths):
        if index:
            assert swath["row"] == swaths[index - 1]["row"] + swaths[index - 1]["rows"]
        assert swath["rows"] <= 300
        assert len(swath["data"]) == swath["rows"] * swath["plane_count"] * swath["row_bytes"]


def test_the_cmyk_job_carries_four_planes(cmyk, tmp_path):
    planes = {
        ink: a_page(cmyk, tmp_path, f"{ink}.pbm", ink_rows=(5,)) for ink in ("K", "C", "M", "Y")
    }
    job = build_job(cmyk, planes)
    frames = list(lpw1.iter_frames(job.stream()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert body["plane_set"] == lpw1.PLANE_SET_CMYK
    assert body["plane_count"] == 4
    swath = lpw1.decode_body(lpw1.T_SWATH, frames[2].payload)
    assert swath["plane_count"] == 4
    assert len(swath["data"]) == swath["rows"] * 4 * swath["row_bytes"]


def test_every_plane_lands_in_its_own_place_in_the_swath(cmyk, tmp_path):
    """The planes of a swath follow each other, row by row, in the protocol's order."""
    planes = {}
    for index, ink in enumerate(("K", "C", "M", "Y")):
        planes[ink] = a_page(cmyk, tmp_path, f"{ink}.pbm", ink_rows=(3 + index,))
    job = build_job(cmyk, planes)
    frames = list(lpw1.iter_frames(job.stream()))
    swath = lpw1.decode_body(lpw1.T_SWATH, frames[2].payload)
    row_bytes = swath["row_bytes"]
    for index, ink in enumerate(("K", "C", "M", "Y")):
        for row in range(swath["rows"]):
            offset = (row * 4 + index) * row_bytes
            chunk = swath["data"][offset : offset + row_bytes]
            assert chunk == planes[ink].rows[row]


def test_the_frames_of_a_job_pass_the_protocol_rules(mono, cmyk, tmp_path):
    caps = capabilities(mono)
    lpw1.validate_capabilities(caps)
    job = build_job(mono, {"K": a_page(mono, tmp_path)})
    page = None
    for frame in lpw1.iter_frames(job.stream()):
        body = lpw1.decode_body(frame.type, frame.payload)
        if frame.type == lpw1.T_PAGE:
            lpw1.validate_page(body, caps)
            page = body
        elif frame.type == lpw1.T_SWATH:
            lpw1.validate_swath(body, page)

    caps = capabilities(cmyk)
    lpw1.validate_capabilities(caps)
    planes = {ink: a_page(cmyk, tmp_path, f"{ink}.pbm") for ink in ("K", "C", "M", "Y")}
    job = build_job(cmyk, planes)
    page = None
    for frame in lpw1.iter_frames(job.stream()):
        body = lpw1.decode_body(frame.type, frame.payload)
        if frame.type == lpw1.T_PAGE:
            lpw1.validate_page(body, caps)
            page = body
        elif frame.type == lpw1.T_SWATH:
            lpw1.validate_swath(body, page)


def test_a_page_of_the_wrong_size_is_refused(mono, tmp_path):
    page = load_pbm(pages.blank_page(tmp_path / "small.pbm", 100, 100))
    with pytest.raises(ValueError):
        build_job(mono, {"K": page})


def test_the_cmyk_machine_still_prints_black_only(cmyk, tmp_path):
    job = build_job(cmyk, {"K": a_page(cmyk, tmp_path)})
    frames = list(lpw1.iter_frames(job.stream()))
    body = lpw1.decode_body(lpw1.T_PAGE, frames[1].payload)
    assert body["plane_set"] == lpw1.PLANE_SET_K
    assert body["plane_count"] == 1


def test_the_height_of_a_swath_can_be_given(mono, tmp_path):
    job = build_job(mono, {"K": a_page(mono, tmp_path)}, swath_rows=100)
    frames = list(lpw1.iter_frames(job.stream()))
    assert [frame.name for frame in frames].count("SWATH") == 71  # 7016 rows in swaths of 100


def test_a_swath_taller_than_the_head_is_refused(mono, tmp_path):
    page = a_page(mono, tmp_path)
    with pytest.raises(ValueError, match="swath"):
        build_job(mono, {"K": page}, swath_rows=mono.swath_rows + 1)
    with pytest.raises(ValueError, match="swath"):
        build_job(mono, {"K": page}, swath_rows=0)


def test_a_job_id_outside_the_protocol_range_is_refused(mono, tmp_path):
    page = a_page(mono, tmp_path)
    for job_id in (-1, 1 << 32):
        with pytest.raises(ValueError, match="job id"):
            build_job(mono, {"K": page}, job_id=job_id)
    assert build_job(mono, {"K": page}, job_id=0xFFFFFFFF).job_id == 0xFFFFFFFF


def test_a_tray_the_machine_has_not_is_refused(mono, tmp_path):
    page = a_page(mono, tmp_path)
    assert mono.trays == (1, 2)
    with pytest.raises(ValueError, match="trays"):
        build_job(mono, {"K": page}, tray=3)
    for tray in (0, *mono.trays):  # 0 leaves the choice to the printer
        assert build_job(mono, {"K": page}, tray=tray).tray == tray
