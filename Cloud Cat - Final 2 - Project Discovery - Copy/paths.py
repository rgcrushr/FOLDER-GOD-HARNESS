"""Project-root paths, atomic persistence, and legacy data migration.

Application settings and SIM data live beside this module; multi-file state
and transcript archives are grouped in a dedicated subfolder.
"""
import os
import glob
import shutil
import json
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Settings shared by every entry point.
SETTINGS_FILE = os.path.join(BASE_DIR, "bench_settings.json")

# Single-file source memory (cleared when multi-file mode starts).
SOURCE_CONTEXT_FILE = os.path.join(BASE_DIR, "bench_source_context.txt")

# Engineering SIM (ratings, retrospectives, diary, summary).
SIM_DIARY_FILE = os.path.join(BASE_DIR, "sim_diary.jsonl")
SIM_SUMMARY_FILE = os.path.join(BASE_DIR, "sim_summary.txt")
SIM_ERROR_FILE = os.path.join(BASE_DIR, "sim_error.txt")

# Multi-file project mode state and timestamped conversation archives.
# Keep these together so the harness root does not accumulate JSON snapshots.
MULTI_FILE_DATA_DIR = os.path.join(BASE_DIR, "multi_file_memory")
os.makedirs(MULTI_FILE_DATA_DIR, exist_ok=True)
MULTI_FILE_STATE_FILE = os.path.join(MULTI_FILE_DATA_DIR, "multi_file_state.json")

def _migrate_multi_file_jsons():
    """Move legacy root-level multi-file state/archive JSONs into their folder.

    Never overwrite an existing destination; preserve both files on collision.
    """
    pattern = os.path.join(BASE_DIR, "multi_file_state*.json")
    for source in glob.glob(pattern):
        destination = os.path.join(MULTI_FILE_DATA_DIR, os.path.basename(source))
        if os.path.abspath(source) == os.path.abspath(destination):
            continue
        if os.path.exists(destination):
            stem, ext = os.path.splitext(os.path.basename(source))
            suffix = 1
            while os.path.exists(destination):
                destination = os.path.join(
                    MULTI_FILE_DATA_DIR, f"{stem}_migrated_{suffix}{ext}")
                suffix += 1
        try:
            shutil.move(source, destination)
        except OSError as exc:
            print(f"[PATHS] Could not move {source} into multi_file_memory: {exc}")

_migrate_multi_file_jsons()


def atomic_write(path, content):
    """Atomically replace a text file using a unique same-directory temp file.

    Unique temporary names prevent concurrent SIM/state writes from colliding.
    The temporary file is closed before os.replace for Windows compatibility.
    """
    path = os.fspath(path)
    directory = os.path.dirname(os.path.abspath(path))
    prefix = f".{os.path.basename(path)}."
    fd, temporary = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def append_jsonl(path, entry):
    """Append one JSON object as a single line to a JSONL file."""
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


def clear_source_context():
    """Remove any leftover legacy source file. Returns success."""
    try:
        if os.path.exists(SOURCE_CONTEXT_FILE):
            os.remove(SOURCE_CONTEXT_FILE)
        return True
    except OSError:
        return False
