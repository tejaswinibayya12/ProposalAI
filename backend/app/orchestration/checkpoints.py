"""File-based checkpointing so a workflow can resume / reuse valid intermediate results."""
import json, logging, os, tempfile, threading
from ..config import STORAGE_DIR

log = logging.getLogger(__name__)
_lock_guard = threading.Lock()
_project_locks = {}


def _p(project_id: str):
    return STORAGE_DIR / "checkpoints" / f"{project_id}.json"


def _lock(project_id: str):
    with _lock_guard:
        return _project_locks.setdefault(project_id, threading.RLock())


def save(project_id: str, state: dict) -> None:
    path = _p(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock(project_id):
        fd, temporary = tempfile.mkstemp(prefix=f".{project_id}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, default=str)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise


def load(project_id: str) -> dict:
    p = _p(project_id)
    with _lock(project_id):
        if not p.exists():
            return {}
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("checkpoint root must be a JSON object")
            return state
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            log.warning("Ignoring corrupt checkpoint for project %s: %s", project_id, exc)
            return {}


def invalidate(project_id: str) -> None:
    """Call when RFP documents change: all intermediate results become stale."""
    with _lock(project_id):
        if _p(project_id).exists():
            _p(project_id).unlink()
