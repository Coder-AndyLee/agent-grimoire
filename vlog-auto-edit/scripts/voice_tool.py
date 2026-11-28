#!/usr/bin/env python3
"""本地 MLX 语音合成与本人声音克隆工具（基于 mlx-audio 0.6.8）。

核心工程约定（依据本机源码实测）：
1. qwen3_tts.Model.generate 的 speed 参数尚未实现，故语速收敛统一通过 FFmpeg atempo (0.92~1.08) 完成。
2. Qwen3-TTS-1.7B-Base 必须传入 ref_text 才会进入高还原 _generate_icl 分支；未显式传入时自动用 mlx-whisper 转写。
3. 内置按 (text, model, ref_hash, params) 的磁盘缓存、首尾静音精确裁剪、可选 mlx-whisper CER 质检重抽。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from common import VLOG_ROOT, tool_path

PRESETS = {
    "custom": "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit",
    "design": "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit",
    "qwen3-clone": "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit",
    "indextts15": "mlx-community/IndexTTS-1.5",
}

DEFAULT_TEXT = "刚出车站就起风了，海边的空气咸咸的。"
DEFAULT_INSTRUCT = "用平静放松、低语速、像和朋友深夜聊天的自然中文口吻，不要播音腔。"

_CN_DIGITS = "零一二三四五六七八九"
_MODEL_CACHE: dict[str, object] = {}


@dataclass(frozen=True)
class SynthesisResult:
    wav_path: Path
    duration_sec: float
    sample_rate: int
    effective_chars: int
    cps: float
    from_cache: bool
    cer: float | None = None
    atempo_applied: float = 1.0


def _ffmpeg() -> str:
    return tool_path("ffmpeg")


def _int_to_zh(n: int) -> str:
    """将常见两位/三位数字转口语中文读法，四位年份逐位读。"""
    if n < 0:
        return "负" + _int_to_zh(-n)
    if n < 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + ("" if n == 10 else _CN_DIGITS[n % 10])
    if n < 100:
        tens, ones = divmod(n, 10)
        return _CN_DIGITS[tens] + "十" + ("" if ones == 0 else _CN_DIGITS[ones])
    if 1900 <= n <= 2099:
        return "".join(_CN_DIGITS[int(ch)] for ch in str(n))
    return "".join(_CN_DIGITS[int(ch)] for ch in str(n))


def normalize_zh_numbers(text: str) -> str:
    """把时间/小数/整数转为中文口语读法，防止 TTS 误读且让字数估算准确。"""
    text = re.sub(
        r"(\d{1,2}):(\d{2})",
        lambda m: f"{_int_to_zh(int(m.group(1)))}点"
        + ("整" if int(m.group(2)) == 0 else f"{_int_to_zh(int(m.group(2)))}分"),
        text,
    )
    text = re.sub(
        r"(\d+)\.(\d+)",
        lambda m: _int_to_zh(int(m.group(1)))
        + "点"
        + "".join(_CN_DIGITS[int(ch)] for ch in m.group(2)),
        text,
    )
    return re.sub(r"\d+", lambda m: _int_to_zh(int(m.group(0))), text)


def count_zh_chars(text: str) -> int:
    normalized = normalize_zh_numbers(text)
    return len(re.findall(r"[\u4e00-\u9fffA-Za-z]", normalized))


def normalize_ref_audio(src: Path, dst: Path, max_sec: float = 20.0) -> Path:
    """将任意格式参考音频/视频标准化为 24kHz 单声道 WAV，裁静音并做响度归一。"""
    af = (
        "highpass=f=80,"
        "silenceremove=start_periods=1:start_silence=0.1:start_threshold=-42dB,"
        "areverse,silenceremove=start_periods=1:start_silence=0.1:start_threshold=-42dB,areverse,"
        "loudnorm=I=-16:TP=-1.5:LRA=11"
    )
    cmd = [
        _ffmpeg(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-t",
        f"{max_sec:.2f}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-af",
        af,
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    subprocess.run(cmd, check=True)
    return dst


def auto_transcribe_ref(wav_path: Path) -> str:
    """使用本地 mlx-whisper 转写参考干声，供 Qwen3-TTS 1.7B Base 激活 ICL 克隆。"""
    import mlx_whisper

    res = mlx_whisper.transcribe(
        str(wav_path),
        path_or_hf_repo="mlx-community/whisper-small-mlx",
        language="zh",
    )
    text = str(res.get("text", "")).strip()
    if not text:
        raise RuntimeError(f"无法从参考音频转写出有效文本，请通过 --ref-text 手动提供: {wav_path}")
    return text


def trim_silence_edges(audio: np.ndarray, sample_rate: int, threshold_db: float = -40.0) -> np.ndarray:
    """用 numpy 精确裁剪生成音频的首尾静音，保留 30ms 自然起落气口。"""
    if audio.size == 0:
        return audio
    amp_thresh = 10.0 ** (threshold_db / 20.0)
    active = np.flatnonzero(np.abs(audio) > amp_thresh)
    if active.size == 0:
        return audio
    pad = int(sample_rate * 0.03)
    start = max(0, int(active[0]) - pad)
    end = min(audio.size, int(active[-1]) + pad)
    return audio[start:end]


def apply_atempo(src_wav: Path, dst_wav: Path, factor: float) -> Path:
    """用 FFmpeg atempo 在无感区间 (0.92~1.08) 调整语速，弥补 qwen3_tts speed 未实现。"""
    clamped = max(0.92, min(1.08, factor))
    if abs(clamped - 1.0) < 0.01:
        if src_wav != dst_wav:
            dst_wav.write_bytes(src_wav.read_bytes())
        return dst_wav
    cmd = [
        _ffmpeg(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_wav),
        "-af",
        f"atempo={clamped:.4f}",
        "-c:a",
        "pcm_s16le",
        str(dst_wav),
    ]
    subprocess.run(cmd, check=True)
    return dst_wav


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def compute_cer(expected_text: str, wav_path: Path) -> float:
    """用 mlx-whisper 对合成音频做字错率质检，捕获吞字或复读。"""
    import mlx_whisper

    res = mlx_whisper.transcribe(
        str(wav_path),
        path_or_hf_repo="mlx-community/whisper-small-mlx",
        language="zh",
    )
    hyp = "".join(re.findall(r"[\u4e00-\u9fffA-Za-z]", str(res.get("text", ""))))
    ref = "".join(re.findall(r"[\u4e00-\u9fffA-Za-z]", normalize_zh_numbers(expected_text)))
    if not ref:
        return 0.0
    return _levenshtein(ref, hyp) / float(len(ref))


def _load_tts_model(model_id: str):
    if model_id not in _MODEL_CACHE:
        from mlx_audio.tts.utils import load_model

        _MODEL_CACHE[model_id] = load_model(model_id)
    return _MODEL_CACHE[model_id]


def synthesize_block(
    *,
    text: str,
    out_path: Path,
    mode: str = "custom",
    model_id: str = "",
    voice: str = "Vivian",
    instruct: str = DEFAULT_INSTRUCT,
    ref_audio: Path | None = None,
    ref_text: str = "",
    lang: str = "zh",
    target_sec: float | None = None,
    seed: int = 42,
    cache_dir: Path | None = None,
    check_cer: bool = False,
    cer_threshold: float = 0.08,
    max_retries: int = 2,
) -> SynthesisResult:
    """合成单句旁白（支持缓存、克隆、静音裁剪、CER 质检重抽与 atempo 时长微调）。"""
    import mlx.core as mx

    resolved_model = model_id or PRESETS[mode]
    spoken_text = normalize_zh_numbers(text.strip())
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ref_hash = ""
    if ref_audio is not None:
        ref_audio = ref_audio.expanduser().resolve()
        if not ref_audio.exists():
            raise FileNotFoundError(f"参考干声不存在: {ref_audio}")
        ref_hash = hashlib.sha256(ref_audio.read_bytes()).hexdigest()[:12]
    elif mode in ("qwen3-clone", "indextts15"):
        raise ValueError(f"模式 {mode} 必须提供 ref_audio（10~20s 本人参考干声）")

    cache_key_payload = {
        "mode": mode,
        "model": resolved_model,
        "text": spoken_text,
        "voice": voice if mode == "custom" else "",
        "instruct": instruct if mode in ("custom", "design") else "",
        "ref_hash": ref_hash,
        "ref_text": ref_text,
        "target_sec": round(target_sec, 2) if target_sec else None,
        "seed": seed,
    }
    cache_hash = hashlib.sha256(
        json.dumps(cache_key_payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()[:16]

    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached_wav = cache_dir / f"{cache_hash}.wav"
        if cached_wav.exists():
            data, sr = sf.read(str(cached_wav), dtype="float32")
            out_path.write_bytes(cached_wav.read_bytes())
            dur = len(data) / float(sr)
            chars = count_zh_chars(spoken_text)
            return SynthesisResult(out_path, dur, sr, chars, chars / max(dur, 1e-3), True)

    model = _load_tts_model(resolved_model)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        ref_wav_str: str | None = None
        effective_ref_text = ref_text.strip()

        if ref_audio is not None:
            norm_ref = normalize_ref_audio(ref_audio, tmp / "ref_24k.wav")
            ref_wav_str = str(norm_ref)
            # Qwen3-TTS-1.7B-Base 必须传 ref_text 才走 _generate_icl 高还原分支
            if mode == "qwen3-clone" and not effective_ref_text:
                effective_ref_text = auto_transcribe_ref(norm_ref)

        best_wav: Path | None = None
        best_cer: float | None = None
        best_sr = int(getattr(model, "sample_rate", 24000))

        for attempt in range(max_retries + 1):
            mx.random.seed(seed + attempt * 97)
            gen_kwargs: dict = {"text": spoken_text}
            if mode == "custom":
                gen_kwargs.update(voice=voice, instruct=instruct, lang_code=lang)
            elif mode == "design":
                gen_kwargs.update(instruct=instruct, lang_code=lang)
            elif mode == "qwen3-clone":
                gen_kwargs.update(
                    ref_audio=ref_wav_str,
                    ref_text=effective_ref_text,
                    lang_code=lang,
                )
            elif mode == "indextts15":
                gen_kwargs.update(ref_audio=ref_wav_str)

            chunks: list[np.ndarray] = []
            sr = best_sr
            for res in model.generate(**gen_kwargs):
                arr = np.asarray(res.audio, dtype=np.float32).squeeze()
                if arr.size > 0:
                    chunks.append(arr)
                if getattr(res, "sample_rate", None):
                    sr = int(res.sample_rate)

            if not chunks:
                continue

            trimmed = trim_silence_edges(np.concatenate(chunks, axis=0), sr)
            cand_wav = tmp / f"cand_{attempt}.wav"
            sf.write(str(cand_wav), trimmed, sr)
            best_sr = sr

            if not check_cer:
                best_wav = cand_wav
                break

            cer = compute_cer(spoken_text, cand_wav)
            if best_cer is None or cer < best_cer:
                best_cer = cer
                best_wav = cand_wav
            if cer <= cer_threshold:
                break

        if best_wav is None:
            raise RuntimeError("TTS 模型未生成有效音频。")

        raw_data, sr = sf.read(str(best_wav), dtype="float32")
        raw_dur = len(raw_data) / float(sr)
        atempo_factor = 1.0

        if target_sec and target_sec > 0.3:
            ratio = raw_dur / target_sec
            if 0.90 <= ratio <= 1.12 and abs(ratio - 1.0) >= 0.02:
                atempo_factor = max(0.92, min(1.08, ratio))
                apply_atempo(best_wav, out_path, atempo_factor)
            else:
                out_path.write_bytes(best_wav.read_bytes())
        else:
            out_path.write_bytes(best_wav.read_bytes())

    final_data, final_sr = sf.read(str(out_path), dtype="float32")
    final_dur = len(final_data) / float(final_sr)
    if cache_dir is not None:
        (cache_dir / f"{cache_hash}.wav").write_bytes(out_path.read_bytes())

    chars = count_zh_chars(spoken_text)
    return SynthesisResult(
        wav_path=out_path,
        duration_sec=final_dur,
        sample_rate=final_sr,
        effective_chars=chars,
        cps=chars / max(final_dur, 1e-3),
        from_cache=False,
        cer=best_cer,
        atempo_applied=atempo_factor,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="本地 MLX 旅行 Vlog 旁白试听与声音克隆工具")
    parser.add_argument("--mode", choices=list(PRESETS.keys()), default="custom")
    parser.add_argument("--model", default="")
    parser.add_argument("--text", default=DEFAULT_TEXT)
    parser.add_argument("--voice", default="Vivian")
    parser.add_argument("--instruct", default=DEFAULT_INSTRUCT)
    parser.add_argument("--ref-audio", default="")
    parser.add_argument("--ref-text", default="")
    parser.add_argument("--lang", default="zh")
    parser.add_argument("--target-sec", type=float, default=0.0, help="目标时长（秒），偏差在 10%% 内自动用 atempo 微调")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cache-dir", default=str(VLOG_ROOT / "assets/tts_cache"))
    parser.add_argument("--check-cer", action="store_true", help="启用 mlx-whisper 字错率质检重抽")
    parser.add_argument("--out", default=str(VLOG_ROOT / "assets/samples/demo_voice.wav"))
    args = parser.parse_args()

    t0 = time.perf_counter()
    res = synthesize_block(
        text=args.text,
        out_path=Path(args.out),
        mode=args.mode,
        model_id=args.model,
        voice=args.voice,
        instruct=args.instruct,
        ref_audio=Path(args.ref_audio) if args.ref_audio else None,
        ref_text=args.ref_text,
        lang=args.lang,
        target_sec=args.target_sec if args.target_sec > 0 else None,
        seed=args.seed,
        cache_dir=Path(args.cache_dir) if args.cache_dir else None,
        check_cer=args.check_cer,
    )
    elapsed = time.perf_counter() - t0
    print(f"合成完成 -> {res.wav_path}")
    print(
        f"  耗时: {elapsed:.2f}s | 缓存命中: {res.from_cache} | "
        f"时长: {res.duration_sec:.2f}s | 字数: {res.effective_chars} | "
        f"实测语速: {res.cps:.2f} 字/秒 | atempo: {res.atempo_applied:.3f} | CER: {res.cer}"
    )


if __name__ == "__main__":
    main()
