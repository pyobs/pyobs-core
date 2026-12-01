import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from pyobs.utils.publisher import CsvPublisher
from pyobs.vfs import VirtualFileSystem


def test_package_imports_without_pandas() -> None:
    # pandas is only in the "full" extra; modules like cloudcover install core without it. CI installs all extras,
    # so block pandas in a fresh interpreter to check that importing the publishers doesn't need it.
    code = (
        "import sys; sys.modules['pandas'] = None\n"
        "from pyobs.utils.publisher import Publisher, CsvPublisher, LogPublisher, MultiPublisher\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_csv_publisher_appends_rows(tmp_path: Path) -> None:
    vfs = VirtualFileSystem(roots={"pyobs": {"class": "pyobs.vfs.LocalFile", "root": str(tmp_path)}})
    publisher = CsvPublisher("/pyobs/log.csv", vfs=vfs)

    # no file yet: empty frame
    assert (await publisher.data()).empty

    await publisher(datetime="2026-12-01T20:00:00", value=1.5)
    await publisher(datetime="2026-12-01T20:01:00", value=2.5)

    data = await publisher.data()
    assert list(data.columns) == ["datetime", "value"]
    assert data["value"].tolist() == [1.5, 2.5]
    assert pd.read_csv(tmp_path / "log.csv")["datetime"].tolist() == ["2026-12-01T20:00:00", "2026-12-01T20:01:00"]
