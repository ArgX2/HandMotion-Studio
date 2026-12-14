"""Run the offline T11 check in a disposable Windows AppContainer, without capabilities."""

import ctypes as c
import shutil
import subprocess
import sys
import tempfile
import uuid
from ctypes import wintypes as w
from pathlib import Path

RUNTIME = [
    "server.py",
    "armrig.py",
    "composition.py",
    "errors.py",
    "fbxio.py",
    "follow.py",
    "motion.py",
    "outputs.py",
    "rig.py",
    "tracking.py",
    "validate.py",
]


class Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", w.LPWSTR),
        ("desktop", w.LPWSTR),
        ("title", w.LPWSTR),
        ("dimensions", w.DWORD * 8),
        ("show", w.WORD),
        ("reserved2", w.WORD),
        ("data", c.c_void_p),
        ("handles", w.HANDLE * 3),
        ("attributes", c.c_void_p),
    ]


class SecurityCapabilities(c.Structure):
    _fields_ = [
        ("sid", c.c_void_p),
        ("capabilities", c.c_void_p),
        ("count", w.DWORD),
        ("reserved", w.DWORD),
    ]


class Process(c.Structure):
    _fields_ = [
        ("process", w.HANDLE),
        ("thread", w.HANDLE),
        ("pid", w.DWORD),
        ("tid", w.DWORD),
    ]


def check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def launch(root, sid, stage):
    import _winapi

    kernel = c.WinDLL("kernel32", use_last_error=True)
    size = c.c_size_t()
    kernel.InitializeProcThreadAttributeList(None, 1, 0, c.byref(size))
    attrs = c.create_string_buffer(size.value)
    check(kernel.InitializeProcThreadAttributeList(attrs, 1, 0, c.byref(size)))
    try:
        caps = SecurityCapabilities(sid, None, 0, 0)
        # PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, with no network grants.
        check(
            kernel.UpdateProcThreadAttribute(
                attrs, 0, 0x20009, c.byref(caps), c.sizeof(caps), None, None
            )
        )
        info = Startup(cb=c.sizeof(Startup), attributes=c.addressof(attrs))
        proc = Process()
        cmd = c.create_unicode_buffer(
            subprocess.list2cmdline(
                [str(root / "python.exe"), "-E", "-s", "-B", "offline_case.py", stage]
            )
        )
        check(
            kernel.CreateProcessW(
                str(root / "python.exe"),
                cmd,
                None,
                None,
                False,
                0x08080000,
                None,
                str(root),
                c.byref(info),
                c.byref(proc),
            )
        )
    finally:
        kernel.DeleteProcThreadAttributeList(attrs)
    try:
        if _winapi.WaitForSingleObject(proc.process, 120000) != 0:
            _winapi.TerminateProcess(proc.process, 1)
            _winapi.WaitForSingleObject(proc.process, 5000)
            raise TimeoutError(stage)
        status = _winapi.GetExitCodeProcess(proc.process)
        log = root / "result.log"
        if log.exists():
            print(log.read_text(encoding="utf-8"))
        if (
            status != 0
            or not log.exists()
            or not log.read_text(encoding="utf-8").endswith(stage + " OK\n")
        ):
            raise RuntimeError(f"{stage} failed, exit {status:#x}")
    finally:
        _winapi.CloseHandle(proc.thread)
        _winapi.CloseHandle(proc.process)


def run():
    src = Path(__file__).resolve().parent
    if not (src / ".data/T11-hand.jpg").is_file():
        raise FileNotFoundError("Prepare .data/T11-hand.jpg as described in README.md")
    base = Path(sys.base_prefix)
    with tempfile.TemporaryDirectory(
        prefix="handmotion-t11-", dir=src / ".data"
    ) as folder:
        root = Path(folder)
        sid = c.c_void_p()
        name = "HandMotion.T11." + uuid.uuid4().hex
        check(
            c.windll.userenv.CreateAppContainerProfile(
                name, name, name, None, 0, c.byref(sid)
            )
            == 0
        )
        try:
            label = w.LPWSTR()
            check(c.windll.advapi32.ConvertSidToStringSidW(sid, c.byref(label)))
            try:
                subprocess.run(
                    [
                        "icacls",
                        folder,
                        "/grant",
                        "*" + label.value + ":(OI)(CI)M",
                        "/q",
                    ],
                    check=True,
                )
                subprocess.run(
                    ["icacls", folder, "/setintegritylevel", "(OI)(CI)L", "/q"],
                    check=True,
                )
            finally:
                c.windll.kernel32.LocalFree(label)
            for file in [base / "python.exe", *base.glob("*.dll")]:
                shutil.copyfile(file, root / file.name)
            ignore = shutil.ignore_patterns(
                "__pycache__", "site-packages", "test", "tests"
            )
            shutil.copytree(base / "Lib", root / "Lib", ignore=ignore)
            shutil.copytree(base / "DLLs", root / "DLLs")
            shutil.copytree(
                src / ".venv/Lib/site-packages",
                root / "Lib/site-packages",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            # Every runtime module the server imports, plus the optional detector model.
            for file in [
                "offline_case.py",
                "hand.task",
                *RUNTIME,
                *(["rtmdet_hand.onnx"] if (src / "rtmdet_hand.onnx").is_file() else []),
            ]:
                shutil.copyfile(src / file, root / file)
            shutil.copyfile(src / ".data/T11-hand.jpg", root / "fixture.jpg")
            for stage in ["interrupt", "resume"]:
                launch(root, sid, stage)
        finally:
            c.windll.advapi32.FreeSid(sid)
            check(c.windll.userenv.DeleteAppContainerProfile(name) == 0)


if __name__ == "__main__":
    run()
