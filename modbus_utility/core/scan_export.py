"""Export scan results to CSV."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .device_scanner import ScanResult, ScanSummary

COLUMNS = ["target", "unit_id", "status", "confirmed", "response_ms", "function", "baud_rate", "attempts",
           "device_info", "details", "error", "request_hex", "response_hex"]


def export_csv(results: list[ScanResult], summary: ScanSummary, directory: Path,
               label: str = "", now: datetime | None = None) -> Path:
    now = now or datetime.now()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"scan-{now:%Y%m%d-%H%M%S}.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([f"# Modbus Utility scan {now:%Y-%m-%d %H:%M:%S}", label])
        w.writerow([f"# confirmed={summary.confirmed} unverified={summary.unverified} "
                    f"no_response={summary.no_response} errors={summary.errors} "
                    f"stopped={summary.stopped} duration_s={summary.duration_s:.1f}"])
        if summary.tried:
            w.writerow([f"# combinations tried: {'; '.join(summary.tried)}"
                        + (f" - devices found with {'; '.join(summary.found_steps)}" if summary.found_steps else "")])
        for note in summary.notes:
            w.writerow([f"# note: {note}"])
        w.writerow(COLUMNS)
        for r in results:
            w.writerow([r.host, "" if r.unit < 0 else r.unit, r.status, "yes" if r.confirmed else "no",
                        "" if r.elapsed_ms is None else f"{r.elapsed_ms:.1f}", r.function, r.baudrate or "", r.attempts,
                        r.device_info, r.details, r.error, r.request.hex(" ").upper(), r.response.hex(" ").upper()])
    return path
