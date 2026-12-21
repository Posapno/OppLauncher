"""Генерация ритм-чартов по ударам, басу и запасному BPM-паттерну."""

from array import array
from dataclasses import dataclass
import logging
import math
from pathlib import Path
import statistics
import struct
import sys
import wave
from typing import Optional

try:
    from .config import DEFAULT_BPM, DIFFICULTIES
except ImportError:
    from config import DEFAULT_BPM, DIFFICULTIES


LOGGER = logging.getLogger(__name__)
WINDOW_SECONDS = 0.05
BASS_CUTOFF_HZ = 160.0


@dataclass(frozen=True)
class NoteEvent:
    time: float
    lane: int
    strength: float = 0.0
    bass: bool = False


@dataclass(frozen=True)
class _Candidate:
    time: float
    strength: float
    bass: bool


def combo_multiplier(combo: int) -> int:
    """Множитель для счётчика до следующего попадания."""
    return min(4, 1 + max(0, combo) // 10)


def _detect_spikes(energy, step_seconds: float, bass: bool) -> list[_Candidate]:
    """Находит локальные всплески, заметно превосходящие соседние окна."""
    values = [max(0.0, float(value)) for value in energy]
    if len(values) < 3:
        return []
    peak = max(values)
    if peak <= 1e-12:
        return []
    median = statistics.median(values)
    threshold = max(median * 1.18, peak * 0.07)
    found = []
    for index in range(1, len(values) - 1):
        value = values[index]
        neighbors = (values[index - 1] + values[index + 1]) * 0.5
        if (
            value >= values[index - 1]
            and value > values[index + 1]
            and value >= threshold
            and value > neighbors * 1.22
        ):
            found.append(_Candidate(index * step_seconds, min(1.0, value / peak), bass))
    return found


def _decode_pcm(raw: bytes, sample_rate: int, channels: int, sample_width: int):
    """Возвращает моно-RMS и басовую энергию для последовательных 50 мс окон."""
    if sample_rate <= 0 or channels <= 0 or sample_width not in (1, 2, 3, 4):
        return [], [], 0.0
    frame_bytes = channels * sample_width
    frame_count = len(raw) // frame_bytes
    window_frames = max(1, round(sample_rate * WINDOW_SECONDS))
    window_count = frame_count // window_frames
    if window_count == 0:
        return [], [], frame_count / sample_rate

    try:
        import numpy as np

        if sample_width == 1:
            samples = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128
            scale = 128.0
        elif sample_width == 2:
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            scale = 32768.0
        elif sample_width == 3:
            bytes_3 = np.frombuffer(raw[: frame_count * frame_bytes], dtype=np.uint8)
            bytes_3 = bytes_3.reshape(-1, 3).astype(np.int32)
            samples = bytes_3[:, 0] | (bytes_3[:, 1] << 8) | (bytes_3[:, 2] << 16)
            samples = samples.astype(np.int32)
            samples[samples & 0x800000 != 0] -= 0x1000000
            samples = samples.astype(np.float32)
            scale = 8388608.0
        else:
            samples = np.frombuffer(raw, dtype="<i4").astype(np.float32)
            scale = 2147483648.0

        mono = samples[: frame_count * channels].reshape(-1, channels).mean(axis=1) / scale
        mono = mono[: window_count * window_frames]
        windows = mono.reshape(window_count, window_frames)
        rms = []
        bass_energy = []
        taper = np.hanning(window_frames).astype(np.float32)
        frequencies = np.fft.rfftfreq(window_frames, d=1.0 / sample_rate)
        bass_bins = (frequencies > 0) & (frequencies <= BASS_CUTOFF_HZ)
        for start in range(0, window_count, 128):
            batch = windows[start : start + 128]
            rms.extend(np.sqrt(np.mean(batch * batch, axis=1)).tolist())
            spectrum = np.fft.rfft(batch * taper, axis=1)
            power = np.abs(spectrum[:, bass_bins]) ** 2
            if power.shape[1]:
                bass_energy.extend(np.sqrt(np.mean(power, axis=1)).tolist())
            else:
                bass_energy.extend([0.0] * len(batch))
        return rms, bass_energy, frame_count / sample_rate
    except ImportError:
        pass

    # Чистый Python fallback для установок без numpy.
    rms = []
    for window in range(window_count):
        start = window * window_frames * frame_bytes
        end = start + window_frames * frame_bytes
        square_sum = 0.0
        sample_count = 0
        for offset in range(start, end, sample_width):
            if sample_width == 1:
                value = raw[offset] - 128
            elif sample_width == 2:
                value = struct.unpack_from("<h", raw, offset)[0]
            elif sample_width == 3:
                value = int.from_bytes(raw[offset : offset + 3], "little", signed=True)
            else:
                value = struct.unpack_from("<i", raw, offset)[0]
            square_sum += float(value) * value
            sample_count += 1
        if sample_width == 1:
            scale = 128.0
        else:
            scale = float(1 << (sample_width * 8 - 1))
        rms.append(math.sqrt(square_sum / max(1, sample_count)) / scale)
    # Без FFT транзиенты RMS служат запасным индикатором басовых ударов.
    return rms, list(rms), frame_count / sample_rate


def _read_waveform(path: Path):
    try:
        with wave.open(str(path), "rb") as audio_file:
            sample_rate = audio_file.getframerate()
            channels = audio_file.getnchannels()
            sample_width = audio_file.getsampwidth()
            raw = audio_file.readframes(audio_file.getnframes())
    except (wave.Error, OSError):
        try:
            from pydub import AudioSegment

            segment = AudioSegment.from_file(str(path))
            sample_rate = segment.frame_rate
            channels = segment.channels
            sample_width = segment.sample_width
            raw = segment.raw_data
        except Exception as exc:
            LOGGER.info("Не удалось декодировать waveform %s: %s", path.name, exc)
            return None

    rms, bass, duration = _decode_pcm(raw, sample_rate, channels, sample_width)
    step = WINDOW_SECONDS
    candidates = _detect_spikes(rms, step, False)
    candidates.extend(_detect_spikes(bass, step, True))
    return candidates, duration, rms, step


def _librosa_analysis(path: Path):
    import librosa
    import numpy as np

    sample_rate = 22050
    hop_length = 512
    samples, sample_rate = librosa.load(str(path), sr=sample_rate, mono=True)
    duration = len(samples) / sample_rate
    onset_envelope = librosa.onset.onset_strength(
        y=samples,
        sr=sample_rate,
        hop_length=hop_length,
    )
    onset_times = librosa.onset.onset_detect(
        onset_envelope=onset_envelope,
        sr=sample_rate,
        hop_length=hop_length,
        units="time",
        backtrack=True,
    )
    tempo, beat_frames = librosa.beat.beat_track(
        onset_envelope=onset_envelope,
        sr=sample_rate,
        hop_length=hop_length,
    )
    try:
        tempo_value = float(np.asarray(tempo).reshape(-1)[0])
    except (TypeError, ValueError, IndexError):
        tempo_value = DEFAULT_BPM
    beat_times = librosa.frames_to_time(beat_frames, sr=sample_rate, hop_length=hop_length)

    spectrum = np.abs(librosa.stft(samples, n_fft=2048, hop_length=hop_length))
    frequencies = librosa.fft_frequencies(sr=sample_rate, n_fft=2048)
    bass_bins = (frequencies > 0) & (frequencies <= BASS_CUTOFF_HZ)
    bass_envelope = np.sqrt(np.mean(spectrum[bass_bins] ** 2, axis=0)) if np.any(bass_bins) else []
    frame_step = hop_length / sample_rate
    rms_envelope = librosa.feature.rms(
        y=samples,
        frame_length=2048,
        hop_length=hop_length,
        center=True,
    )[0]
    candidates = [
        _Candidate(float(timestamp), 0.65, False)
        for timestamp in onset_times
    ]
    candidates.extend(_detect_spikes(bass_envelope, frame_step, True))
    return (
        candidates,
        duration,
        tempo_value,
        [float(value) for value in beat_times],
        rms_envelope.tolist(),
        frame_step,
    )


def _merge_nearby(candidates: list[_Candidate], tolerance: float = 0.075) -> list[_Candidate]:
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda item: item.time)
    groups: list[list[_Candidate]] = []
    for candidate in ordered:
        if not groups or candidate.time - groups[-1][-1].time > tolerance:
            groups.append([candidate])
        else:
            groups[-1].append(candidate)
    merged = []
    for group in groups:
        strongest = max(group, key=lambda item: item.strength)
        merged.append(
            _Candidate(
                strongest.time,
                strongest.strength,
                any(item.bass for item in group),
            )
        )
    return merged


def _infer_bpm(candidates: list[_Candidate], default_bpm: float) -> float:
    intervals = [
        current.time - previous.time
        for previous, current in zip(candidates, candidates[1:])
        if 0.25 <= current.time - previous.time <= 1.5
    ]
    if not intervals:
        return default_bpm
    tempo = 60.0 / statistics.median(intervals)
    while tempo < 60:
        tempo *= 2
    while tempo > 180:
        tempo /= 2
    return max(60.0, min(180.0, tempo))


def _snap_to_grid(candidates: list[_Candidate], bpm: float, beat_times: list[float]):
    beat_interval = 60.0 / max(30.0, min(300.0, bpm))
    anchor = beat_times[0] if beat_times else 0.0
    if len(beat_times) > 1:
        intervals = [
            right - left
            for left, right in zip(beat_times, beat_times[1:])
            if right > left
        ]
        if intervals:
            beat_interval = statistics.median(intervals)
    subdivision = beat_interval / 2.0
    tolerance = min(0.11, subdivision * 0.28)
    snapped = []
    for candidate in candidates:
        grid_index = round((candidate.time - anchor) / subdivision)
        grid_time = anchor + grid_index * subdivision
        timestamp = grid_time if abs(candidate.time - grid_time) <= tolerance else candidate.time
        snapped.append(_Candidate(max(0.0, timestamp), candidate.strength, candidate.bass))
    return _merge_nearby(snapped), beat_interval


def _density_filter(candidates: list[_Candidate], beat_interval: float, difficulty: str):
    density = DIFFICULTIES.get(difficulty, DIFFICULTIES["Normal"])["density"]
    minimum_gap = beat_interval / density * 0.65
    selected = []
    for candidate in sorted(candidates, key=lambda item: item.strength, reverse=True):
        if all(abs(candidate.time - kept.time) >= minimum_gap for kept in selected):
            selected.append(candidate)
    return sorted(selected, key=lambda item: item.time)


def _supplement_sparse_sections(
    candidates: list[_Candidate],
    beat_times: list[float],
    bpm: float,
    duration: float,
    difficulty: str,
    rms_energy: list[float],
    rms_step: float,
) -> list[_Candidate]:
    """Заполняет пропуски на музыкальной сетке только в слышимых участках."""
    if not rms_energy or rms_step <= 0 or duration <= 0:
        return candidates

    intervals = [
        right - left
        for left, right in zip(beat_times, beat_times[1:])
        if 0.25 <= right - left <= 1.5
    ]
    beat_interval = statistics.median(intervals) if intervals else 60.0 / max(30.0, bpm)
    beat_interval = max(0.25, min(1.5, beat_interval))
    density = DIFFICULTIES.get(difficulty, DIFFICULTIES["Normal"])["density"]
    grid_interval = beat_interval / density

    if beat_times:
        beats = sorted(time for time in beat_times if 0 <= time < duration)
        if not beats:
            beats = [0.0]
    else:
        beats = [0.0]
    if density >= 2.0:
        grid_times = list(beats)
        grid_times.extend((left + right) * 0.5 for left, right in zip(beats, beats[1:]))
    elif density < 1.0:
        grid_times = beats[::2]
    else:
        grid_times = list(beats)

    grid_times = sorted(set(grid_times))
    last_grid_time = grid_times[-1] if grid_times else 0.0
    while last_grid_time + grid_interval < duration:
        last_grid_time += grid_interval
        grid_times.append(last_grid_time)

    positive_energy = [max(0.0, float(value)) for value in rms_energy]
    peak_energy = max(positive_energy, default=0.0)
    if peak_energy <= 1e-12:
        return candidates
    nonzero_energy = [value for value in positive_energy if value > peak_energy * 1e-5]
    energy_threshold = max(
        peak_energy * 0.025,
        statistics.median(nonzero_energy) * 0.12 if nonzero_energy else 0.0,
        1e-3,
    )
    radius = max(1, round(0.1 / rms_step))
    minimum_gap = grid_interval * 0.35
    additions = []
    for timestamp in sorted(set(grid_times)):
        if timestamp < 0.5 or timestamp >= duration - 0.1:
            continue
        center = round(timestamp / rms_step)
        start = max(0, center - radius)
        end = min(len(positive_energy), center + radius + 1)
        local_energy = max(positive_energy[start:end], default=0.0)
        if local_energy < energy_threshold:
            continue
        if any(abs(timestamp - item.time) < minimum_gap for item in candidates):
            continue
        if any(abs(timestamp - item.time) < minimum_gap for item in additions):
            continue
        additions.append(
            _Candidate(
                timestamp,
                min(0.6, max(0.2, local_energy / peak_energy)),
                False,
            )
        )
    return sorted(candidates + additions, key=lambda item: item.time)


def _lane_for(candidate: _Candidate, index: int, previous: list[int], cursors: dict[str, int]) -> int:
    if candidate.bass:
        category, choices = "outer", (0, 3)
    elif index and candidate.time - _lane_for.last_time < 0.32:
        category, choices = "inner", (1, 2)
    else:
        category, choices = "regular", (0, 1, 3, 2)
    cursor = cursors.get(category, 0)
    lane = choices[cursor % len(choices)]
    cursors[category] = cursor + 1
    if len(previous) >= 4 and all(last == lane for last in previous[-4:]):
        lane = next(option for option in choices if option != lane)
    previous.append(lane)
    _lane_for.last_time = candidate.time
    return lane


_lane_for.last_time = 0.0


def _make_events(candidates: list[_Candidate], audio_path: Path, difficulty: str) -> list[NoteEvent]:
    seed = sum(audio_path.name.encode("utf-8")) % 4
    previous: list[int] = []
    cursors = {"outer": seed % 2, "inner": seed % 2, "regular": seed % 4}
    events = []
    for index, candidate in enumerate(candidates):
        lane = _lane_for(candidate, index, previous, cursors)
        events.append(NoteEvent(round(candidate.time, 4), lane, candidate.strength, candidate.bass))

    if difficulty == "Hard" and len(candidates) >= 12:
        double_count = min(5, max(1, math.ceil(len(candidates) * 0.05)))
        strongest = sorted(
            enumerate(candidates),
            key=lambda item: item[1].strength,
            reverse=True,
        )
        doubled = []
        for index, candidate in strongest:
            if len(doubled) >= double_count:
                break
            if all(abs(candidate.time - prior) >= 0.65 for prior in doubled):
                primary_lane = events[index].lane
                if primary_lane == 0:
                    second_lane = 1
                elif primary_lane == 3:
                    second_lane = 2
                else:
                    second_lane = 0 if index % 2 == 0 else 3
                events.append(
                    NoteEvent(round(candidate.time, 4), second_lane, candidate.strength, candidate.bass)
                )
                doubled.append(candidate.time)
    return sorted(events, key=lambda event: (event.time, event.lane))


def _fallback_times(duration: float, bpm: float, density: float) -> list[float]:
    beat = 60.0 / max(30.0, min(300.0, bpm))
    interval = beat / density
    first_note = max(1.0, interval * 2)
    times = []
    current = first_note
    while current < max(0.0, duration - 0.15):
        times.append(round(current, 4))
        current += interval
    return times


def generate_beatmap(
    audio_path: str | Path,
    difficulty: str = "Normal",
    bpm: float = DEFAULT_BPM,
    duration: Optional[float] = None,
    use_librosa: bool = True,
) -> list[NoteEvent]:
    """Анализирует атаки и бас; при сбое декодирования создаёт BPM-чарт."""
    path = Path(audio_path)
    settings = DIFFICULTIES.get(difficulty, DIFFICULTIES["Normal"])
    bpm = max(30.0, min(300.0, float(bpm)))
    measured_duration = duration
    candidates: list[_Candidate] = []
    beat_times: list[float] = []
    rms_energy: list[float] = []
    rms_step = WINDOW_SECONDS

    if use_librosa:
        try:
            (
                candidates,
                measured_duration,
                bpm,
                beat_times,
                rms_energy,
                rms_step,
            ) = _librosa_analysis(path)
        except Exception as exc:
            LOGGER.info("librosa не смогла разобрать %s, пробуем 50 мс RMS: %s", path.name, exc)

    if not candidates:
        waveform = _read_waveform(path)
        if waveform:
            candidates, wave_duration, rms_energy, rms_step = waveform
            if wave_duration > 0:
                measured_duration = wave_duration

    if measured_duration is None or measured_duration <= 0:
        measured_duration = 30.0
    if not candidates:
        if rms_energy:
            candidates = _supplement_sparse_sections(
                candidates,
                beat_times,
                bpm,
                measured_duration,
                difficulty,
                rms_energy,
                rms_step,
            )
        if not candidates and not rms_energy:
            times = _fallback_times(measured_duration, bpm, settings["density"])
            candidates = [
                _Candidate(timestamp, 1.0 if index % 4 == 0 else 0.55, index % 2 == 0)
                for index, timestamp in enumerate(times)
            ]
    else:
        candidates = _merge_nearby(candidates)
        candidates = [
            candidate
            for candidate in candidates
            if 0.5 <= candidate.time < measured_duration - 0.1
        ]
        bpm = _infer_bpm(candidates, bpm)
        candidates, beat_interval = _snap_to_grid(candidates, bpm, beat_times)
        candidates = _density_filter(candidates, beat_interval, difficulty)
        candidates = _supplement_sparse_sections(
            candidates,
            beat_times,
            bpm,
            measured_duration,
            difficulty,
            rms_energy,
            rms_step,
        )
        candidates = _density_filter(candidates, beat_interval, difficulty)
        if not candidates:
            if not rms_energy:
                times = _fallback_times(measured_duration, bpm, settings["density"])
                candidates = [
                    _Candidate(timestamp, 1.0 if index % 4 == 0 else 0.55, index % 2 == 0)
                    for index, timestamp in enumerate(times)
                ]

    return _make_events(candidates, path, difficulty)
