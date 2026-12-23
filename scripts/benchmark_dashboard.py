"""Measure all 10 dashboard pages on a selected prepared dataset in one process."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def peak_mib():
    if os.name != "nt":
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (field, ctypes.c_size_t) for field in ("peak_working_set", "working_set",
                "peak_paged_pool", "paged_pool", "peak_nonpaged_pool", "nonpaged_pool",
                "pagefile", "peak_pagefile")
        ]

    counters = Memory()
    counters.size = ctypes.sizeof(counters)
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    proc = ctypes.windll.kernel32.GetCurrentProcess()
    info = ctypes.windll.psapi.GetProcessMemoryInfo
    info.argtypes = [wintypes.HANDLE, ctypes.POINTER(Memory), wintypes.DWORD]
    if not info(proc, ctypes.byref(counters), counters.size):
        raise OSError("Could not read peak working set")
    return counters.peak_working_set / 1024**2


def run_page(app):
    start = perf_counter()
    app.run()
    duration = perf_counter() - start
    if app.error or app.exception:
        raise RuntimeError([element.value for element in (*app.error, *app.exception)])
    return duration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("demo", "fixture", "full"))
    args = parser.parse_args()
    title = {"demo": "Synthetic demo (100)", "fixture": "Benchmark fixture (100)",
             "full": "Full benchmark (20,000)"}[args.dataset]
    # Import only catalog metadata before the timed first run. The monotonic timing
    # measures application execution and serialization without browser rendering.
    from customer_segmentation.dashboard.app import catalog

    with TemporaryDirectory() as directory:
        path = Path(directory) / "catalog.json"
        path.write_text(json.dumps({title: {kind: str(path) for kind, path in
                                           catalog()[title].items()}}), encoding="utf-8")
        os.environ["CSI_DASHBOARD_CONFIG"] = str(path)
        app = AppTest.from_file(ROOT / "app/streamlit_app.py", default_timeout=180)
        cold = run_page(app)
        if not app.metric:
            raise RuntimeError("The selected benchmark has no dashboard data")
        results = {}
        for index, name in enumerate(app.radio(key="dashboard-page").options):
            app.radio(key="dashboard-page").set_value(name)
            first = run_page(app) if index else cold
            results[name] = {"first_seconds": round(first, 3),
                             "cached_seconds": round(median(run_page(app) for _ in range(3)), 3)}
        print(json.dumps(dict(dataset=title, peak_working_set_mib=round(peak_mib(), 2),
                              pages=results), indent=2))


if __name__ == "__main__":
    main()
