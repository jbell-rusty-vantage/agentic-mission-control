"""Apply an OS allocation ceiling to the current disposable compute child.

Linux caps the child's address space with ``setrlimit``; Windows puts the child in a job object
whose process-memory limit is the ceiling. Each half uses names that exist only on its own platform
(``resource`` on Linux; ``ctypes.WinDLL``, ``WinError`` and ``get_last_error`` on Windows), so
each opens with a ``sys.platform`` guard: at run time it refuses the wrong platform, and type
checkers run for the other platform (CI runs mypy on Linux) skip the rest of that half.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


def restrict_working_memory(allowance: int) -> None:
    """Allow the interpreter's startup footprint plus the item's finite working allowance."""
    if sys.platform.startswith("linux"):
        _restrict_linux(allowance)
    elif sys.platform == "win32":
        _restrict_windows(allowance)
    else:
        raise OSError("No compute memory limiter is installed on this platform")


def _restrict_linux(allowance: int) -> None:
    if not sys.platform.startswith("linux"):  # Linux only: `resource` limits exist only there.
        raise OSError("The address-space limiter runs only on Linux")
    import resource

    current = int(Path("/proc/self/statm").read_text().split()[0]) * os.sysconf("SC_PAGE_SIZE")
    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    cap = current + allowance
    if hard != resource.RLIM_INFINITY:
        cap = min(cap, hard)
    resource.setrlimit(resource.RLIMIT_AS, (cap, hard))


def _restrict_windows(allowance: int) -> None:
    if sys.platform != "win32":  # Windows only: the job-object calls below exist only there.
        raise OSError("The job-object limiter runs only on Windows")
    from ctypes import wintypes as w

    size = ctypes.c_size_t

    class Basic(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_int64),
            ("per_job_time", ctypes.c_int64),
            ("limits", w.DWORD),
            ("min_working", size),
            ("max_working", size),
            ("active_limit", w.DWORD),
            ("affinity", size),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", ctypes.c_uint64 * 6),
            ("process_memory", size),
            ("job_memory", size),
            ("peak_process_memory", size),
            ("peak_job_memory", size),
        ]

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", w.DWORD),
            ("faults", w.DWORD),
            ("working_peak", size),
            ("working", size),
            ("paged_peak", size),
            ("paged", size),
            ("nonpaged_peak", size),
            ("nonpaged", size),
            ("pagefile", size),
            ("pagefile_peak", size),
            ("private", size),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD]
    process = kernel.GetCurrentProcess()
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not kernel.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = Extended()
        limits.basic.limits = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        limits.process_memory = counters.private + allowance
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, process):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        # The kernel retains the job and its limit until its last associated process exits.
        kernel.CloseHandle(job)
