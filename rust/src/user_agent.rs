//! The User-Agent the client sends: `keenable-rust/<VERSION> <os>/<arch>`,
//! for example `keenable-rust/0.4.0 linux/x86_64`, from
//! `std::env::consts::{OS, ARCH}`. The compiler version is not sent: it is
//! not known without a build script. Nothing else is sent: no host name,
//! user, path, key or locale. A caller's `User-Agent` in `Options::headers`
//! or `RequestOptions::headers` replaces it. The formatting rule is shared
//! with the other SDKs (scripts/conformance/README.md).

use std::sync::LazyLock;

use crate::VERSION;

const MAX_PART: usize = 64;

/// The User-Agent for this build, worked out once.
pub(crate) static USER_AGENT: LazyLock<String> = LazyLock::new(|| {
    let (os, arch) = platform_part(std::env::consts::OS, std::env::consts::ARCH);
    format_user_agent(&[("keenable-rust", VERSION), (os.as_str(), arch.as_str())])
});

/// The only OS names sent; `known_os` in
/// scripts/conformance/cases/user-agent.json.
#[rustfmt::skip]
pub(crate) const KNOWN_OS: &[&str] = &[
    "linux", "darwin", "macos", "windows", "win32", "cygwin", "aix", "freebsd",
    "openbsd", "netbsd", "dragonfly", "solaris", "illumos", "sunos", "android",
    "ios", "js", "wasi", "wasip1", "emscripten", "haiku", "fuchsia", "redox",
    "hurd", "plan9", "zos",
];

/// The only architectures sent; `known_arch` in
/// scripts/conformance/cases/user-agent.json.
#[rustfmt::skip]
pub(crate) const KNOWN_ARCH: &[&str] = &[
    "x86_64", "amd64", "x64", "x86", "i386", "i486", "i586", "i686", "386",
    "ia32", "aarch64", "arm64", "arm64be", "aarch64_be", "arm", "armv6l",
    "armv7l", "armv8l", "ppc", "ppc64", "ppc64le", "powerpc", "powerpc64",
    "s390", "s390x", "riscv32", "riscv64", "mips", "mipsel", "mipsle", "mips64",
    "mips64el", "mips64le", "mips32r6", "mips64r6", "loong64", "loongarch64",
    "sparc", "sparc64", "wasm", "wasm32", "wasm64", "m68k", "csky", "hexagon",
    "xtensa", "avr", "bpf", "msp430", "nvptx64", "amdgpu",
];

/// Both halves lowercased. An OS not in `KNOWN_OS` drops the part; an
/// architecture not in `KNOWN_ARCH` is dropped.
pub(crate) fn platform_part(os: &str, arch: &str) -> (String, String) {
    let (os, arch) = (os.to_ascii_lowercase(), arch.to_ascii_lowercase());
    if !KNOWN_OS.contains(&os.as_str()) {
        return (String::new(), String::new());
    }
    if KNOWN_ARCH.contains(&arch.as_str()) {
        (os, arch)
    } else {
        (os, String::new())
    }
}

fn allowed(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '+' | '-')
}

/// Every run of characters other than ASCII letters, digits, `.`, `_`, `+`
/// and `-` becomes one `-`; the result is cut to 64 characters, then leading
/// and trailing `-` are dropped.
fn clean(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut dash = false;
    for c in text.chars() {
        if allowed(c) {
            out.push(c);
            dash = false;
        } else if !dash {
            out.push('-');
            dash = true;
        }
    }
    // Only ASCII is left, so a byte index is a character index.
    out.truncate(MAX_PART);
    out.trim_matches('-').to_string()
}

/// `name/version` per part, space-separated, each half cleaned. A part whose
/// name cleans to nothing is left out; one whose version cleans to nothing
/// is its name alone.
pub(crate) fn format_user_agent(parts: &[(&str, &str)]) -> String {
    parts
        .iter()
        .filter_map(|(name, version)| {
            let (name, version) = (clean(name), clean(version));
            match (name.is_empty(), version.is_empty()) {
                (true, _) => None,
                (false, true) => Some(name),
                (false, false) => Some(format!("{name}/{version}")),
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}
