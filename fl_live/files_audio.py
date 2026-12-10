"""Measure local renders and prepare loudness comparisons."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Annotated

from pydantic import Field

from .files_spec import FileSpec


class AudioWindow(FileSpec):
    start_s: Annotated[float, Field(ge=0)] = 0
    end_s: Annotated[float, Field(gt=0)] | None = None


class StemPair(FileSpec):
    name: Annotated[str, Field(min_length=1)]
    candidate: str
    reference: str
    candidate_window: AudioWindow | None = None
    reference_window: AudioWindow | None = None


class ABVersion(FileSpec):
    label: Annotated[str, Field(min_length=1)]
    path: str


def _run(command: list[str], path: Path) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=300, check=False
        )
    except FileNotFoundError as exc:
        raise ValueError(f"{command[0]} is required on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{command[0]} timed out measuring {path}") from exc
    if result.returncode:
        raise ValueError(
            f"{command[0]} could not read {path}: {result.stderr.strip()[-900:]}"
        )
    return result


def _path(path: str) -> Path:
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file():
        raise ValueError(f"Expected a local audio file: {source}")
    return source


def _probe(source: Path) -> dict:
    response = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,channels,sample_rate,duration:format=duration",
            "-of",
            "json",
            str(source),
        ],
        source,
    )
    details = json.loads(response.stdout)
    if not details.get("streams"):
        raise ValueError(f"No audio stream in {source}")
    stream = details["streams"][0]
    duration = stream.get("duration")
    if duration in (None, "N/A"):
        duration = details.get("format", {}).get("duration")
    if duration in (None, "N/A"):
        raise ValueError(f"Could not determine audio duration for {source}")
    duration = float(duration)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"Invalid audio duration for {source}")
    return {
        "codec": stream.get("codec_name"),
        "channels": stream["channels"],
        "sample_rate_hz": int(stream["sample_rate"]),
        "duration_s": duration,
    }


def _meter_value(summary: str, pattern: str) -> float | None:
    match = re.search(
        pattern + r"\s+([-+]?\d+(?:\.\d+)?|[-+]?inf)\s+(?:LUFS|LU|dBFS)", summary
    )
    if not match:
        raise ValueError("FFmpeg did not return the expected EBU R128 summary")
    value = float(match[1])
    return value if math.isfinite(value) else None


def measure_audio(path: str, window: AudioWindow | None = None) -> dict:
    """Measure integrated LUFS, LRA, sample peak and true peak from a local render."""
    source = _path(path)
    info = _probe(source)
    window = window or AudioWindow()
    start = window.start_s
    end = info["duration_s"] if window.end_s is None else window.end_s
    if start >= end or end > info["duration_s"] + 0.001:
        raise ValueError(
            f"Audio interval {start}..{end}s is outside {source}'s duration"
        )
    filters = "ebur128=peak=sample+true:framelog=verbose"
    if window.start_s or window.end_s is not None:
        filters = (
            f"atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS,{filters}"
        )
    result = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-nostats",
            "-loglevel",
            "info",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-af",
            filters,
            "-f",
            "null",
            "-",
        ],
        source,
    )
    summary = result.stderr.rsplit("Summary:", 1)[-1]
    lufs = _meter_value(summary, r"\bI:")
    lra = _meter_value(summary, r"\bLRA:")
    sample = _meter_value(summary, r"Sample peak:\s+Peak:")
    true = _meter_value(summary, r"True peak:\s+Peak:")
    # EBU R128 uses a 400 ms block and a -70 LUFS absolute gate. FFmpeg
    # prints -70.0 when the gate leaves no integrated measurement.
    measurable = (
        end - start >= 0.4 and lufs is not None and lufs > -70 and sample is not None
    )
    return {
        "path": str(source),
        **info,
        "measured_range_s": [start, end],
        "integrated_lufs": lufs if measurable else None,
        "loudness_range_lu": lra if measurable else None,
        "sample_peak_dbfs": sample,
        "true_peak_dbtp": true,
        "measurement_note": None
        if measurable
        else "Below the R128 gate or shorter than 400 ms",
    }


def plan_reference_match(pairs: list[StemPair], ceiling_dbtp: float = -1.0) -> dict:
    """Return post-render gain suggestions for explicitly paired stems or mixes."""
    if not math.isfinite(ceiling_dbtp) or ceiling_dbtp > 0:
        raise ValueError("True peak ceiling must be finite and at or below 0 dBTP")
    if not pairs or len({pair.name for pair in pairs}) != len(pairs):
        raise ValueError("Supply at least one pair with a unique name")
    results = []
    for pair in pairs:
        candidate = measure_audio(pair.candidate, pair.candidate_window)
        reference = measure_audio(pair.reference, pair.reference_window)
        row = {"name": pair.name, "candidate": candidate, "reference": reference}
        candidate_lufs = candidate["integrated_lufs"]
        reference_lufs = reference["integrated_lufs"]
        peak = candidate["true_peak_dbtp"]
        if candidate_lufs is None or reference_lufs is None or peak is None:
            results.append({**row, "gain_db": None, "status": "loudness unavailable"})
            continue
        required = reference_lufs - candidate_lufs
        safe = ceiling_dbtp - peak
        suggested = min(required, safe)
        results.append(
            {
                **row,
                "gain_db": round(suggested, 4),
                "gain_for_target_db": round(required, 4),
                "estimated_lufs": round(candidate_lufs + suggested, 4),
                "estimated_true_peak_dbtp": round(peak + suggested, 4),
                "status": "peak capped" if safe < required else "target reachable",
            }
        )
    return {"ceiling_dbtp": ceiling_dbtp, "pairs": results}


def prepare_ab_entry(
    title: str,
    player_directory: str,
    versions: list[ABVersion],
    duration_s: float | None = None,
    served_root: str | None = None,
) -> dict:
    """Prepare a window.AB_PAIRS entry for audio already served by the player's local root."""
    if not title.strip() or len(versions) < 2:
        raise ValueError("An A/B entry needs a title and at least two versions")
    if len({v.label for v in versions}) != len(versions):
        raise ValueError("Each A/B version needs a unique label")
    directory = Path(player_directory).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError(f"Expected an A/B player directory: {directory}")
    root = (
        Path(served_root).expanduser().resolve(strict=True)
        if served_root
        else directory
    )
    if not directory.is_relative_to(root):
        raise ValueError(f"{directory} is outside the A/B server root: {root}")
    paths = [_path(version.path) for version in versions]
    if len(set(paths)) != len(paths):
        raise ValueError("Use a different audio file for each version")
    sources = []
    for path in paths:
        if not path.is_relative_to(root):
            raise ValueError(f"{path} is outside the A/B server root: {root}")
        src = os.path.relpath(path, directory)
        # The player applies encodeURI(), which leaves these URI delimiters alone.
        if any(char in src for char in "#?"):
            raise ValueError(f"The A/B player cannot address {path.name}")
        sources.append(src)
    available_duration = min(_probe(path)["duration_s"] for path in paths)
    if duration_s is None:
        duration_s = available_duration
    if (
        not math.isfinite(duration_s)
        or not 0.4 <= duration_s <= available_duration + 0.001
    ):
        raise ValueError(
            "Comparison duration must be at least 400 ms and fit every version"
        )
    rows = []
    for version, path, source in zip(versions, paths, sources, strict=True):
        stats = measure_audio(str(path), AudioWindow(end_s=duration_s))
        if stats["integrated_lufs"] is None:
            raise ValueError(
                f"Cannot loudness-match {path}: no integrated loudness measurement"
            )
        rows.append(
            {"label": version.label, "src": source, "lufs": stats["integrated_lufs"]}
        )
    return {
        "name": title,
        "duration_s": duration_s,
        "versions": rows,
        "old": rows[0],
        "neu": rows[-1],
    }
