"""Offline contracts. Never point these tests at user profiles or real services."""

import configparser
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = sorted(p.parent.name for p in ROOT.glob("*/SKILL.md"))
INSTALL = ROOT / "scripts/install.sh"


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("skill", SKILLS)
def test_package(skill):
    folder = ROOT / skill
    catalog = load("catalog", "skill-packager/scripts/sync_catalog.py")
    md = catalog.parse_frontmatter((folder / "SKILL.md").read_text())
    assert md["name"] == skill and md["description"]
    assert (folder / "README.md").is_file()
    assert f"./{skill}/SKILL.md" in (ROOT / "README.md").read_text()


@pytest.mark.parametrize(
    "target,folder",
    [
        ("agy", ".gemini/config/skills"),
        ("agents", ".agents/skills"),
        ("codex", ".codex/skills"),
        ("project", ".agents/skills"),
    ],
)
@pytest.mark.parametrize("mode", ["copy", "link"])
def test_install(tmp_path, target, folder, mode, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    dest = tmp_path / folder
    cmd = ["bash", str(INSTALL), "--target", target, "--mode", mode, "--project-dir", str(tmp_path)]
    subprocess.run(cmd + ["--dry-run"], check=True)
    assert not list(tmp_path.iterdir())
    subprocess.run(cmd, check=True)
    assert sorted(p.name for p in dest.iterdir()) == SKILLS
    for name in SKILLS:
        assert (dest / name).is_symlink() == (mode == "link")
        assert (dest / name / "SKILL.md").read_bytes() == (ROOT / name / "SKILL.md").read_bytes()
    subprocess.run(cmd + ["--uninstall"], check=True)
    assert not list(dest.glob("*"))


def test_foreign_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    file = tmp_path / ".agents/skills/music-studio/notes"
    file.parent.mkdir(parents=True)
    file.write_text("mine")
    cmd = ["bash", str(INSTALL), "--target", "agents", "--skill", "music-studio"]
    for flags in ([], ["--uninstall"]):
        subprocess.run(cmd + flags, check=False)
        assert file.read_text() == "mine"


def test_catalog(tmp_path):
    catalog = load("catalog", "skill-packager/scripts/sync_catalog.py")
    readme = tmp_path / "README.md"
    shutil.copy(ROOT / "README.md", readme)
    for name in SKILLS:
        (tmp_path / name).mkdir()
        for file in ["README.md", "SKILL.md"]:
            shutil.copy(ROOT / name / file, tmp_path / name / file)
    before = readme.read_bytes()
    assert catalog.cmd_update_readme(tmp_path) == 0
    assert readme.read_bytes() == before
    (tmp_path / "music-studio").rename(tmp_path / "renamed")
    catalog.cmd_update_readme(tmp_path)
    assert (
        "./renamed/SKILL.md" in readme.read_text()
        and "./music-studio/SKILL.md" not in readme.read_text()
    )


def test_invalid_markers(tmp_path):
    catalog = load("catalog", "skill-packager/scripts/sync_catalog.py")
    readme = tmp_path / "README.md"
    for raw in [
        catalog.END_MARKER + catalog.START_MARKER,
        catalog.START_MARKER * 2 + catalog.END_MARKER,
    ]:
        readme.write_text(raw)
        assert catalog.cmd_update_readme(tmp_path) == 1
        assert readme.read_text() == raw


@pytest.mark.parametrize("port", ["-1", "80", "65536", "abc", "1.5"])
def test_port(port):
    r = subprocess.run(
        ["node", str(ROOT / "chrome-agent-cdp/scripts/cdp.mjs"), "status", "--port", port],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode and "Invalid port" in r.stderr


def test_template():
    path = ROOT / "lan-kvm-clipboard/templates"
    ini = configparser.ConfigParser()
    ini.read(path / "deskflow-client-macos.conf.template")
    assert ini["client"]["remoteHost"] == "<SERVER_HOST>" and not ini["client"].getboolean(
        "languageSync"
    )
    assert ini["core"]["computerName"] == "<MAC_SCREEN_NAME>" and ini["core"]["coreMode"] == "1"
    lua = (path / "hammerspoon-deskflow-mouse.lua").read_text()
    assert "local debugLog = false" in lua and "not deskflowRunning" in lua


@pytest.mark.parametrize("option", ["both", "directory"])
def test_invalid_bgm(option, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "vlog-auto-edit/scripts"))
    pipe = load("pipe", "vlog-auto-edit/scripts/run_pipeline.py")
    trip = tmp_path / "trip.yaml"
    trip.write_text("bgm_path: old.wav\n")
    audio = tmp_path / "new.wav"
    audio.touch()
    flags = ["--bgm", str(audio), "--clear"] if option == "both" else ["--bgm", str(tmp_path)]
    monkeypatch.setattr(
        sys, "argv", ["run_pipeline.py", "analyze-bgm", "--project", str(tmp_path), *flags]
    )
    pipe._run_step = Mock()
    with pytest.raises(SystemExit):
        pipe.main()
    assert trip.read_text() == "bgm_path: old.wav\n"
    pipe._run_step.assert_not_called()


@pytest.mark.parametrize("playable", [False, True])
def test_song(playable):
    songs = load("songs", "netease-playlist/scripts/netease_playlist.py")
    c = Mock()
    candidate = {
        "name": "Blue",
        "artists": ["Sky"],
        "alia": [],
        "rank": 1,
        "playable": playable,
        "fee": 0,
        "id": 1,
    }
    c.search_songs.return_value = [candidate]
    r = songs.match_song(c, "Blue", "Sky")
    assert r["best_candidate"] == candidate
    assert bool(r["matched"]) == playable


@pytest.mark.parametrize("name,artist,requested,ok", [
    ("Yellow", "Sky", "Blue", False),
    ("Blue", "Sea", "Blue", False),
    ("Blue (Live)", "Sky", "Blue", False),
    ("Blue (Live)", "Sky", "Blue (Live)", True),
    ("Blue (Cover)", "Sky", "Blue", False),
    ("Blue (Olive)", "Sky", "Blue", True),
    ("Blue (Remix)", "Sky", "Blue (Live)", False),
    ("Blue", "Sky", "Blue (Live)", False),
])
def test_version(name, artist, requested, ok):
    songs = load("songs", "netease-playlist/scripts/netease_playlist.py")
    client = Mock()
    song = {"name": name, "artists": [artist], "alia": [], "rank": 1,
            "playable": True, "fee": 0, "id": 9}
    client.search_songs.return_value = [song]
    result = songs.match_song(client, requested, "Sky")
    assert result["best_candidate"] == song
    assert bool(result["matched"]) == ok


@pytest.mark.parametrize("error", [True, False])
def test_bgm_failure_keeps_binding(error, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "vlog-auto-edit/scripts"))
    pipe = load("pipe", "vlog-auto-edit/scripts/run_pipeline.py")
    trip = tmp_path / "trip.yaml"
    trip.write_text("bgm_path: old.wav\n")
    audio = tmp_path / "new.wav"
    audio.touch()
    monkeypatch.setattr(sys, "argv", ["run_pipeline.py", "analyze-bgm", "--project", str(tmp_path),
                                      "--bgm", str(audio)])
    pipe._run_step = Mock(side_effect=subprocess.CalledProcessError(1, "decode") if error else None)
    if error:
        with pytest.raises(subprocess.CalledProcessError):
            pipe.main()
    else:
        pipe.main()
    assert pipe.load_yaml(trip)["bgm_path"] == ("old.wav" if error else str(audio.resolve()))


def test_installer_template_is_current():
    assert INSTALL.read_bytes() == (ROOT / "skill-packager/assets/install.sh").read_bytes()


@pytest.mark.parametrize("kind", ["different_skill", "foreign", "linked_marker"])
def test_unowned_link(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / ".agents/skills/music-studio"
    target.parent.mkdir(parents=True)
    if kind == "linked_marker":
        target.mkdir()
        marker = tmp_path / "foreign-marker"
        marker.write_text(str(ROOT) + "\n")
        (target / ".skill-packager-origin").symlink_to(marker)
    else:
        other = ROOT / "skill-packager" if kind == "different_skill" else tmp_path / "elsewhere"
        target.symlink_to(other)
    cmd = ["bash", str(INSTALL), "--target", "agents", "--skill", "music-studio"]
    subprocess.run(cmd + ["--uninstall"], check=True)
    if kind == "linked_marker":
        assert (target / ".skill-packager-origin").is_symlink()
    else:
        assert target.is_symlink() and target.readlink() == other
        subprocess.run(cmd + ["--force", "--mode", "link"], check=True)
        assert target.readlink() == ROOT / "music-studio"
        backup, = target.parent.glob("music-studio.bak-*")
        assert backup.is_symlink() and backup.readlink() == other


@pytest.mark.parametrize("kind", ["new", "legacy", "foreign"])
def test_installer_origin(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / ".agents/skills/music-studio"
    marker = target / ".skill-packager-origin"
    cmd = ["bash", str(INSTALL), "--target", "agents", "--skill", "music-studio"]
    subprocess.run(cmd, check=True)
    assert str(ROOT) not in marker.read_text()
    if kind == "legacy":
        marker.write_text(str(ROOT) + "\n")
    if kind == "foreign":
        marker.write_text("v2:" + "0" * 64 + "\n")
    subprocess.run(cmd + ["--uninstall"], check=True)
    assert target.exists() == (kind == "foreign")
