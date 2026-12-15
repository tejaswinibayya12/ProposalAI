"""In-memory per-project event log consumed by the SSE endpoint (real backend events)."""
import threading, time
_lock = threading.Lock()
_events: dict[str, list[dict]] = {}


def reset(pid): 
    with _lock: _events[pid] = []


def clear(pid):
    with _lock:
        _events.pop(pid, None)


def emit(pid, type_, **data):
    with _lock:
        _events.setdefault(pid, []).append({"i": len(_events.get(pid, [])), "t": time.time(), "type": type_, **data})


def since(pid, i):
    with _lock: return list(_events.get(pid, []))[i:]
