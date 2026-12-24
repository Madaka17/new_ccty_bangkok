"""Write a file so a crash, a failed dump or a reader at the same time never meets a truncated one."""
import json
import os
import threading
import time

# Windows can refuse os.replace while a reader (antivirus, the monitor app) holds the target open
REPLACE_RETRIES = 5


def write_json_atomic(path, data, **dump_kwargs):
    write_bytes_atomic(path, json.dumps(data, **dump_kwargs).encode("utf-8"))


def write_bytes_atomic(path, data):
    """Write to a per-thread tmp file, fsync, then swap it over path. On failure the old file stays."""
    # The pid keeps two processes writing the same path from sharing one tmp file.
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(REPLACE_RETRIES + 1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == REPLACE_RETRIES:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
