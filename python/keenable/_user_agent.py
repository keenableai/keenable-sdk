"""The User-Agent the SDK sends.

``keenable-python/<sdk version> python/<python version> <os>/<arch>``, for
example ``keenable-python/0.4.0 python/3.12.4 linux/x86_64``. Only known OS
and architecture names are sent. Nothing else is sent: no host name, user,
path, key or locale. A caller's ``User-Agent`` in ``default_headers`` or
``extra_headers`` replaces it. The formatting rule is shared with the other
SDKs (scripts/conformance/README.md, "User-Agent").
"""

from __future__ import annotations

import functools
import os
import re
import sys
from collections.abc import Iterable

from ._version import __version__

_UNSAFE = re.compile(r"[^A-Za-z0-9._+-]+")
_MAX_LEN = 64

KNOWN_OS = frozenset(
    {
        "linux", "darwin", "macos", "windows", "win32", "cygwin", "aix",
        "freebsd", "openbsd", "netbsd", "dragonfly", "solaris", "illumos",
        "sunos", "android", "ios", "js", "wasi", "wasip1", "emscripten",
        "haiku", "fuchsia", "redox", "hurd", "plan9", "zos",
    }
)  # fmt: skip

KNOWN_ARCH = frozenset(
    {
        "x86_64", "amd64", "x64", "x86", "i386", "i486", "i586", "i686", "386",
        "ia32", "aarch64", "arm64", "arm64be", "aarch64_be", "arm", "armv6l",
        "armv7l", "armv8l", "ppc", "ppc64", "ppc64le", "powerpc", "powerpc64",
        "s390", "s390x", "riscv32", "riscv64", "mips", "mipsel", "mipsle",
        "mips64", "mips64el", "mips64le", "mips32r6", "mips64r6", "loong64",
        "loongarch64", "sparc", "sparc64", "wasm", "wasm32", "wasm64", "m68k",
        "csky", "hexagon", "xtensa", "avr", "bpf", "msp430", "nvptx64", "amdgpu",
    }
)  # fmt: skip


def _clean(text: str) -> str:
    return _UNSAFE.sub("-", text)[:_MAX_LEN].strip("-")


def format_user_agent(parts: Iterable[tuple[str, str]]) -> str:
    """``name/version`` per part, space-separated, each half cleaned.

    A part whose name cleans to nothing is left out; one whose version cleans
    to nothing is its name alone.
    """
    out = []
    for name, version in parts:
        name, version = _clean(name), _clean(version)
        if name:
            out.append(f"{name}/{version}" if version else name)
    return " ".join(out)


def platform_part(os_name: str, arch: str) -> tuple[str, str]:
    """Lowercased. An unknown OS drops the part; an unknown arch is dropped."""
    os_name, arch = os_name.lower(), arch.lower()
    if os_name not in KNOWN_OS:
        return "", ""
    return os_name, arch if arch in KNOWN_ARCH else ""


def _os_name() -> str:
    # sys.platform, not platform.system(): the latter can query WMI on Windows.
    name = re.sub(r"\d+$", "", sys.platform)
    return "windows" if name == "win" else name


def _arch() -> str:
    """The process's architecture: uname, or PROCESSOR_ARCHITECTURE on Windows."""
    try:
        if hasattr(os, "uname"):
            return os.uname().machine
        return os.environ.get("PROCESSOR_ARCHITECTURE", "")
    except Exception:  # pragma: no cover - uname does not fail in practice
        return ""


@functools.cache
def user_agent() -> str:
    """The default User-Agent, worked out on first use."""
    v = sys.version_info
    return format_user_agent(
        [
            ("keenable-python", __version__),
            ("python", f"{v.major}.{v.minor}.{v.micro}"),
            platform_part(_os_name(), _arch()),
        ]
    )
