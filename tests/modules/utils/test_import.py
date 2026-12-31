"""pyobs-core is also installed without the "full" extra, so the package must not need it when it is imported."""

import subprocess
import sys

# packages that only come with the extra, by import name
FULL_ONLY = (
    "asyncinotify",
    "astropydantic",
    "astroquery",
    "ccdproc",
    "cv2",
    "dbus_next",
    "filelock",
    "firebase_admin",
    "influxdb_client",
    "lmfit",
    "nio",
    "pandas",
    "paramiko",
    "photutils",
    "psutil",
    "scipy",
    "sep",
    "sunpy",
    "telegram",
    "tenacity",
    "tornado",
)


def test_import_without_full_extra() -> None:
    # in a new process, since the packages may have been imported here already
    code = f"import sys; sys.modules.update(dict.fromkeys({FULL_ONLY!r})); import pyobs.modules.utils"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
