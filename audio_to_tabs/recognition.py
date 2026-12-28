"""Offline instrument separation and note recognition.

No audio or transcript is uploaded. Explicit dependency preparation is
separate from recognition; recognition itself never downloads anything.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable
from urllib.request import urlopen


Progress = Callable[[str], None]
Cancel = Callable[[], bool]

_MODEL_NAME = "htdemucs_6s"
_CHECKPOINT = "5c90dfd2-34c22ccb.th"
_SHA256 = "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd"  # verified official upstream file
_MODEL_URL = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/" + _CHECKPOINT
_MODEL_YAML = "models: ['5c90dfd2']\n"
# Direct user-side retrieval; the frozen package never redistributes the
# FFmpeg executable. Both the original wheel and exact binary are checked.
_FFMPEG_WHEEL_URL = "https://files.pythonhosted.org/packages/a9/1c/1b9c72bf839def47626436ea5ebaf643404f7850482c5fafd71a3deeaa94/imageio_ffmpeg-0.5.1-py3-none-win_amd64.whl"
_FFMPEG_WHEEL_SHA256 = "1521e79e253bedbdd36a547e0cbd94a025ba0b558e17f08fea687d805a0e4698"
_FFMPEG_MEMBER = "imageio_ffmpeg/binaries/ffmpeg-win64-v4.2.2.exe"
_FFMPEG_BINARY_SHA256 = "404fdd541eecc577d8f24bf9a976f1e4209f4292022a41c01f5cc2f1b0d375ac"
_FFMPEG_MAX_WHEEL_BYTES = 30 * 1024 * 1024
_FFMPEG_MAX_BINARY_BYTES = 120 * 1024 * 1024
_AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aiff", ".aif", ".wma"}


@dataclass(frozen=True)
class NoteEvent:
    """A detected MIDI pitch (sounding pitch), seconds, and strength in [0, 1].

    confidence is the Basic Pitch note activation/amplitude proxy, not a
    calibrated probability that the note or original fingering is correct.
    """
    start: float
    end: float
    midi: int
    confidence: float


@dataclass(frozen=True)
class RecognitionSettings:
    """Optional Basic Pitch sensitivity controls; None preserves instrument defaults.

    These are model activation thresholds, not percentages of correctness.
    Stricter settings can reduce false positives but also lose valid quiet or
    quick notes. Disabling melodia removes the frame-driven recovery of notes.
    """

    onset_threshold: float | None = None
    frame_threshold: float | None = None
    minimum_note_ms: float | None = None
    melodia_trick: bool = True

    def __post_init__(self) -> None:
        for name in ("onset_threshold", "frame_threshold"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 < value <= 1
            ):
                raise ValueError(f"{name}: ожидается число больше 0 и не больше 1.")
        value = self.minimum_note_ms
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 10 <= value <= 2000
        ):
            raise ValueError("minimum_note_ms: ожидается число от 10 до 2000 мс.")
        if not isinstance(self.melodia_trick, bool):
            raise ValueError("melodia_trick: ожидается логическое значение.")

    def prediction_kwargs(self, instrument: str) -> dict[str, float | bool]:
        _validate_instrument(instrument)
        bass = instrument == "bass"
        return {
            "onset_threshold": self.onset_threshold if self.onset_threshold is not None else (0.6 if bass else 0.5),
            "frame_threshold": self.frame_threshold if self.frame_threshold is not None else (0.48 if bass else 0.3),
            "minimum_note_length": self.minimum_note_ms if self.minimum_note_ms is not None else (110.0 if bass else 85.0),
            "melodia_trick": self.melodia_trick,
        }


def calibrated_mix_settings(instrument: str) -> RecognitionSettings:
    """Optional exploratory profile calibrated on user-authorized real mixes.

    Not an independently validated replacement for defaults. No song-specific
    templates, timing or pitches are retained.
    """
    _validate_instrument(instrument)
    if instrument == "guitar":
        return RecognitionSettings(.5,.3,65,True)
    return RecognitionSettings(.5,.4,85,True)


class RecognitionError(RuntimeError):
    """Audio recognition could not complete."""


class RecognitionCancelled(RecognitionError):
    """The user cancelled processing."""


def _check_cancel(cancel: Cancel | None) -> None:
    if cancel is not None and cancel():
        raise RecognitionCancelled("Распознавание отменено.")


def _report(progress: Progress | None, text: str) -> None:
    if progress is not None:
        progress(text)


def _validate_instrument(instrument: str) -> str:
    if instrument not in ("guitar", "bass"):
        raise ValueError("Инструмент должен быть guitar или bass.")
    return instrument


def model_directory() -> Path:
    """Return the application-owned local Demucs repository (not the audio folder)."""
    override = os.environ.get("AUDIO_TO_TABS_MODELS")
    if override:
        base = Path(override).expanduser()
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "AudioToTabs" / "models"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "audio-to-tabs" / "models"
    return (base / "demucs").resolve()


def _matching_digest(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    checksum = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
    except OSError:
        return False
    return checksum.hexdigest() == expected

def _checkpoint_ok(path: Path) -> bool:
    return _matching_digest(path, _SHA256)


def _offline_repo() -> Path:
    repo = model_directory()
    if not _checkpoint_ok(repo / _CHECKPOINT):
        raise RecognitionError(
            "Локальные веса Demucs отсутствуют или повреждены. Запустите отдельную "
            "однократную подготовку моделей (prepare_models), либо выберите изолированную дорожку. "
            "Во время распознавания загрузка из интернета запрещена."
        )
    yaml_file = repo / (_MODEL_NAME + ".yaml")
    try:
        if yaml_file.read_text(encoding="utf-8") != _MODEL_YAML:
            raise OSError("invalid model descriptor")
    except OSError as exc:
        raise RecognitionError("Некорректный локальный конфиг Demucs. Повторите подготовку моделей.") from exc
    return repo


def _tools_directory() -> Path:
    override = os.environ.get("AUDIO_TO_TABS_TOOLS")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return (local / "AudioToTabs" / "bin").resolve()
    return (model_directory().parent / "tools").resolve()


def _extract_ffmpeg_wheel(wheel: Path, destination: Path, cancel: Cancel | None) -> None:
    import zipfile
    if not _matching_digest(wheel, _FFMPEG_WHEEL_SHA256):
        raise RecognitionError("Контрольная сумма пакета FFmpeg не совпала.")
    # Never extractall or accept arbitrary paths from the archive. Require
    # one exact known member; stream with a fixed maximum and check binary.
    try:
        with zipfile.ZipFile(wheel) as archive:
            members = [item for item in archive.infolist() if item.filename == _FFMPEG_MEMBER]
            if len(members) != 1 or members[0].is_dir() or not 0 < members[0].file_size <= _FFMPEG_MAX_BINARY_BYTES:
                raise RecognitionError("Не найден ожидаемый исполняемый файл FFmpeg.")
            with archive.open(members[0]) as source, destination.open("wb") as target:
                total = 0
                while chunk := source.read(1024 * 1024):
                    _check_cancel(cancel)
                    total += len(chunk)
                    if total > _FFMPEG_MAX_BINARY_BYTES:
                        raise RecognitionError("Исполняемый файл FFmpeg превышает допустимый размер.")
                    target.write(chunk)
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        if isinstance(exc, RecognitionError): raise
        raise RecognitionError("Не удалось прочитать проверенный пакет FFmpeg.") from exc
    if not _matching_digest(destination, _FFMPEG_BINARY_SHA256):
        raise RecognitionError("Контрольная сумма исполняемого файла FFmpeg не совпала.")


def prepare_tools(progress: Progress | None = None, cancel: Cancel | None = None) -> Path:
    """Explicit one-time preparation of a local FFmpeg dependency.

    Frozen Windows users obtain the exact upstream wheel directly from PyPI.
    This does not install Python, pip, drivers, or any dependency globally.
    No audio filename is accepted and nothing from the user's audio is sent.
    """
    _check_cancel(cancel)
    if not getattr(sys, "frozen", False):
        existing = ffmpeg_executable()
        if existing is None:
            raise RecognitionError("FFmpeg не установлен: запустите обычную установку зависимостей.")
        return Path(existing).resolve()
    if sys.platform != "win32":
        raise RecognitionError("Автоподготовка FFmpeg предусмотрена только для сборки Windows x64.")
    directory = _tools_directory()
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "ffmpeg.exe"
    if _matching_digest(binary, _FFMPEG_BINARY_SHA256):
        return binary
    _report(progress, "Однократная загрузка FFmpeg с официального PyPI…")
    with tempfile.TemporaryDirectory(prefix=".prepare-ffmpeg-", dir=directory) as work:
        wheel = Path(work) / "ffmpeg.whl"
        extracted = Path(work) / "ffmpeg.exe"
        try:
            with urlopen(_FFMPEG_WHEEL_URL, timeout=30) as response, wheel.open("wb") as out:
                if response.geturl() != _FFMPEG_WHEEL_URL:
                    raise RecognitionError("Официальный источник FFmpeg перенаправил загрузку.")
                total = 0
                while chunk := response.read(1024 * 1024):
                    _check_cancel(cancel)
                    total += len(chunk)
                    if total > _FFMPEG_MAX_WHEEL_BYTES:
                        raise RecognitionError("Пакет FFmpeg превышает допустимый размер.")
                    out.write(chunk)
            _extract_ffmpeg_wheel(wheel, extracted, cancel)
            _check_cancel(cancel)
            os.replace(extracted, binary)
        except RecognitionError:
            raise
        except (OSError, ValueError) as exc:
            raise RecognitionError("Не удалось подготовить FFmpeg с официального PyPI.") from exc
    _report(progress, "Локальный FFmpeg готов.")
    return binary


def prepare_models(
    instrument: str = "guitar",
    progress: Progress | None = None,
    cancel: Cancel | None = None,
) -> Path:
    """Explicit one-time Internet operation for the official 6-stem weights.

    Basic Pitch's ONNX weights come from its installed wheel. This function
    downloads Demucs's checkpoint from the upstream Meta Research host and,
    in a frozen Windows build, prepares the separately retrieved FFmpeg tool.
    It takes no song filename and never uploads audio. Both instruments use
    the same weights. A partial download is removed on failure or cancellation.
    """
    _validate_instrument(instrument)
    _check_cancel(cancel)
    if getattr(sys, "frozen", False):
        prepare_tools(progress, cancel)
    repo = model_directory()
    repo.mkdir(parents=True, exist_ok=True)
    checkpoint = repo / _CHECKPOINT
    if not _checkpoint_ok(checkpoint):
        _report(progress, "Однократная загрузка весов Demucs с официального источника…")
        # Use a unique temporary file so cancellation cannot replace/corrupt
        # an already valid checkpoint or expose a partially written pickle.
        fd, name = tempfile.mkstemp(prefix=".demucs-", suffix=".part", dir=repo)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as target, urlopen(_MODEL_URL, timeout=30) as response:
                # The upstream model URL is fixed. Reject redirection elsewhere.
                if response.geturl() != _MODEL_URL:
                    raise RecognitionError("Официальный источник Demucs перенаправил загрузку.")
                total = int(response.headers.get("Content-Length", "0") or "0")
                downloaded = 0
                while True:
                    _check_cancel(cancel)
                    data = response.read(1024 * 1024)
                    if not data:
                        break
                    downloaded += len(data)
                    target.write(data)
                    if downloaded % (16 * 1024 * 1024) == 0:
                        tail = f" / {total // (1024*1024)} МБ" if total else ""
                        _report(progress, f"Загружено {downloaded // (1024*1024)} МБ{tail}…")
            _check_cancel(cancel)
            if not _checkpoint_ok(temporary):
                raise RecognitionError("Контрольная сумма загруженной модели Demucs не совпала.")
            os.replace(temporary, checkpoint)
        except RecognitionError:
            raise
        except (OSError, ValueError) as exc:
            raise RecognitionError("Не удалось загрузить модель Demucs с официального источника.") from exc
        finally:
            temporary.unlink(missing_ok=True)
    # This descriptor is a fixed upstream selector and is not user input.
    (repo / (_MODEL_NAME + ".yaml")).write_text(_MODEL_YAML, encoding="utf-8", newline="\n")
    _report(progress, "Локальная модель Demucs готова.")
    return _offline_repo()


def _audio_path(path: str | os.PathLike[str]) -> Path:
    candidate = Path(path).expanduser().resolve()
    if not candidate.is_file():
        raise RecognitionError("Аудиофайл не найден.")
    if candidate.suffix.lower() not in _AUDIO_EXTENSIONS:
        raise RecognitionError("Неподдерживаемый тип аудиофайла.")
    if candidate.stat().st_size == 0:
        raise RecognitionError("Аудиофайл пуст.")
    return candidate


class _DemucsProgressMonitor:
    """Incrementally read actual tqdm percent tokens from one local process.

    Tqdm writes carriage returns and can split a token across file reads.
    Missing/locked logs stay indeterminate; never invent completion.
    """
    _token = re.compile(rb"[\r\n][ \t]*(\d{1,3})%\|")

    def __init__(self, path: Path, callback: Progress):
        self.path = path
        self.callback = callback
        self.offset = 0
        self.tail = b"\n"
        self.last = -1

    def feed(self, chunk: bytes) -> None:
        data = self.tail + chunk
        for match in self._token.finditer(data):
            value = int(match.group(1))
            if self.last < value <= 100:
                self.last = value
                self.callback(f"Разделение микса: {value}%")
        # Enough for any partial percent token, not for unbounded history.
        self.tail = data[-24:]

    def poll(self) -> None:
        try:
            with self.path.open("rb") as stream:
                stream.seek(self.offset)
                while chunk := stream.read(64 * 1024):
                    self.offset += len(chunk)
                    self.feed(chunk)
        except OSError:
            # Progress is advisory, so a not-yet-created or temporarily
            # unreadable child log must not interrupt actual analysis.
            return


def _run_process(
    command: list[str], log_file: Path, cancel: Cancel | None, env: dict[str, str] | None = None,
    *, progress: Progress | None = None, progress_log: Path | None = None,
) -> None:
    # Never use a shell, nor PIPE that could block a child with large logs.
    # The child has no access to the user's audio directory for output.
    _check_cancel(cancel)
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    monitor = _DemucsProgressMonitor(progress_log or log_file, progress) if progress is not None else None
    try:
        with log_file.open("wb") as log:
            process = subprocess.Popen(
                command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=creationflags, env=env,
            )
            try:
                while process.poll() is None:
                    _check_cancel(cancel)
                    if monitor is not None:
                        monitor.poll()
                    time.sleep(0.15)
                if monitor is not None:
                    monitor.poll()
            except BaseException:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise
            if process.returncode:
                raise RecognitionError(
                    "Локальный аудиопроцесс завершился с ошибкой. "
                    "Проверьте формат файла, установку FFmpeg и модели."
                )
    except FileNotFoundError as exc:
        raise RecognitionError("Не найден локальный исполняемый файл обработки аудио.") from exc


def ffmpeg_executable() -> str | None:
    """Find a locally prepared decoder, or the normal source dependency. No download."""
    if getattr(sys, "frozen", False):
        local = _tools_directory() / "ffmpeg.exe"
        return str(local) if _matching_digest(local, _FFMPEG_BINARY_SHA256) else None
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        return shutil.which("ffmpeg")


@dataclass(frozen=True)
class LocalToolsStatus:
    """Presence and integrity of offline preparation, not model inference."""
    ffmpeg: bool
    demucs: bool

    @property
    def ready(self) -> bool:
        return self.ffmpeg and self.demucs


def local_tools_status() -> LocalToolsStatus:
    """Read-only readiness check; no network, writes, or model initialization.

    In a frozen build this hashes the verified FFmpeg binary and Demucs
    checkpoint (roughly 117 MB combined). Use a GUI background worker,
    not the UI/event thread. It verifies the local descriptor as well.
    Ordinary source mode checks the installed decoder's path.
    """
    try:
        decoder = ffmpeg_executable()
        ffmpeg_ready = bool(decoder and (Path(decoder).is_file() or shutil.which(decoder)))
    except (OSError, RuntimeError, ValueError):
        ffmpeg_ready = False
    try:
        _offline_repo()
        demucs_ready = True
    except (OSError, RuntimeError, ValueError):
        demucs_ready = False
    return LocalToolsStatus(ffmpeg_ready, demucs_ready)


def _decode(source: Path, temp: Path, cancel: Cancel | None) -> Path:
    """Use a local FFmpeg process, when available, for robust codec support."""
    ffmpeg = ffmpeg_executable()
    if ffmpeg is None:
        if source.suffix.lower() in {".wav", ".flac", ".aiff", ".aif", ".ogg"}:
            return source
        raise RecognitionError("Для этого формата нужен локальный FFmpeg. Запустите отдельную подготовку инструментов (prepare-tools).")
    output = temp / "input.wav"
    _run_process([
        ffmpeg, "-nostdin", "-v", "error", "-y",
        "-protocol_whitelist", "file,pipe,data", "-i", str(source),
        "-map", "0:a:0", "-vn", "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2",
        str(output),
    ], temp / "ffmpeg.log", cancel)
    if not output.is_file() or output.stat().st_size <= 44:
        raise RecognitionError("В файле нет декодируемого звука.")
    return output


def _demucs_args(source: Path, instrument: str, output: Path, repo: Path) -> list[str]:
    return [
        "-n", _MODEL_NAME, "--repo", str(repo), "-d", "cpu",
        "--shifts", "0", "-j", "1", "--two-stems", instrument,
        "--out", str(output), str(source),
    ]


def _demucs_command(source: Path, instrument: str, output: Path, repo: Path, worker_log: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        # A PyInstaller executable is not a Python interpreter. Relaunch
        # the same app in narrowly scoped internal worker mode instead.
        return [
            sys.executable, "--demucs-worker", "--source", str(source),
            "--instrument", instrument, "--out", str(output),
            "--log", str(worker_log),
        ]
    return [sys.executable, "-m", "demucs", *_demucs_args(source, instrument, output, repo)]


def demucs_worker(arguments: list[str]) -> int:
    """Private process entry for the frozen GUI, never a remote model selector."""
    import argparse
    from contextlib import redirect_stdout, redirect_stderr

    parser = argparse.ArgumentParser(prog="audio-to-tabs --demucs-worker")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--instrument", choices=("guitar", "bass"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    # A windowed PyInstaller executable may have None for all standard
    # streams. Set safe stream fallbacks before argparse/imports.
    fallback = None
    if sys.stdout is None or sys.stderr is None:
        fallback = open(os.devnull, "w", encoding="utf-8")
    try:
        with redirect_stdout(sys.stdout or fallback), redirect_stderr(sys.stderr or fallback):
            options = parser.parse_args(arguments)
            # Separate log from the launcher's inherited pipe/file: avoids
            # sharing a writable file handle on Windows.
            with options.log.open("w", encoding="utf-8", errors="backslashreplace", buffering=1) as log:
                with redirect_stdout(log), redirect_stderr(log):
                    try:
                        source = _audio_path(options.source)
                        repo = _offline_repo()
                        from demucs.separate import main as separate_main
                        separate_main(_demucs_args(source, options.instrument, options.out, repo))
                        return 0
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        return 2
    finally:
        if fallback is not None:
            fallback.close()


def _separate(
    source: Path, instrument: str, temp: Path, progress: Progress | None, cancel: Cancel | None
) -> Path:
    # Validate exactly the official file/config before importing or launching
    # Demucs. --repo makes it use LocalRepo, not the upstream RemoteRepo.
    repo = _offline_repo()
    ffmpeg = ffmpeg_executable()
    if ffmpeg is None:
        raise RecognitionError("Для разделения микса нужен FFmpeg. Запустите отдельную подготовку инструментов (prepare-tools) или установите зависимости исходной версии.")
    # Demucs invokes the executable by name. Give only this child a temporary
    # tool directory; no system PATH mutation or global installation.
    child_env = os.environ.copy()
    # The windowed executable is relaunched as an internal worker. It must
    # never show the application bootloader splash above the active GUI.
    child_env["PYINSTALLER_SUPPRESS_SPLASH_SCREEN"] = "1"
    if getattr(sys, "frozen", False) or not shutil.which("ffmpeg"):
        tools_dir = temp / "tools"
        tools_dir.mkdir()
        binary = tools_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        shutil.copy2(ffmpeg, binary)
        child_env["PATH"] = str(tools_dir) + os.pathsep + child_env.get("PATH", "")
    import importlib.util
    if importlib.util.find_spec("demucs") is None:
        raise RecognitionError("Demucs не установлен. Установите зависимости разделения микса.")
    _report(progress, "Разделение микса на компьютере (CPU; это может занять несколько минут)…")
    output = temp / "stems"
    worker_log = temp / "demucs-worker.log"
    command = _demucs_command(source, instrument, output, repo, worker_log)
    actual_log = worker_log if getattr(sys, "frozen", False) else temp / "demucs.log"
    _run_process(command, temp / "demucs.log", cancel, env=child_env,
                 progress=progress, progress_log=actual_log)
    stem = output / _MODEL_NAME / source.stem / (instrument + ".wav")
    if not stem.is_file():
        raise RecognitionError("Demucs завершился, но не выдал дорожку выбранного инструмента.")
    return stem


@lru_cache(maxsize=1)
def _load_basic_pitch():
    # Basic Pitch imports heavyweight runtimes opportunistically at startup.
    # Explicitly choose its bundled ONNX model, never a remote URL.
    try:
        from basic_pitch import FilenameSuffix, build_icassp_2022_model_path
        from basic_pitch.inference import Model, predict
    except ImportError as exc:
        raise RecognitionError("Basic Pitch или ONNX Runtime не установлены. Запустите установку зависимостей.") from exc
    model_path = Path(build_icassp_2022_model_path(FilenameSuffix.onnx))
    if not model_path.is_file():
        raise RecognitionError("В установленном Basic Pitch отсутствуют локальные ONNX-веса.")
    try:
        return predict, Model(model_path)
    except (ValueError, RuntimeError, OSError) as exc:
        raise RecognitionError("Не удалось загрузить локальную модель Basic Pitch ONNX.") from exc


def recognize(
    path: str | os.PathLike[str],
    instrument: str = "guitar",
    isolated: bool = False,
    progress: Progress | None = None,
    cancel: Cancel | None = None,
    *,
    settings: RecognitionSettings | None = None,
) -> list[NoteEvent]:
    """Recognize notes from an authorized local audio file without network.

    isolated=True skips Demucs completely. The caller should select it only
    for an already isolated guitar/bass recording; it is not automatic
    instrument classification. Demucs guitar isolation is experimental.
    Pitch bends are not yet retained in tablature. Basic Pitch inference is
    a blocking call; cancellation is checked immediately before/after it.
    """
    instrument = _validate_instrument(instrument)
    if settings is not None and not isinstance(settings, RecognitionSettings):
        raise ValueError("settings должен быть RecognitionSettings.")
    prediction_kwargs = (settings or RecognitionSettings()).prediction_kwargs(instrument)
    source = _audio_path(path)
    _check_cancel(cancel)
    # Preflight cached weights before any time-consuming decode.
    if not isolated:
        _offline_repo()
    try:
        with tempfile.TemporaryDirectory(prefix="audio-to-tabs-") as work:
            temp = Path(work)
            _report(progress, "Декодирование локального аудиофайла…")
            decoded = _decode(source, temp, cancel)
            stem = decoded if isolated else _separate(decoded, instrument, temp, progress, cancel)
            _check_cancel(cancel)
            _report(progress, "Распознавание высоты нот и времени (Basic Pitch ONNX)…")
            predict, model = _load_basic_pitch()
            # Do not constrain to standard guitar/bass notes: custom tuning can
            # change playable range. The arrangement stage must flag impossible
            # notes. Bass uses stricter energy thresholds to reduce harmonic false positives;
            # this can miss quiet or very short notes (no invented notes).
            _, _, events = predict(
                str(stem), model,
                **prediction_kwargs,
            )
            _check_cancel(cancel)
    except RecognitionError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        raise RecognitionError(
            "Не удалось распознать аудио локально. Проверьте целостность "
            "файла и установку зависимостей."
        ) from exc
    result: list[NoteEvent] = []
    for start, end, midi, amplitude, *_ in events:
        start, end, amplitude, midi = float(start), float(end), float(amplitude), int(midi)
        if not (math.isfinite(start) and math.isfinite(end) and math.isfinite(amplitude)):
            continue
        start = max(start, 0.0)
        if end <= start or not 0 <= midi <= 127:
            continue
        result.append(NoteEvent(start, end, midi, max(0.0, min(1.0, amplitude))))
    result.sort(key=lambda event: (event.start, event.midi, event.end))
    _report(progress, f"Распознано нот: {len(result)}")
    return result
