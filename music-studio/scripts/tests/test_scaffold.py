"""Unit tests for M1 scaffolding scripts (check_env.py and init_song.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_env  # noqa: E402
import init_song  # noqa: E402


class TestResolveStudioHome:
    def test_priority_cli_over_env_over_config(self, tmp_path: Path) -> None:
        cli_dir = tmp_path / "cli_home"
        env_dir = tmp_path / "env_home"
        cfg_dir = tmp_path / "cfg_home"
        cfg_file = tmp_path / "local.json"
        cfg_file.write_text(json.dumps({"music_studio_home": str(cfg_dir)}), encoding="utf-8")

        res_cli = check_env.resolve_studio_home(
            str(cli_dir),
            env={"MUSIC_STUDIO_HOME": str(env_dir)},
            config_path=cfg_file,
        )
        assert res_cli["source"] == "cli"
        assert res_cli["path"] == str(cli_dir)

        res_env = check_env.resolve_studio_home(
            None,
            env={"MUSIC_STUDIO_HOME": str(env_dir)},
            config_path=cfg_file,
        )
        assert res_env["source"] == "env"
        assert res_env["path"] == str(env_dir)

        res_cfg = check_env.resolve_studio_home(
            None,
            env={},
            config_path=cfg_file,
        )
        assert res_cfg["source"] == "local_json"
        assert res_cfg["path"] == str(cfg_dir)

    def test_corrupted_local_json_reports_error(self, tmp_path: Path) -> None:
        cfg_file = tmp_path / "broken.json"
        cfg_file.write_text("{not-valid-json", encoding="utf-8")

        res = check_env.resolve_studio_home(None, env={}, config_path=cfg_file)
        assert res["configured"] is False
        assert res["error"] is not None

        with pytest.raises(init_song.InitSongError, match="无法解析本机配置"):
            init_song.resolve_studio_home(None, env={}, config_path=cfg_file)

    def test_pretty_midi_excluded_and_conflict_copies_detected(self, tmp_path: Path) -> None:
        pkg_names = [pkg[0] for pkg in check_env.REQUIRED_PYTHON_PACKAGES]
        assert "mido" in pkg_names
        assert "pretty_midi" not in pkg_names

        studio_home = tmp_path / "MusicStudio"
        song_midi = studio_home / "songs" / "song-001" / "midi"
        song_midi.mkdir(parents=True)
        (song_midi / "v1.mid").write_bytes(b"ok")
        (song_midi / "v1 (1).mid").write_bytes(b"dup")

        res = check_env.resolve_studio_home(str(studio_home))
        assert res["conflict_copies"] == ["songs/song-001/midi/v1 (1).mid"]

    def test_soundfont_resolution_priority(self, tmp_path: Path) -> None:
        sf2_file = tmp_path / "GeneralUser_GS.sf2"
        sf2_file.write_bytes(b"RIFF")

        res = check_env.resolve_soundfont(None, env={"MUSIC_STUDIO_SF2": str(sf2_file)})
        assert res["configured"] is True
        assert res["source"] == "env"
        assert res["exists"] is True


class TestInitSong:
    def test_creates_minimal_5_dirs_and_3_state_files_without_absolute_paths(
        self, tmp_path: Path
    ) -> None:
        studio_home = tmp_path / "MusicStudio"
        lyrics_src = tmp_path / "draft.md"
        lyrics_src.write_text("第一句测试歌词\n第二句测试歌词\n", encoding="utf-8")

        result = init_song.init_song(
            "test-chorus-01",
            studio_home=studio_home,
            device="Windows 主控",
            lyrics_file=lyrics_src,
            test_only=True,
        )

        song_dir = studio_home / "songs" / "test-chorus-01"
        for sub in ("lyrics", "specs", "candidates", "midi", "renders"):
            assert (song_dir / sub).is_dir()

        status_text = (song_dir / "STATUS.md").read_text(encoding="utf-8")
        decisions_text = (song_dir / "DECISIONS.md").read_text(encoding="utf-8")
        next_text = (song_dir / "NEXT.md").read_text(encoding="utf-8")
        copied_lyrics = (song_dir / "lyrics" / "original.md").read_text(encoding="utf-8")

        assert "test-chorus-01" in status_text
        assert "[TEST-ONLY]" in status_text
        assert "1收词" in status_text
        assert "specs/locks-v1.yaml" in status_text
        assert "specs/lyric-map-v1.yaml" in status_text
        assert "[TEST-ONLY]" in decisions_text
        assert "`lyrics/original.md`" in status_text
        assert "`lyrics/original.md`" in next_text
        assert "-18 LUFS" in next_text
        assert copied_lyrics == "第一句测试歌词\n第二句测试歌词\n"

        # State files must never leak host absolute paths.
        for content in (status_text, decisions_text, next_text):
            assert str(studio_home) not in content
            assert str(tmp_path) not in content

        assert result["dry_run"] is False
        assert len(result["created_dirs"]) == 5
        assert len(result["created_files"]) == 4

    def test_dry_run_creates_nothing(self, tmp_path: Path) -> None:
        studio_home = tmp_path / "MusicStudio"
        result = init_song.init_song(
            "song-dry-01",
            studio_home=studio_home,
            dry_run=True,
        )
        assert result["dry_run"] is True
        assert not (studio_home / "songs" / "song-dry-01").exists()

    def test_refuses_to_overwrite_existing_song(self, tmp_path: Path) -> None:
        studio_home = tmp_path / "MusicStudio"
        init_song.init_song("song-001", studio_home=studio_home)

        with pytest.raises(init_song.InitSongError, match="已存在，拒绝覆盖"):
            init_song.init_song("song-001", studio_home=studio_home)

    @pytest.mark.parametrize("bad_id", ["", "../escape", "a/b", "a\\b", "-leading", "含中文"])
    def test_rejects_unsafe_song_ids(self, tmp_path: Path, bad_id: str) -> None:
        with pytest.raises(init_song.InitSongError, match="无效的 song_id"):
            init_song.init_song(bad_id, studio_home=tmp_path / "MusicStudio")

    def test_rejects_writing_into_git_repo_or_skill_dir(self, tmp_path: Path) -> None:
        fake_repo = tmp_path / "public-repo"
        (fake_repo / ".git").mkdir(parents=True)
        nested = fake_repo / "music-studio"

        with pytest.raises(init_song.InitSongError, match="Git 仓库"):
            init_song.init_song("song-001", studio_home=nested)

        with pytest.raises(init_song.InitSongError, match="技能目录"):
            init_song.init_song("song-001", studio_home=init_song.SKILL_DIR)
