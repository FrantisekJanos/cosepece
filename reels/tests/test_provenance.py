"""Strojové označení AI v MP4 (audit F6): XMP s IPTC DigitalSourceType a volitelný manifest C2PA."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from hlidac_reels import provenance as pv

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="bez ffmpeg")


@pytest.fixture
def mp4(tmp_path):
    out = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x284:rate=10",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "1", "-shortest",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(out)],
                   check=True)
    return out


def test_xmp_packet_ma_digital_source_type():
    xml = pv.xmp_packet().decode("utf-8")
    assert f"<Iptc4xmpExt:DigitalSourceType>{pv.DIGITAL_SOURCE_TYPE}</Iptc4xmpExt:DigitalSourceType>" in xml
    assert pv.DIGITAL_SOURCE_TYPE.endswith("/compositeWithTrainedAlgorithmicMedia")
    assert "umělá inteligence (AI)" in xml


@needs_ffmpeg
def test_add_xmp_jednou_a_video_zustane_citelne(mp4):
    before = mp4.read_bytes()
    assert not pv.has_xmp(mp4)
    assert pv.add_xmp(mp4) is True
    assert pv.add_xmp(mp4) is False  # podruhé se nic nepřidá
    data = mp4.read_bytes()
    assert data.startswith(before)  # jen připojený box na konci, moov a mdat beze změny
    assert pv.has_xmp(mp4)
    assert [k for k, *_ in pv._top_boxes(mp4)][-1] == b"uuid"
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(mp4)],
                           capture_output=True, text=True, check=True)
    assert float(json.loads(probe.stdout)["format"]["duration"]) > 0.5


@needs_ffmpeg
def test_label_bez_certifikatu_jen_xmp(mp4, monkeypatch):
    monkeypatch.delenv(pv.ENV_CERT, raising=False)
    monkeypatch.delenv(pv.ENV_KEY, raising=False)
    assert pv.label_video(mp4) == {"xmp": True, "c2pa": False}


@needs_ffmpeg
def test_c2pa_manifest_s_vlastnim_certifikatem(mp4, tmp_path, monkeypatch):
    c2pa = pytest.importorskip("c2pa")
    pytest.importorskip("cryptography")
    chain, key = pv.make_cert(tmp_path / "cert")
    monkeypatch.setenv(pv.ENV_CERT, str(chain))
    monkeypatch.setenv(pv.ENV_KEY, str(key))
    assert pv.label_video(mp4) == {"xmp": True, "c2pa": True}
    assert pv.has_xmp(mp4)  # XMP přežije podpis
    with c2pa.Reader(str(mp4)) as reader:
        store = json.loads(reader.json())
    manifest = store["manifests"][store["active_manifest"]]
    actions = [a for x in manifest["assertions"] if x["label"].startswith("c2pa.actions")
               for a in x["data"]["actions"]]
    assert any(a["action"] == "c2pa.created" and a.get("digitalSourceType") == pv.DIGITAL_SOURCE_TYPE
               for a in actions), actions


@needs_ffmpeg
def test_chyba_podpisu_render_nezastavi(mp4, tmp_path, monkeypatch):
    bad = tmp_path / "bad.pem"
    bad.write_text("nic")
    monkeypatch.setenv(pv.ENV_CERT, str(bad))
    monkeypatch.setenv(pv.ENV_KEY, str(bad))
    assert pv.label_video(mp4) == {"xmp": True, "c2pa": False}


def test_worker_preda_cesty_c2pa_do_prostredi(monkeypatch):
    from hlidac_reels.generator.worker import export_c2pa_env
    monkeypatch.delenv(pv.ENV_CERT, raising=False)
    monkeypatch.setenv(pv.ENV_KEY, "z-prostredi.pem")
    export_c2pa_env({pv.ENV_CERT: "c.pem", pv.ENV_KEY: "k.pem", "REELS_WORKER_TOKEN": "x"})
    import os
    assert os.environ[pv.ENV_CERT] == "c.pem"
    assert os.environ[pv.ENV_KEY] == "z-prostredi.pem"  # prostředí má přednost
    assert os.environ.get("REELS_WORKER_TOKEN") != "x"   # jiné hodnoty se nepřenášejí
