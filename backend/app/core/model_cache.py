"""In-memory cache of the most recently trained ML model per dataset (bounded, not persisted).
A model is only valid for the exact dataset version (number AND data) it was trained on: version numbers are
reused after undo, so the training frame is also tracked by weak reference."""
import weakref
from collections import OrderedDict

MAX_MODELS = 20
_models: "OrderedDict[str, dict]" = OrderedDict()


def put(dataset_id: str, version: int, model: dict, frame=None, result: dict | None = None, params: tuple | None = None) -> None:
    """`result`/`params` keep the evaluation so a report for identical settings need not retrain (training is deterministic)."""
    _models[dataset_id] = {"version": version, "model": model, "result": result, "params": params,
                           "frame": weakref.ref(frame) if frame is not None else None}
    _models.move_to_end(dataset_id)
    while len(_models) > MAX_MODELS:
        _models.popitem(last=False)


def get(dataset_id: str):
    return _models.get(dataset_id)


def is_current(entry: dict, version: int, frame) -> bool:
    """True only if the cached model was trained on this same version number and this same data object."""
    if entry["version"] != version:
        return False
    ref = entry.get("frame")
    return ref is None or ref() is frame


def clear() -> None:
    _models.clear()


def pop(dataset_id: str) -> None:
    _models.pop(dataset_id, None)
