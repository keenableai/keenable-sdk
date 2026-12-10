package keenable

import (
	"regexp"
	"runtime"
	"strings"
)

// userAgent is the User-Agent the client sends:
// "keenable-go/<Version> go/<Go release> <GOOS>/<GOARCH>", for example
// "keenable-go/0.4.0 go/1.23.4 linux/amd64". Only the Go release number is
// sent, not a toolchain's build suffix. Nothing else is sent: no host name,
// user, path, key or locale. A caller's User-Agent in Options.Headers or
// RequestOptions.Headers replaces it. The formatting rule is shared with the
// other SDKs (scripts/conformance/README.md).
var userAgent = formatUserAgent([][2]string{
	{"keenable-go", Version},
	{"go", releaseVersion(strings.TrimPrefix(runtime.Version(), "go"))},
	platformPart(runtime.GOOS, runtime.GOARCH),
})

var releasePattern = regexp.MustCompile(`^\d+\.\d+(?:\.\d+)?(?:(?:beta|rc)\d+)?`)

// releaseVersion is the leading release number of a reported runtime
// version, or "" when it does not start with one.
func releaseVersion(reported string) string {
	return releasePattern.FindString(reported)
}

func nameSet(names string) map[string]bool {
	m := map[string]bool{}
	for _, n := range strings.Fields(names) {
		m[n] = true
	}
	return m
}

// knownOS and knownArch are the only names sent, matching known_os and
// known_arch in scripts/conformance/cases/user-agent.json.
var (
	knownOS = nameSet(`linux darwin macos windows win32 cygwin aix freebsd openbsd
		netbsd dragonfly solaris illumos sunos android ios js wasi wasip1 emscripten
		haiku fuchsia redox hurd plan9 zos`)
	knownArch = nameSet(`x86_64 amd64 x64 x86 i386 i486 i586 i686 386 ia32
		aarch64 arm64 arm64be aarch64_be arm armv6l armv7l armv8l ppc ppc64 ppc64le
		powerpc powerpc64 s390 s390x riscv32 riscv64 mips mipsel mipsle mips64
		mips64el mips64le mips32r6 mips64r6 loong64 loongarch64 sparc sparc64 wasm
		wasm32 wasm64 m68k csky hexagon xtensa avr bpf msp430 nvptx64 amdgpu`)
)

// platformPart lowercases both halves. An unknown OS drops the part; an
// unknown architecture is dropped.
func platformPart(os, arch string) [2]string {
	os, arch = strings.ToLower(os), strings.ToLower(arch)
	if !knownOS[os] {
		return [2]string{}
	}
	if !knownArch[arch] {
		arch = ""
	}
	return [2]string{os, arch}
}

const maxUserAgentPart = 64

func isUserAgentByte(c byte) bool {
	switch {
	case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9':
		return true
	}
	return c == '.' || c == '_' || c == '+' || c == '-'
}

// cleanUserAgentPart turns every run of characters other than ASCII letters,
// digits, ".", "_", "+" and "-" into one "-", cuts the result to 64
// characters, then drops leading and trailing "-".
func cleanUserAgentPart(s string) string {
	var b strings.Builder
	dash := false
	for _, r := range s {
		if r < 0x80 && isUserAgentByte(byte(r)) {
			b.WriteRune(r)
			dash = false
		} else if !dash {
			b.WriteByte('-')
			dash = true
		}
	}
	out := b.String()
	if len(out) > maxUserAgentPart {
		out = out[:maxUserAgentPart]
	}
	return strings.Trim(out, "-")
}

// formatUserAgent writes "name/version" per part, space-separated, each half
// cleaned. A part whose name cleans to nothing is left out; one whose version
// cleans to nothing is its name alone.
func formatUserAgent(parts [][2]string) string {
	out := make([]string, 0, len(parts))
	for _, p := range parts {
		name, version := cleanUserAgentPart(p[0]), cleanUserAgentPart(p[1])
		switch {
		case name == "":
		case version == "":
			out = append(out, name)
		default:
			out = append(out, name+"/"+version)
		}
	}
	return strings.Join(out, " ")
}
