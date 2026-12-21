#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = [
#   "requests>=2.31.0",
#   "cryptography>=41.0.0",
#   "qrcode>=7.4.2",
#   "pillow>=10.0.0",
# ]
# ///
"""网易云音乐歌单自动化 CLI。

支持二维码扫码登录、状态检查、精准搜歌（自动规避翻唱/伴奏/Live/无版权）、
新建歌单并批量加歌、向已有歌单追加歌曲、列出自建歌单。

登录凭证默认保存在 ~/.config/netease-playlist/session.json（权限 0600），
可通过环境变量 NETEASE_PLAYLIST_SESSION 覆盖。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import qrcode
import requests
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# 网易云音乐公开 Web/Client 传输层加密参数
WEAPI_MODULUS = (
    "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629"
    "ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424"
    "d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7"
)
WEAPI_PUBKEY = "010001"
WEAPI_NONCE = b"0CoJUm6Qyw8W8jud"
WEAPI_IV = b"0102030405060708"
EAPI_AES_SALT = b"e82ckenh8dichen8"

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

UNWANTED_VERSION_KEYWORDS = (
    "伴奏",
    "纯音乐",
    "翻唱",
    "cover",
    "dj",
    "remix",
    "变速",
    "加速",
    "降调",
    "铃声",
    "片段",
    "吉他版",
    "钢琴版",
    "卡拉ok",
    "karaoke",
    "live",
    "现场",
    "演唱会",
    "音乐会",
)

# 常见简繁汉字对照（避免引入额外第三方繁简库，覆盖高频港台歌手/歌名用字）
TRAD_MAP = {
    "陳": "陈", "張": "张", "黃": "黄", "楊": "杨", "劉": "刘", "趙": "赵",
    "孫": "孙", "吳": "吴", "鄭": "郑", "謝": "谢", "羅": "罗", "許": "许",
    "鄧": "邓", "馮": "冯", "葉": "叶", "關": "关", "韋": "韦", "顧": "顾",
    "蘇": "苏", "藍": "蓝", "蕭": "萧", "蔣": "蒋", "鍾": "钟", "盧": "卢",
    "國": "国", "華": "华", "東": "东", "風": "风", "雲": "云", "夢": "梦",
    "愛": "爱", "戀": "恋", "舊": "旧", "歲": "岁", "時": "时", "長": "长",
    "書": "书", "畫": "画", "聽": "听", "說": "说", "語": "语", "話": "话",
    "歡": "欢", "樂": "乐", "淚": "泪", "傷": "伤", "離": "离", "獨": "独",
    "懷": "怀", "願": "愿", "約": "约", "這": "这", "裏": "里", "裡": "里",
    "後": "后", "會": "会", "來": "来", "無": "无", "盡": "尽", "絕": "绝",
    "緣": "缘", "淺": "浅", "濃": "浓", "輕": "轻", "溫": "温", "涼": "凉",
    "陰": "阴", "霧": "雾", "煙": "烟", "塵": "尘", "曉": "晓", "紅": "红",
    "綠": "绿", "銀": "银", "寶": "宝", "樹": "树", "濤": "涛", "聲": "声",
    "響": "响", "調": "调", "韻": "韵", "飛": "飞", "飄": "飘", "開": "开",
    "歸": "归", "還": "还", "過": "过", "錯": "错", "對": "对", "虛": "虚",
    "實": "实", "變": "变", "換": "换", "轉": "转", "動": "动", "遠": "远",
    "嫻": "娴", "嫺": "娴", "儀": "仪", "詠": "咏", "麗": "丽", "鈺": "钰",
    "樺": "桦", "榮": "荣", "倫": "伦", "學": "学", "賢": "贤", "鋒": "锋",
    "軒": "轩", "勤": "勤", "繾": "缱", "綣": "绻", "曖": "暧", "昧": "昧",
    "執": "执", "償": "偿", "櫻": "樱", "樹": "树", "終": "终", "萬": "万",
    "億": "亿", "蓮": "莲", "憶": "忆", "機": "机", "難": "难", "淒": "凄",
    "殘": "残", "陽": "阳", "醉": "醉", "遙": "遥", "與": "与", "為": "为",
    "妳": "你", "誰": "谁", "麼": "么", "嗎": "吗", "個": "个", "們": "们",
    "飄": "飘", "歲": "岁", "粵": "粤",
}
TRAD_TRANS = str.maketrans(TRAD_MAP)


def get_config_dir() -> Path:
    custom = os.environ.get("NETEASE_PLAYLIST_SESSION")
    if custom:
        return Path(custom).expanduser().parent
    return Path.home() / ".config" / "netease-playlist"


def get_session_path() -> Path:
    custom = os.environ.get("NETEASE_PLAYLIST_SESSION")
    if custom:
        return Path(custom).expanduser()
    return get_config_dir() / "session.json"


def get_pending_qr_path() -> Path:
    return get_config_dir() / "pending_qr.json"


def get_profile_path() -> Path:
    custom = os.environ.get("NETEASE_PLAYLIST_PROFILE")
    if custom:
        return Path(custom).expanduser()
    return get_config_dir() / "taste_profile.json"


def empty_bucket(label: str = "") -> dict[str, Any]:
    bucket: dict[str, Any] = {
        "updated_at": None,
        "prefer_tags": [],
        "avoid_tags": [],
        "liked_songs": [],
        "disliked_songs": [],
        "notes": [],
    }
    if label:
        bucket["label"] = label
    return bucket


def empty_profile() -> dict[str, Any]:
    return {
        "version": 2,
        "updated_at": None,
        "global": empty_bucket(),
        "profiles": {},
        "history": [],
    }


def normalize_scene_key(scene: str) -> str:
    cleaned = re.sub(r"[\s/\\]+", "-", scene.strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("风格标识 --scene 不能为空")
    return cleaned


def _coerce_bucket(raw: Any, fallback_label: str = "") -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    bucket = empty_bucket(label=str(data.get("label") or fallback_label))
    bucket["updated_at"] = data.get("updated_at")
    bucket["prefer_tags"] = list(data.get("prefer_tags") or [])
    bucket["avoid_tags"] = list(data.get("avoid_tags") or [])
    bucket["liked_songs"] = list(data.get("liked_songs") or [])
    bucket["disliked_songs"] = list(data.get("disliked_songs") or [])
    bucket["notes"] = list(data.get("notes") or [])
    return bucket


def migrate_profile_data(raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("version") == 2 and isinstance(raw.get("global"), dict) and isinstance(raw.get("profiles"), dict):
        out = empty_profile()
        out["updated_at"] = raw.get("updated_at")
        out["global"] = _coerce_bucket(raw.get("global"))
        out["profiles"] = {
            normalize_scene_key(k): _coerce_bucket(v, fallback_label=k)
            for k, v in (raw.get("profiles") or {}).items()
            if isinstance(k, str) and k.strip()
        }
        out["history"] = list(raw.get("history") or [])
        return out

    # 自动向后兼容旧版 v1 扁平结构：保留旧数据到 default 分桶，避免覆盖丢失
    out = empty_profile()
    out["updated_at"] = raw.get("updated_at")
    out["history"] = list(raw.get("history") or [])
    legacy_bucket = _coerce_bucket(raw, fallback_label="默认偏好")
    has_legacy = any(
        legacy_bucket[k] for k in ("prefer_tags", "avoid_tags", "liked_songs", "disliked_songs", "notes")
    )
    if has_legacy:
        out["profiles"]["default"] = legacy_bucket
    return out


def load_profile() -> tuple[dict[str, Any], bool]:
    path = get_profile_path()
    if not path.exists():
        return empty_profile(), False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty_profile(), False
    return migrate_profile_data(data), True


def save_profile(profile: dict[str, Any]) -> Path:
    path = get_profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    profile["version"] = 2
    profile["updated_at"] = int(time.time())
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(path)
    os.chmod(path, 0o600)
    return path


def song_identity(entry: dict[str, str]) -> str:
    return f"{normalize_text(entry.get('artist', ''))}::{normalize_text(entry.get('title', ''))}"


def merge_song_list(existing: list[dict[str, str]], additions: list[dict[str, str]]) -> list[dict[str, str]]:
    by_key = {song_identity(item): item for item in existing}
    ordered_keys = [song_identity(item) for item in existing]
    for item in additions:
        key = song_identity(item)
        if key not in by_key:
            ordered_keys.append(key)
        by_key[key] = item
    return [by_key[k] for k in ordered_keys]


def remove_songs(existing: list[dict[str, str]], targets: list[dict[str, str]]) -> list[dict[str, str]]:
    drop = {song_identity(item) for item in targets}
    return [item for item in existing if song_identity(item) not in drop]


def merge_unique_strings(existing: list[str], additions: list[str]) -> list[str]:
    seen = {normalize_text(x) for x in existing}
    out = list(existing)
    for item in additions:
        text = item.strip()
        if not text:
            continue
        key = normalize_text(text)
        if key not in seen:
            seen.add(key)
            out.append(text)
    return out


def record_playlist_history(
    playlist_name: str,
    playlist_id: int,
    matched_songs: list[dict[str, Any]],
    scene: str = "",
) -> None:
    profile, _ = load_profile()
    song_labels = [
        f"{'/'.join(s.get('artists') or [])} - {s.get('name', '')}".strip(" -")
        for s in matched_songs
    ]
    tracks = [
        {
            "id": int(s["id"]),
            "artist": "/".join(s.get("artists") or []),
            "title": s.get("name") or "",
        }
        for s in matched_songs
        if s.get("id")
    ]
    history = list(profile.get("history") or [])
    record: dict[str, Any] = {
        "created_at": int(time.time()),
        "playlist_name": playlist_name,
        "playlist_id": playlist_id,
        "songs": song_labels,
        "tracks": tracks,
    }
    if scene:
        record["scene"] = normalize_scene_key(scene)
    history.insert(0, record)
    profile["history"] = history[:30]
    save_profile(profile)


def normalize_text(text: str | None) -> str:
    s = (text or "").strip().translate(TRAD_TRANS).lower()
    s = re.sub(r"[\s\-_·•'\"‘’“”《》【】\[\]（）().,!！?？:：;；/\\&]+", "", s)
    return s


def strip_brackets(text: str | None) -> str:
    return re.sub(r"[（(\[【][^）)\]】]*[）)\]】]", "", text or "").strip()


def aes_cbc_encrypt(data: bytes, key: bytes) -> str:
    padder = padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(WEAPI_IV)).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode("ascii")


def weapi_encrypt(payload: dict[str, Any]) -> dict[str, str]:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sec_key = os.urandom(16).hex()[:16].encode("ascii")
    params = aes_cbc_encrypt(aes_cbc_encrypt(raw, WEAPI_NONCE).encode("ascii"), sec_key)
    enc_sec_key = format(
        pow(int(sec_key[::-1].hex(), 16), int(WEAPI_PUBKEY, 16), int(WEAPI_MODULUS, 16)),
        "0256x",
    )
    return {"params": params, "encSecKey": enc_sec_key}


def eapi_encrypt(api_path: str, payload: dict[str, Any]) -> dict[str, str]:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.md5(f"nobody{api_path}use{text}md5forencrypt".encode("utf-8")).hexdigest()
    raw = f"{api_path}-36cd479b6b5-{text}-36cd479b6b5-{digest}".encode("utf-8")
    padder = padding.PKCS7(128).padder()
    padded = padder.update(raw) + padder.finalize()
    encryptor = Cipher(algorithms.AES(EAPI_AES_SALT), modes.ECB()).encryptor()
    return {"params": (encryptor.update(padded) + encryptor.finalize()).hex().upper()}


class NeteaseClient:
    def __init__(self, session_path: Path | None = None) -> None:
        self.session_path = session_path or get_session_path()
        self.http = requests.Session()
        self.http.headers.update(
            {
                "User-Agent": DEFAULT_UA,
                "Referer": "https://music.163.com/",
                "Origin": "https://music.163.com",
            }
        )
        self.http.cookies.set("os", "pc", domain="music.163.com")
        self.http.cookies.set("appver", "2.9.7", domain="music.163.com")
        self._load_session()

    def _load_session(self) -> None:
        if not self.session_path.exists():
            return
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for item in data.get("items", []):
            name = item.get("name")
            value = item.get("value")
            if name and value is not None:
                self.http.cookies.set(
                    name,
                    value,
                    domain=item.get("domain") or "music.163.com",
                    path=item.get("path") or "/",
                )

    def save_session(self) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        items = [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
            }
            for c in self.http.cookies
        ]
        payload = {"saved_at": int(time.time()), "items": items}
        tmp_path = self.session_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(self.session_path)
        os.chmod(self.session_path, 0o600)

    def get_csrf(self) -> str:
        return self.http.cookies.get("__csrf", "")

    def post_weapi(self, path: str, payload: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
        csrf = self.get_csrf()
        body = dict(payload)
        if csrf and "csrf_token" not in body:
            body["csrf_token"] = csrf
        url = f"https://music.163.com{path}"
        if csrf:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}csrf_token={csrf}"
        resp = self.http.post(url, data=weapi_encrypt(body), timeout=timeout)
        resp.raise_for_status()
        return resp.json()

    def post_eapi(self, api_path: str, payload: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
        eapi_path = api_path.replace("/api/", "/eapi/", 1)
        url = f"https://interface.music.163.com{eapi_path}"
        resp = self.http.post(url, data=eapi_encrypt(api_path, payload), timeout=timeout)
        resp.raise_for_status()
        return resp.json()

    def get_account_status(self) -> dict[str, Any]:
        data = self.post_weapi("/weapi/w/nuser/account/get", {})
        account = data.get("account") or {}
        profile = data.get("profile") or {}
        uid = profile.get("userId") or account.get("id")
        logged_in = bool(uid and profile)
        return {
            "logged_in": logged_in,
            "user_id": uid if logged_in else None,
            "nickname": profile.get("nickname") if logged_in else None,
            "vip_type": account.get("vipType") if logged_in else None,
            "session_path": str(self.session_path),
            "raw_code": data.get("code"),
        }

    def create_qr_key(self) -> str:
        data = self.post_weapi("/weapi/login/qrcode/unikey", {"type": 1})
        if data.get("code") != 200 or not data.get("unikey"):
            raise RuntimeError(f"获取登录二维码失败: {data}")
        return str(data["unikey"])

    def check_qr_status(self, unikey: str) -> dict[str, Any]:
        return self.post_weapi(
            "/weapi/login/qrcode/client/login",
            {"key": unikey, "type": 1},
        )

    def search_songs(self, keyword: str, limit: int = 10) -> list[dict[str, Any]]:
        payload = {"s": keyword, "type": 1, "limit": limit, "offset": 0, "total": True}
        data = self.post_eapi("/api/cloudsearch/pc", payload)
        if data.get("code") != 200:
            data = self.post_weapi("/weapi/search/get", {"s": keyword, "type": 1, "limit": limit, "offset": 0})
        songs = (data.get("result") or {}).get("songs") or []
        results = []
        for idx, s in enumerate(songs):
            artists = [a.get("name", "") for a in (s.get("ar") or s.get("artists") or []) if a.get("name")]
            album = (s.get("al") or s.get("album") or {}).get("name", "")
            priv = s.get("privilege") or {}
            st = priv.get("st", 0)
            fee = s.get("fee", priv.get("fee", 0))
            results.append(
                {
                    "id": s["id"],
                    "name": s.get("name", ""),
                    "alia": s.get("alia") or s.get("alias") or [],
                    "artists": artists,
                    "album": album,
                    "fee": fee,
                    "st": st,
                    "playable": st >= 0,
                    "vip_required": fee == 1,
                    "rank": idx,
                }
            )
        return results

    def create_playlist(self, name: str, private: bool = True) -> dict[str, Any]:
        payload = {
            "name": name,
            "privacy": "10" if private else "0",
            "type": "NORMAL",
        }
        data = self.post_weapi("/weapi/playlist/create", payload)
        if data.get("code") != 200:
            raise RuntimeError(f"创建歌单失败 (code={data.get('code')}): {data.get('message') or data}")
        pl = data.get("playlist") or {}
        pid = pl.get("id") or data.get("id")
        if not pid:
            raise RuntimeError(f"创建歌单返回缺少 ID: {data}")
        return {
            "id": int(pid),
            "name": pl.get("name") or name,
            "private": private,
            "web_url": f"https://music.163.com/#/playlist?id={pid}",
            "app_url": f"orpheus://playlist/{pid}",
        }

    def update_playlist_desc(self, playlist_id: int, desc: str) -> bool:
        try:
            data = self.post_weapi(
                "/weapi/playlist/desc/update",
                {"id": playlist_id, "desc": desc},
            )
            return data.get("code") == 200
        except Exception:
            return False

    def add_tracks(self, playlist_id: int, track_ids: list[int]) -> dict[str, Any]:
        # 网易云添加歌曲是头插（后加的排在上面），按批次反序提交可保持列表原始播放顺序
        ordered_for_insert = list(reversed(track_ids))
        chunk_size = 50
        added_count = 0
        for i in range(0, len(ordered_for_insert), chunk_size):
            chunk = ordered_for_insert[i : i + chunk_size]
            payload = {
                "op": "add",
                "pid": playlist_id,
                "trackIds": json.dumps(chunk),
                "imme": "true",
            }
            data = self.post_weapi("/weapi/playlist/manipulate/tracks", payload)
            code = data.get("code")
            if code not in (200, 502):
                # 502 在网易云接口中常表示“歌单内歌曲已存在”，不视为致命失败
                raise RuntimeError(f"向歌单添加歌曲失败 (code={code}): {data.get('message') or data}")
            added_count += len(chunk)
        return {"added_requested": added_count}

    def list_playlists(self, uid: int, limit: int = 30) -> list[dict[str, Any]]:
        data = self.post_weapi(
            "/weapi/user/playlist",
            {"uid": uid, "limit": limit, "offset": 0, "includeVideo": True},
        )
        if data.get("code") != 200:
            raise RuntimeError(f"获取歌单列表失败: {data}")
        out = []
        for pl in data.get("playlist") or []:
            creator = pl.get("creator") or {}
            out.append(
                {
                    "id": pl.get("id"),
                    "name": pl.get("name"),
                    "track_count": pl.get("trackCount"),
                    "owned": creator.get("userId") == uid,
                    "privacy": pl.get("privacy"),
                    "web_url": f"https://music.163.com/#/playlist?id={pl.get('id')}",
                }
            )
        return out

    def get_liked_song_ids(self, uid: int) -> list[int]:
        data = self.post_weapi("/weapi/song/like/get", {"uid": uid})
        if data.get("code") != 200:
            raise RuntimeError(f"获取红心喜欢列表失败: {data}")
        return [int(x) for x in (data.get("ids") or [])]

    def get_songs_detail(self, song_ids: list[int]) -> list[dict[str, Any]]:
        songs: list[dict[str, Any]] = []
        chunk_size = 500
        for i in range(0, len(song_ids), chunk_size):
            chunk = song_ids[i : i + chunk_size]
            c_param = json.dumps([{"id": int(sid)} for sid in chunk], separators=(",", ":"))
            data = self.post_weapi("/weapi/v3/song/detail", {"c": c_param})
            if data.get("code") != 200:
                raise RuntimeError(f"获取歌曲详情失败: {data}")
            for s in data.get("songs") or []:
                artists = [a.get("name") or "" for a in (s.get("ar") or []) if a.get("name")]
                songs.append(
                    {
                        "id": int(s["id"]),
                        "name": s.get("name") or "",
                        "artists": artists,
                        "album": (s.get("al") or {}).get("name") or "",
                    }
                )
        return songs

    def get_playlist_detail(self, playlist_id: int) -> dict[str, Any]:
        data = self.post_weapi("/weapi/v6/playlist/detail", {"id": playlist_id, "n": 1000, "s": 0})
        if data.get("code") != 200:
            raise RuntimeError(f"获取歌单详情失败 (code={data.get('code')}): {data.get('message') or data}")
        pl = data.get("playlist") or {}
        track_ids = [int(t["id"]) for t in (pl.get("trackIds") or []) if t.get("id")]
        raw_tracks = pl.get("tracks") or []
        if len(raw_tracks) >= len(track_ids):
            tracks = [
                {
                    "id": int(s["id"]),
                    "name": s.get("name") or "",
                    "artists": [a.get("name") or "" for a in (s.get("ar") or []) if a.get("name")],
                    "album": (s.get("al") or {}).get("name") or "",
                }
                for s in raw_tracks
                if s.get("id")
            ]
        else:
            tracks = self.get_songs_detail(track_ids)
        return {
            "id": int(pl.get("id") or playlist_id),
            "name": pl.get("name") or "",
            "track_count": len(tracks),
            "tracks": tracks,
        }


def version_tags(text: str) -> set[str]:
    text = text.lower()
    return {
        word for word in UNWANTED_VERSION_KEYWORDS
        if (re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", text)
            if word.isascii() else word in text)
    }


def score_candidate(candidate: dict[str, Any], target_title: str, target_artist: str) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    req_title_norm = normalize_text(target_title)
    req_title_base = normalize_text(strip_brackets(target_title))
    req_artist_norm = normalize_text(target_artist) if target_artist else ""

    cand_name = candidate["name"]
    cand_name_norm = normalize_text(cand_name)
    cand_name_base = normalize_text(strip_brackets(cand_name))
    cand_alia_norms = [normalize_text(a) for a in candidate.get("alia") or []]
    cand_artists_norm = [normalize_text(a) for a in candidate.get("artists") or []]

    # 1. 歌名匹配
    if cand_name_norm == req_title_norm:
        score += 45
        reasons.append("title_exact")
    elif cand_name_base == req_title_base and req_title_base:
        score += 35
        reasons.append("title_base_exact")
    elif req_title_norm and (req_title_norm in cand_name_norm or any(req_title_norm == a for a in cand_alia_norms)):
        score += 22
        reasons.append("title_partial")
    elif req_title_base and req_title_base in cand_name_base:
        score += 15
        reasons.append("title_base_partial")
    else:
        score -= 25
        reasons.append("title_mismatch")

    # 2. 歌手匹配
    if req_artist_norm:
        artist_parts = [normalize_text(p) for p in re.split(r"[,/&、\s]+", target_artist) if normalize_text(p)]
        if any(req_artist_norm == a for a in cand_artists_norm):
            score += 45
            reasons.append("artist_exact")
        elif artist_parts and all(any(p in a or a in p for a in cand_artists_norm) for p in artist_parts):
            score += 40
            reasons.append("artist_all_parts")
        elif any(req_artist_norm in a or a in req_artist_norm for a in cand_artists_norm):
            score += 30
            reasons.append("artist_partial")
        elif artist_parts and any(any(p in a for a in cand_artists_norm) for p in artist_parts):
            score += 20
            reasons.append("artist_some_parts")
        else:
            score -= 35
            reasons.append("artist_mismatch")

    # 3. 过滤非原版（除非用户标题本身带了这些关键词）
    requested = version_tags(target_title)
    offered = version_tags(" ".join([cand_name, *(candidate.get("alia") or [])]))
    if requested != offered:
        score -= 40
        reasons.append("version_mismatch")

    # 4. 版权状态与免费微调
    if candidate["playable"]:
        score += 25
    else:
        score -= 60
        reasons.append("unplayable")

    if candidate["fee"] in (0, 8):
        score += 3

    # 5. 搜索自然排序微调（官方相关性靠前略加分）
    score += max(0, 8 - candidate["rank"])

    return score, reasons


def match_song(client: NeteaseClient, title: str, artist: str = "") -> dict[str, Any]:
    query = f"{title} {artist}".strip()
    candidates = client.search_songs(query, limit=10)
    if not candidates and artist:
        candidates = client.search_songs(title, limit=10)

    if not candidates:
        return {"query": {"title": title, "artist": artist}, "matched": None, "score": -999, "reason": "no_results"}

    def eligible(item):
        score, reasons, song = item
        return (song["playable"] and score >= 30
                and not {"artist_mismatch", "title_mismatch", "version_mismatch"}.intersection(reasons))

    ranked = []
    for cand in candidates:
        sc, reasons = score_candidate(cand, title, artist)
        ranked.append((sc, reasons, cand))
    ranked.sort(key=lambda x: (eligible(x), x[0]), reverse=True)

    best_score, best_reasons, best_cand = ranked[0]
    confidence = "high" if best_score >= 85 else ("medium" if best_score >= 50 else "low")
    return {
        "query": {"title": title, "artist": artist},
        "matched": best_cand if eligible(ranked[0]) else None,
        "best_candidate": best_cand,
        "score": best_score,
        "confidence": confidence,
        "reasons": best_reasons,
    }


def parse_song_line(line: str) -> dict[str, str]:
    text = line.strip()
    text = re.sub(r"^\d+[\.\)、\s]+", "", text).strip()
    # 支持 “王菲《约定》” 格式
    m = re.match(r"^(.+?)\s*[《<](.+?)[》>]\s*$", text)
    if m:
        return {"artist": m.group(1).strip(), "title": m.group(2).strip()}
    # 支持 “歌手 - 歌名” 格式
    if " - " in text:
        left, right = text.split(" - ", 1)
        return {"artist": left.strip(), "title": right.strip()}
    if "—" in text:
        left, right = text.split("—", 1)
        return {"artist": left.strip(), "title": right.strip()}
    return {"artist": "", "title": text}


def load_song_entries(args: argparse.Namespace) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    if getattr(args, "input", None):
        if args.input == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.input).read_text(encoding="utf-8")
        stripped = raw.strip()
        if stripped.startswith("[") or stripped.startswith("{"):
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                parsed = parsed.get("songs") or []
            for item in parsed:
                if isinstance(item, str):
                    entries.append(parse_song_line(item))
                elif isinstance(item, dict) and item.get("title"):
                    entries.append({"title": str(item["title"]).strip(), "artist": str(item.get("artist", "")).strip()})
        else:
            for line in stripped.splitlines():
                if line.strip():
                    entries.append(parse_song_line(line))

    for item in getattr(args, "songs", None) or []:
        if item.strip():
            entries.append(parse_song_line(item))

    return entries


def save_qr_image(url: str, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    qr = qrcode.QRCode(border=2, box_size=10)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(str(out_path))
    return out_path


def render_qr_ascii(url: str) -> str:
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    lines = []
    matrix = qr.get_matrix()
    for r in range(0, len(matrix), 2):
        row_chars = []
        top = matrix[r]
        bottom = matrix[r + 1] if r + 1 < len(matrix) else [False] * len(top)
        for t, b in zip(top, bottom):
            if t and b:
                row_chars.append("█")
            elif t and not b:
                row_chars.append("▀")
            elif not t and b:
                row_chars.append("▄")
            else:
                row_chars.append(" ")
        lines.append("".join(row_chars))
    return "\n".join(lines)


def open_file_visually(path: Path) -> bool:
    try:
        system = platform.system()
        if system == "Darwin":
            subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if system == "Linux":
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if system == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
    except Exception:
        return False
    return False


def output_result(data: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_status(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    st = client.get_account_status()
    output_result(st, args.json)
    return 0 if st["logged_in"] else 1


def cmd_logout(args: argparse.Namespace) -> int:
    removed = []
    for p in (get_session_path(), get_pending_qr_path()):
        if p.exists():
            p.unlink()
            removed.append(str(p))
    output_result({"ok": True, "removed": removed}, args.json)
    return 0


def cmd_login_start(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    unikey = client.create_qr_key()
    qr_url = f"https://music.163.com/login?codekey={unikey}"
    qr_path = Path(args.qr_out).expanduser() if args.qr_out else (Path(tempfile.gettempdir()) / "netease-login-qr.png")
    save_qr_image(qr_url, qr_path)

    pending_path = get_pending_qr_path()
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.write_text(
        json.dumps({"unikey": unikey, "qr_url": qr_url, "qr_image": str(qr_path), "created_at": int(time.time())}),
        encoding="utf-8",
    )
    os.chmod(pending_path, 0o600)

    opened = open_file_visually(qr_path) if args.open else False
    result = {
        "ok": True,
        "unikey": unikey,
        "qr_url": qr_url,
        "qr_image": str(qr_path),
        "opened": opened,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_qr_ascii(qr_url))
        print(f"\n二维码图片: {qr_path}")
        print(f"请用网易云音乐 App 扫码确认登录，然后运行 login-wait 完成授权。")
    return 0


def poll_qr_until_done(client: NeteaseClient, unikey: str, timeout: int, quiet: bool) -> dict[str, Any]:
    deadline = time.time() + timeout
    last_code = None
    while time.time() < deadline:
        res = client.check_qr_status(unikey)
        code = res.get("code")
        if code != last_code:
            last_code = code
            if not quiet:
                status_map = {
                    800: "二维码已过期",
                    801: "等待手机扫码...",
                    802: "已扫码，请在手机上点击确认登录...",
                    803: "授权登录成功！",
                }
                print(status_map.get(code, f"状态码: {code}"), file=sys.stderr, flush=True)
        if code == 800:
            return {"ok": False, "code": 800, "message": "二维码已过期，请重新生成"}
        if code == 803:
            client.save_session()
            pending = get_pending_qr_path()
            if pending.exists():
                pending.unlink()
            status = client.get_account_status()
            return {"ok": True, "code": 803, "account": status}
        time.sleep(2)
    return {"ok": False, "code": 408, "message": f"等待扫码超时（{timeout}s）"}


def cmd_login_wait(args: argparse.Namespace) -> int:
    unikey = args.key
    if not unikey:
        pending = get_pending_qr_path()
        if not pending.exists():
            output_result({"ok": False, "message": "未找到待扫码会话，请先运行 login-start"}, args.json)
            return 1
        unikey = json.loads(pending.read_text(encoding="utf-8")).get("unikey")
    client = NeteaseClient()
    res = poll_qr_until_done(client, str(unikey), args.timeout, quiet=args.json)
    output_result(res, args.json)
    return 0 if res.get("ok") else 1


def cmd_login(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    unikey = client.create_qr_key()
    qr_url = f"https://music.163.com/login?codekey={unikey}"
    qr_path = Path(args.qr_out).expanduser() if args.qr_out else (Path(tempfile.gettempdir()) / "netease-login-qr.png")
    save_qr_image(qr_url, qr_path)
    if args.open:
        open_file_visually(qr_path)
    if not args.json:
        print(render_qr_ascii(qr_url), file=sys.stderr)
        print(f"二维码图片已保存: {qr_path}\n请使用网易云音乐 App 扫码确认登录...", file=sys.stderr, flush=True)
    res = poll_qr_until_done(client, unikey, args.timeout, quiet=args.json)
    output_result(res, args.json)
    return 0 if res.get("ok") else 1


def cmd_search(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    query = f"{args.title} {args.artist}".strip()
    candidates = client.search_songs(query, limit=args.limit)
    scored = []
    for c in candidates:
        sc, reasons = score_candidate(c, args.title, args.artist or "")
        scored.append({**c, "score": sc, "reasons": reasons})
    scored.sort(key=lambda x: x["score"], reverse=True)
    output_result({"query": {"title": args.title, "artist": args.artist or ""}, "results": scored}, args.json)
    return 0


def match_entries(client: NeteaseClient, entries: list[dict[str, str]]) -> dict[str, Any]:
    matched_songs: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen_ids: set[int] = set()

    for entry in entries:
        res = match_song(client, entry["title"], entry.get("artist", ""))
        m = res.get("matched")
        if not m:
            unmatched.append(
                {
                    "query": entry,
                    "best_candidate": res.get("best_candidate"),
                    "score": res.get("score"),
                }
            )
            continue
        if m["id"] in seen_ids:
            continue
        seen_ids.add(m["id"])
        item = {
            "query": entry,
            "id": m["id"],
            "name": m["name"],
            "artists": m["artists"],
            "album": m["album"],
            "playable": m["playable"],
            "vip_required": m["vip_required"],
            "score": res["score"],
            "confidence": res["confidence"],
        }
        matched_songs.append(item)
        if not m["playable"] or res["confidence"] != "high":
            warnings.append(item)
        time.sleep(0.15)

    return {"matched": matched_songs, "unmatched": unmatched, "warnings": warnings}


def cmd_create(args: argparse.Namespace) -> int:
    entries = load_song_entries(args)
    if not entries:
        output_result({"ok": False, "message": "未提供任何歌曲，请使用 --songs 或 --input"}, args.json)
        return 1

    client = NeteaseClient()
    if not args.dry_run:
        status = client.get_account_status()
        if not status["logged_in"]:
            output_result({"ok": False, "code": "NOT_LOGGED_IN", "message": "未登录或登录已过期，请先扫码登录"}, args.json)
            return 2

    match_report = match_entries(client, entries)
    track_ids = [s["id"] for s in match_report["matched"]]

    if args.dry_run:
        output_result(
            {
                "ok": True,
                "dry_run": True,
                "playlist_name": args.name,
                "private": args.private,
                "total_requested": len(entries),
                "matched_count": len(track_ids),
                **match_report,
            },
            args.json,
        )
        return 0

    if not track_ids:
        output_result({"ok": False, "message": "所有歌曲均未匹配到有效结果，已取消建单", **match_report}, args.json)
        return 1

    playlist = client.create_playlist(args.name, private=args.private)
    if args.desc:
        playlist["desc_updated"] = client.update_playlist_desc(playlist["id"], args.desc)
    client.add_tracks(playlist["id"], track_ids)
    if not args.no_history:
        record_playlist_history(playlist["name"], playlist["id"], match_report["matched"], scene=args.scene or "")

    output_result(
        {
            "ok": True,
            "playlist": playlist,
            "total_requested": len(entries),
            "added_count": len(track_ids),
            **match_report,
        },
        args.json,
    )
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    entries = load_song_entries(args)
    if not entries:
        output_result({"ok": False, "message": "未提供任何歌曲，请使用 --songs 或 --input"}, args.json)
        return 1

    client = NeteaseClient()
    status = client.get_account_status()
    if not status["logged_in"]:
        output_result({"ok": False, "code": "NOT_LOGGED_IN", "message": "未登录或登录已过期，请先扫码登录"}, args.json)
        return 2

    match_report = match_entries(client, entries)
    track_ids = [s["id"] for s in match_report["matched"]]
    if not track_ids:
        output_result({"ok": False, "message": "未匹配到可添加的歌曲", **match_report}, args.json)
        return 1

    client.add_tracks(args.playlist_id, track_ids)
    output_result(
        {
            "ok": True,
            "playlist_id": args.playlist_id,
            "web_url": f"https://music.163.com/#/playlist?id={args.playlist_id}",
            "app_url": f"orpheus://playlist/{args.playlist_id}",
            "added_count": len(track_ids),
            **match_report,
        },
        args.json,
    )
    return 0


def cmd_playlists(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    status = client.get_account_status()
    if not status["logged_in"] or not status["user_id"]:
        output_result({"ok": False, "code": "NOT_LOGGED_IN", "message": "未登录或登录已过期，请先扫码登录"}, args.json)
        return 2
    pls = client.list_playlists(int(status["user_id"]), limit=args.limit)
    if args.owned_only:
        pls = [p for p in pls if p["owned"]]
    output_result({"ok": True, "user": status["nickname"], "playlists": pls}, args.json)
    return 0


def cmd_profile_show(args: argparse.Namespace) -> int:
    profile, exists = load_profile()
    if args.scene:
        key = normalize_scene_key(args.scene)
        scene_bucket = profile["profiles"].get(key)
        scene_history = [h for h in profile.get("history") or [] if h.get("scene") == key]
        output_result(
            {
                "ok": True,
                "exists": exists,
                "scene_exists": scene_bucket is not None,
                "scene": key,
                "profile_path": str(get_profile_path()),
                "global": profile["global"],
                "scene_profile": scene_bucket or empty_bucket(label=args.scene),
                "history": scene_history,
                "available_scenes": list(profile["profiles"].keys()),
            },
            args.json,
        )
        return 0
    output_result(
        {
            "ok": True,
            "exists": exists,
            "profile_path": str(get_profile_path()),
            "profile": profile,
        },
        args.json,
    )
    return 0


def cmd_profile_list(args: argparse.Namespace) -> int:
    profile, exists = load_profile()
    scenes = []
    for key, bucket in profile["profiles"].items():
        scenes.append(
            {
                "scene": key,
                "label": bucket.get("label") or key,
                "liked_count": len(bucket.get("liked_songs") or []),
                "disliked_count": len(bucket.get("disliked_songs") or []),
                "prefer_tags": bucket.get("prefer_tags") or [],
                "avoid_tags": bucket.get("avoid_tags") or [],
                "updated_at": bucket.get("updated_at"),
            }
        )
    output_result(
        {
            "ok": True,
            "exists": exists,
            "profile_path": str(get_profile_path()),
            "global_summary": {
                "prefer_tags": profile["global"].get("prefer_tags") or [],
                "avoid_tags": profile["global"].get("avoid_tags") or [],
                "notes": profile["global"].get("notes") or [],
            },
            "scenes": scenes,
        },
        args.json,
    )
    return 0


def _apply_bucket_updates(bucket: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    likes = [parse_song_line(s) for s in (args.like or []) if s.strip()]
    dislikes = [parse_song_line(s) for s in (args.dislike or []) if s.strip()]
    rem_likes = [parse_song_line(s) for s in (args.remove_like or []) if s.strip()]
    rem_dislikes = [parse_song_line(s) for s in (args.remove_dislike or []) if s.strip()]

    if likes:
        bucket["liked_songs"] = merge_song_list(bucket["liked_songs"], likes)
        bucket["disliked_songs"] = remove_songs(bucket["disliked_songs"], likes)
    if dislikes:
        bucket["disliked_songs"] = merge_song_list(bucket["disliked_songs"], dislikes)
        bucket["liked_songs"] = remove_songs(bucket["liked_songs"], dislikes)
    if rem_likes:
        bucket["liked_songs"] = remove_songs(bucket["liked_songs"], rem_likes)
    if rem_dislikes:
        bucket["disliked_songs"] = remove_songs(bucket["disliked_songs"], rem_dislikes)

    if args.prefer:
        bucket["prefer_tags"] = merge_unique_strings(bucket["prefer_tags"], args.prefer)
    if args.avoid:
        bucket["avoid_tags"] = merge_unique_strings(bucket["avoid_tags"], args.avoid)
    if args.remove_prefer:
        drop = {normalize_text(x) for x in args.remove_prefer}
        bucket["prefer_tags"] = [x for x in bucket["prefer_tags"] if normalize_text(x) not in drop]
    if args.remove_avoid:
        drop = {normalize_text(x) for x in args.remove_avoid}
        bucket["avoid_tags"] = [x for x in bucket["avoid_tags"] if normalize_text(x) not in drop]
    if args.note:
        bucket["notes"] = merge_unique_strings(bucket["notes"], args.note)
    bucket["updated_at"] = int(time.time())
    return bucket


def cmd_profile_update(args: argparse.Namespace) -> int:
    profile, _ = load_profile()
    if args.scene:
        key = normalize_scene_key(args.scene)
        bucket = profile["profiles"].get(key) or empty_bucket(label=args.label or args.scene)
        if args.label:
            bucket["label"] = args.label.strip()
        profile["profiles"][key] = _apply_bucket_updates(bucket, args)
        saved_path = save_profile(profile)
        output_result(
            {
                "ok": True,
                "scope": "scene",
                "scene": key,
                "profile_path": str(saved_path),
                "bucket": profile["profiles"][key],
            },
            args.json,
        )
        return 0

    profile["global"] = _apply_bucket_updates(profile["global"], args)
    saved_path = save_profile(profile)
    output_result(
        {
            "ok": True,
            "scope": "global",
            "profile_path": str(saved_path),
            "bucket": profile["global"],
        },
        args.json,
    )
    return 0


def cmd_profile_delete(args: argparse.Namespace) -> int:
    profile, exists = load_profile()
    key = normalize_scene_key(args.scene)
    removed = False
    if exists and key in profile["profiles"]:
        del profile["profiles"][key]
        save_profile(profile)
        removed = True
    output_result(
        {
            "ok": True,
            "removed": removed,
            "scene": key,
            "remaining_scenes": list(profile["profiles"].keys()),
        },
        args.json,
    )
    return 0


def cmd_profile_reset(args: argparse.Namespace) -> int:
    path = get_profile_path()
    removed = False
    if path.exists():
        path.unlink()
        removed = True
    output_result({"ok": True, "removed": removed, "profile_path": str(path)}, args.json)
    return 0


def _song_base_keys(title: str, artists: list[str]) -> set[tuple[str, str]]:
    title_key = normalize_text(strip_brackets(title))
    if not title_key:
        return set()
    keys: set[tuple[str, str]] = set()
    for artist in artists:
        a_key = normalize_text(artist)
        if a_key:
            keys.add((a_key, title_key))
    return keys


def _find_history_record(profile: dict[str, Any], playlist_id: int | None, scene: str) -> dict[str, Any] | None:
    history = profile.get("history") or []
    if playlist_id is not None:
        for item in history:
            if int(item.get("playlist_id") or 0) == int(playlist_id):
                return item
        return None
    if scene:
        norm_scene = normalize_scene_key(scene)
        for item in history:
            if item.get("scene") == norm_scene:
                return item
    return history[0] if history else None


def _extract_initial_songs(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not record:
        return []
    if record.get("tracks"):
        return [
            {
                "id": int(t["id"]) if t.get("id") else None,
                "artist": str(t.get("artist") or ""),
                "title": str(t.get("title") or ""),
            }
            for t in record["tracks"]
            if t.get("title")
        ]
    out = []
    for line in record.get("songs") or []:
        parsed = parse_song_line(str(line))
        if parsed.get("title"):
            out.append({"id": None, "artist": parsed.get("artist") or "", "title": parsed["title"]})
    return out


def cmd_sync_feedback(args: argparse.Namespace) -> int:
    client = NeteaseClient()
    status = client.get_account_status()
    if not status["logged_in"] or not status["user_id"]:
        output_result({"ok": False, "code": "NOT_LOGGED_IN", "message": "未登录或登录已过期，请先扫码登录"}, args.json)
        return 2

    profile, _ = load_profile()
    hist_record = _find_history_record(profile, args.playlist_id, args.scene or "")
    playlist_id = args.playlist_id or (int(hist_record["playlist_id"]) if hist_record and hist_record.get("playlist_id") else None)
    if not playlist_id:
        output_result(
            {"ok": False, "message": "未找到目标歌单，请传入 --playlist-id 或先使用 create 生成歌单"},
            args.json,
        )
        return 1

    target_scene = normalize_scene_key(args.scene) if args.scene else (hist_record.get("scene") or "" if hist_record else "")
    pl_detail = client.get_playlist_detail(int(playlist_id))
    current_tracks = pl_detail["tracks"]

    # 1. 拉取红心喜欢集合（含精确 ID 与同歌不同专辑版本兜底）
    liked_ids = client.get_liked_song_ids(int(status["user_id"]))
    liked_id_set = set(liked_ids)
    liked_norm_keys: set[tuple[str, str]] = set()
    if not args.exact_id_only and liked_ids:
        for song in client.get_songs_detail(liked_ids):
            liked_norm_keys.update(_song_base_keys(song["name"], song["artists"]))

    # 2. 可选检查用户指定的其他自建收藏歌单
    other_pl_id_map: dict[int, list[str]] = {}
    other_pl_key_map: dict[tuple[str, str], list[str]] = {}
    for other_pid in args.other_playlist_ids or []:
        if int(other_pid) == int(playlist_id):
            continue
        other_detail = client.get_playlist_detail(int(other_pid))
        other_name = other_detail["name"] or str(other_pid)
        for song in other_detail["tracks"]:
            other_pl_id_map.setdefault(song["id"], []).append(other_name)
            if not args.exact_id_only:
                for k in _song_base_keys(song["name"], song["artists"]):
                    other_pl_key_map.setdefault(k, []).append(other_name)

    # 3. 分类当前歌单中的歌曲：强喜欢 vs 中性留存
    liked_items: list[dict[str, Any]] = []
    neutral_items: list[dict[str, Any]] = []
    current_id_set = {t["id"] for t in current_tracks}
    current_norm_keys: set[tuple[str, str]] = set()
    for t in current_tracks:
        t_keys = _song_base_keys(t["name"], t["artists"])
        current_norm_keys.update(t_keys)
        artist_str = "/".join(t["artists"])
        sources: list[str] = []
        match_types: list[str] = []

        if t["id"] in liked_id_set:
            match_types.append("exact_id")
            sources.append("我喜欢的音乐")
        elif any(k in liked_norm_keys for k in t_keys):
            match_types.append("same_song_other_version")
            sources.append("我喜欢的音乐(同歌其他专辑版本)")

        other_hits: list[str] = []
        if t["id"] in other_pl_id_map:
            other_hits.extend(other_pl_id_map[t["id"]])
        for k in t_keys:
            if k in other_pl_key_map:
                other_hits.extend(other_pl_key_map[k])
        if other_hits:
            match_types.append("other_playlist")
            sources.extend(sorted(set(other_hits)))

        entry = {
            "id": t["id"],
            "artist": artist_str,
            "title": t["name"],
            "album": t.get("album") or "",
        }
        if match_types:
            liked_items.append({**entry, "match_types": match_types, "sources": sources})
        else:
            neutral_items.append(entry)

    # 4. 对比建单初始清单，识别被用户手动从歌单删除的歌曲
    initial_songs = _extract_initial_songs(hist_record)
    removed_items: list[dict[str, Any]] = []
    for orig in initial_songs:
        orig_id = orig.get("id")
        if orig_id and orig_id in current_id_set:
            continue
        orig_artists = [p.strip() for p in re.split(r"[/、&]+", orig.get("artist") or "") if p.strip()]
        orig_keys = _song_base_keys(orig["title"], orig_artists)
        if orig_keys and any(k in current_norm_keys for k in orig_keys):
            continue
        if not orig_keys and any(
            normalize_text(strip_brackets(t["name"])) == normalize_text(strip_brackets(orig["title"]))
            for t in current_tracks
        ):
            continue
        removed_items.append(orig)

    # 5. 可选自动写入本地偏好档案
    applied = False
    applied_scope = None
    if args.apply and (liked_items or removed_items):
        like_entries = [{"artist": x["artist"], "title": x["title"]} for x in liked_items]
        dislike_entries = [{"artist": x.get("artist") or "", "title": x["title"]} for x in removed_items]
        if target_scene:
            bucket = profile["profiles"].get(target_scene) or empty_bucket(label=args.label or target_scene)
            if args.label:
                bucket["label"] = args.label.strip()
            if like_entries:
                bucket["liked_songs"] = merge_song_list(bucket["liked_songs"], like_entries)
                bucket["disliked_songs"] = remove_songs(bucket["disliked_songs"], like_entries)
            if dislike_entries:
                bucket["disliked_songs"] = merge_song_list(bucket["disliked_songs"], dislike_entries)
                bucket["liked_songs"] = remove_songs(bucket["liked_songs"], dislike_entries)
            bucket["updated_at"] = int(time.time())
            profile["profiles"][target_scene] = bucket
            applied_scope = f"scene:{target_scene}"
        else:
            bucket = profile["global"]
            if like_entries:
                bucket["liked_songs"] = merge_song_list(bucket["liked_songs"], like_entries)
                bucket["disliked_songs"] = remove_songs(bucket["disliked_songs"], like_entries)
            if dislike_entries:
                bucket["disliked_songs"] = merge_song_list(bucket["disliked_songs"], dislike_entries)
                bucket["liked_songs"] = remove_songs(bucket["liked_songs"], dislike_entries)
            bucket["updated_at"] = int(time.time())
            profile["global"] = bucket
            applied_scope = "global"
        save_profile(profile)
        applied = True

    output_result(
        {
            "ok": True,
            "playlist": {
                "id": pl_detail["id"],
                "name": pl_detail["name"],
                "current_count": pl_detail["track_count"],
                "initial_history_count": len(initial_songs) if hist_record else None,
            },
            "scene": target_scene or None,
            "summary": {
                "liked_count": len(liked_items),
                "removed_count": len(removed_items),
                "neutral_count": len(neutral_items),
            },
            "liked": liked_items,
            "removed": removed_items,
            "neutral": neutral_items,
            "applied": applied,
            "applied_scope": applied_scope,
        },
        args.json,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="网易云音乐歌单自动化工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="检查登录态")
    p_status.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    p_status.set_defaults(func=cmd_status)

    p_logout = sub.add_parser("logout", help="清除本地登录凭证")
    p_logout.add_argument("--json", action="store_true")
    p_logout.set_defaults(func=cmd_logout)

    p_ls = sub.add_parser("login-start", help="生成扫码登录二维码并立即返回（适合 Agent 协作）")
    p_ls.add_argument("--qr-out", help="二维码图片输出路径")
    p_ls.add_argument("--open", action="store_true", help="自动调用系统看图器打开二维码")
    p_ls.add_argument("--json", action="store_true")
    p_ls.set_defaults(func=cmd_login_start)

    p_lw = sub.add_parser("login-wait", help="等待扫码确认并保存登录凭证")
    p_lw.add_argument("--key", help="login-start 返回的 unikey（留空则自动读取最近一次）")
    p_lw.add_argument("--timeout", type=int, default=180, help="等待超时秒数（默认 180）")
    p_lw.add_argument("--json", action="store_true")
    p_lw.set_defaults(func=cmd_login_wait)

    p_login = sub.add_parser("login", help="终端一步式扫码登录")
    p_login.add_argument("--qr-out", help="二维码图片输出路径")
    p_login.add_argument("--open", action="store_true", help="自动调用系统看图器打开二维码")
    p_login.add_argument("--timeout", type=int, default=180)
    p_login.add_argument("--json", action="store_true")
    p_login.set_defaults(func=cmd_login)

    p_search = sub.add_parser("search", help="搜索歌曲并查看匹配打分")
    p_search.add_argument("title", help="歌曲名")
    p_search.add_argument("--artist", default="", help="歌手名")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=cmd_search)

    p_create = sub.add_parser("create", help="创建新歌单并批量添加歌曲")
    p_create.add_argument("--name", required=True, help="歌单名称")
    p_create.add_argument("--desc", default="", help="歌单简介")
    p_create.add_argument("--public", dest="private", action="store_false", default=True, help="设为公开歌单（默认隐私）")
    p_create.add_argument("--private", dest="private", action="store_true", help="设为隐私歌单（默认）")
    p_create.add_argument("--input", help="歌曲清单文件（JSON 或每行一首文本，'-' 表示标准输入）")
    p_create.add_argument("--songs", nargs="*", help="直接传入歌曲，如 '歌手A - 歌名1' '歌手B《歌名2》'")
    p_create.add_argument("--scene", default="", help="关联的风格/场景标识（写入推荐历史便于分风格去重）")
    p_create.add_argument("--dry-run", action="store_true", help="仅做搜歌匹配预演，不实际建单")
    p_create.add_argument("--no-history", action="store_true", help="不把本次歌单记入本地推荐历史")
    p_create.add_argument("--json", action="store_true")
    p_create.set_defaults(func=cmd_create)

    p_add = sub.add_parser("add", help="向已有歌单追加歌曲")
    p_add.add_argument("--playlist-id", type=int, required=True, help="目标歌单 ID")
    p_add.add_argument("--input", help="歌曲清单文件或 '-'")
    p_add.add_argument("--songs", nargs="*", help="直接传入歌曲列表")
    p_add.add_argument("--json", action="store_true")
    p_add.set_defaults(func=cmd_add)

    p_pls = sub.add_parser("playlists", help="列出当前账号歌单")
    p_pls.add_argument("--limit", type=int, default=30)
    p_pls.add_argument("--owned-only", action="store_true", help="仅显示自己创建的歌单")
    p_pls.add_argument("--json", action="store_true")
    p_pls.set_defaults(func=cmd_playlists)

    p_prof = sub.add_parser("profile", help="管理本机听歌偏好档案（支持全局共性 + 多风格独立分桶）")
    prof_sub = p_prof.add_subparsers(dest="profile_command", required=True)

    p_ps = prof_sub.add_parser("show", help="查看当前听歌偏好与已建歌单历史")
    p_ps.add_argument("--scene", default="", help="仅查看指定风格分桶（附带全局共性与该风格历史）")
    p_ps.add_argument("--json", action="store_true")
    p_ps.set_defaults(func=cmd_profile_show)

    p_pl = prof_sub.add_parser("list", help="列出所有已建立的风格/场景分桶")
    p_pl.add_argument("--json", action="store_true")
    p_pl.set_defaults(func=cmd_profile_list)

    p_pu = prof_sub.add_parser("update", help="按用户反馈更新全局或指定风格偏好")
    p_pu.add_argument("--scene", default="", help="风格/场景标识（如 cantopop-90s、city-pop、workout；留空则更新全局共性）")
    p_pu.add_argument("--label", default="", help="风格分桶的可读名称（如 '90年代都市港风'）")
    p_pu.add_argument("--like", nargs="*", help="标记喜欢的歌，如 '歌手 - 歌名'")
    p_pu.add_argument("--dislike", nargs="*", help="标记不感冒/跳过的歌")
    p_pu.add_argument("--remove-like", nargs="*", help="从喜欢列表移除")
    p_pu.add_argument("--remove-dislike", nargs="*", help="从不感冒列表移除")
    p_pu.add_argument("--prefer", nargs="*", help="追加正向风格/氛围标签")
    p_pu.add_argument("--avoid", nargs="*", help="追加避雷风格/情绪标签")
    p_pu.add_argument("--remove-prefer", nargs="*", help="移除正向标签")
    p_pu.add_argument("--remove-avoid", nargs="*", help="移除避雷标签")
    p_pu.add_argument("--note", nargs="*", help="补充品味画像说明")
    p_pu.add_argument("--json", action="store_true")
    p_pu.set_defaults(func=cmd_profile_update)

    p_pd = prof_sub.add_parser("delete", help="删除指定风格/场景分桶")
    p_pd.add_argument("--scene", required=True, help="要删除的风格/场景标识")
    p_pd.add_argument("--json", action="store_true")
    p_pd.set_defaults(func=cmd_profile_delete)

    p_pr = prof_sub.add_parser("reset", help="清空整份本机听歌偏好档案")
    p_pr.add_argument("--json", action="store_true")
    p_pr.set_defaults(func=cmd_profile_reset)

    p_sf = sub.add_parser("sync-feedback", help="回读已生成歌单的红心收藏与手动删除，自动提炼隐式喜好反馈")
    p_sf.add_argument("--playlist-id", type=int, help="目标歌单 ID（留空时自动读取本地历史中最近一次建单）")
    p_sf.add_argument("--scene", default="", help="关联的风格分桶（留空时自动继承历史记录中的 scene）")
    p_sf.add_argument("--label", default="", help="当分桶不存在时新建的可读名称")
    p_sf.add_argument("--other-playlist-ids", type=int, nargs="*", help="额外检查是否收藏进了这些自建歌单 ID")
    p_sf.add_argument("--exact-id-only", action="store_true", help="仅按歌曲 ID 精确比对，不做同歌不同专辑版本兜底")
    p_sf.add_argument("--apply", action="store_true", help="自动将识别出的喜欢/删除结果写入对应风格偏好档案")
    p_sf.add_argument("--json", action="store_true")
    p_sf.set_defaults(func=cmd_sync_feedback)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except requests.RequestException as exc:
        output_result({"ok": False, "error": "NETWORK_ERROR", "message": str(exc)}, getattr(args, "json", False))
        return 1
    except Exception as exc:
        output_result({"ok": False, "error": "RUNTIME_ERROR", "message": str(exc)}, getattr(args, "json", False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
