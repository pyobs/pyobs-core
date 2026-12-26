#!/usr/bin/env python3
"""Replays the comparison of master calibrations with other nights on past data, to choose the limits.

Read only: it lists raw frames and reads their headers, nothing is downloaded or written. Levels are the median over
the frames of their mean (DATAMEAN), darks minus the bias of the same night, so they are estimates of L1LEVEL.

The archive is configured in a YAML file, e.g.::

    class: pyobs.robotic.utils.archive.PyobsArchive
    url: https://archive.example.org/
    token: ...
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
from collections import defaultdict
from typing import Any

import yaml

from pyobs.object import get_object
from pyobs.robotic.utils.archive import Archive
from pyobs.utils.enums import ImageType
from pyobs.utils.pipeline.frame_checks import HistoryReference, compare_with_history
from pyobs.utils.time import Time

Key = tuple[str, int, float, str]
"""Night, binning, exposure time (darks only, else 0) and filter (flats only, else empty)."""


async def headers_by_night(
    archive: Archive, args: argparse.Namespace, image_type: ImageType
) -> dict[Key, list[dict[str, Any]]]:
    infos = await archive.list_frames(
        start=Time(args.start),
        end=Time(args.end),
        site=args.site,
        instrument=args.instrument,
        image_type=image_type,
        rlevel=0,
    )
    groups: dict[Key, list[dict[str, Any]]] = defaultdict(list)
    for header in await archive.download_headers(infos):
        exptime = round(float(header["EXPTIME"]), 1) if image_type == ImageType.DARK else 0.0
        filter_name = str(header.get("FILTER", "")) if image_type == ImageType.SKYFLAT else ""
        groups[str(header["DAY-OBS"])[:10], int(header["XBINNING"]), exptime, filter_name].append(header)
    return groups


def level(headers: list[dict[str, Any]]) -> float:
    return statistics.median(float(h["DATAMEAN"]) for h in headers)


async def replay(archive: Archive, args: argparse.Namespace) -> None:
    biases: dict[tuple[str, int], float] = {}
    masters: dict[tuple[str, int], list[HistoryReference]] = defaultdict(list)
    for (night, binning, _, _), headers in (await headers_by_night(archive, args, ImageType.BIAS)).items():
        biases[night, binning] = level(headers)
        masters["bias", binning].append(HistoryReference(night, biases[night, binning]))
    for (night, binning, exptime, _), headers in (await headers_by_night(archive, args, ImageType.DARK)).items():
        if (night, binning) in biases:
            value = level(headers) - biases[night, binning]
            masters["dark", binning].append(HistoryReference(night, value, exptime))

    for (kind, binning), references in sorted(masters.items()):
        for r in sorted(references, key=lambda r: (r.exptime or 0.0, r.night)):
            result = compare_with_history(
                r.level, r.night, references, args.limit, exptime=r.exptime, min_nights=args.min_nights
            )
            exptime_text = "" if r.exptime is None else f" {r.exptime:g}s"
            print(f"{r.night} {kind} {binning}x{binning}{exptime_text}: {result}")

    print("\nflats: night, binning, filter, counts per second, sun altitude")
    flats = await headers_by_night(archive, args, ImageType.SKYFLAT)
    for (night, binning, _, filter_name), headers in sorted(flats.items()):
        rate = statistics.median(float(h["DATAMEAN"]) / float(h["EXPTIME"]) for h in headers)
        altitudes = [float(h["SUNALT"]) for h in headers if "SUNALT" in h]
        altitude = f"{statistics.median(altitudes):.1f}" if altitudes else "?"
        print(f"{night} {binning}x{binning} {filter_name}: {rate:.0f} {altitude}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("config", help="YAML file with the archive configuration")
    parser.add_argument("site")
    parser.add_argument("instrument")
    parser.add_argument("start", help="YYYY-MM-DD")
    parser.add_argument("end", help="YYYY-MM-DD")
    parser.add_argument("--limit", type=float, default=10.0, help="allowed difference in ADU")
    parser.add_argument("--min-nights", type=int, default=3)
    args = parser.parse_args()

    with open(args.config) as f:
        archive = get_object(yaml.safe_load(f), Archive)
    asyncio.run(replay(archive, args))


if __name__ == "__main__":
    main()
