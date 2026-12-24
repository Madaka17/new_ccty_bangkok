"""
Apple GPU (MPS) for the local YOLO models. PyTorch MPS aborts the whole process when several threads
use it at once, so every MPS model call goes through one process-wide lock and the results are moved
to the CPU inside it.
"""
import threading

from backend.core.log import get_logger

log = get_logger("MPS")

_lock = threading.Lock()


def mps_available():
    try:
        import torch
        return bool(torch.backends.mps.is_available())
    except Exception:  # noqa: BLE001 - no torch or no Apple GPU: not available
        return False


class MpsYolo:
    """A YOLO model on MPS. Calls are serialised and the results are on the CPU."""

    def __init__(self, model):
        self.model = model

    @property
    def names(self):
        return self.model.names

    def __call__(self, source, **kwargs):
        with _lock:
            return [r.cpu() for r in self.model(source, **kwargs)]


def on_mps(model):
    """The model on the Apple GPU (wrapped in MpsYolo), or the model unchanged when there is no MPS."""
    if not mps_available():
        return model
    # FP32 on purpose: no .half(), so the results match the CPU.
    try:
        with _lock:
            model.to("mps")
        log.info("model on MPS")
        return MpsYolo(model)
    except Exception as e:  # noqa: BLE001 - MPS is a speed-up, not a requirement
        log.warning(f"MPS skipped: {e}")
        try:
            with _lock:
                model.to("cpu")
        except Exception:  # noqa: BLE001
            pass
        return model


def free_mps():
    """Release cached MPS memory. A no-op without MPS."""
    if not mps_available():
        return
    try:
        import torch
        with _lock:
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001
        pass
