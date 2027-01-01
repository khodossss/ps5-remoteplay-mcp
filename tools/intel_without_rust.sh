#!/bin/bash
# Installs the published version on a throwaway Intel Mac of GitHub as a user without Rust gets it.
# It renames Rust and Homebrew on the whole machine, so it refuses to run anywhere else.
#
# `cryptography` has no ready build for Intel Macs since version 49, so it is compiled. Its build tool,
# maturin, downloads Rust by itself when it finds none: "no Rust on this Mac" and "no Rust at all" differ.
set -u
[ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] && [ "$(uname -sm)" = "Darwin x86_64" ] || { echo "only for CI"; exit 2; }
WORK=$(mktemp -d)
WORK=$(cd "$WORK" && pwd -P)
bad=0
verdict() { if [ "$2" = "$3" ]; then echo "PASS $1: $2"; else echo "FAIL $1: $2, expected $3"; bad=1; fi; }

mkdir "$WORK/uv" && cp "$(command -v uv)" "$(command -v uvx)" "$WORK/uv/"
CLEAN=/usr/bin:/bin:/usr/sbin:/sbin:$WORK/uv

rust_files() {
  sudo find /Users /usr /opt /Library /private/var /private/etc "$WORK" -xdev \( -type f -o -type l \) \
    \( -name cargo -o -name rustc -o -name rustup \) 2>/dev/null | sort -u
}
echo "== Rust on this machine"
which -a cargo rustc rustup
found=$(rust_files)
echo "$found"
[ -n "$found" ] && verdict "there was a Rust to hide" yes yes || verdict "there was a Rust to hide" no yes
while read -r f; do sudo mv "$f" "$f.hidden"; done <<<"$found"
verdict "Rust files left" "$(rust_files | grep -c .)" 0
verdict "cargo runs" "$(cargo --version >/dev/null 2>&1 && echo yes || echo no)" no

brew_away() { for d in Cellar opt; do sudo mv "/usr/local/$d" "/usr/local/$d.hidden"; done; }
brew_back() { for d in Cellar opt; do sudo mv "/usr/local/$d.hidden" "/usr/local/$d"; done; }

# try NAME [VAR=VALUE...]: a new user with an empty cache and nothing from the environment of this machine
try() {
  local name=$1; shift
  local home=$WORK/$name
  mkdir "$home"
  echo "== $name"
  local t=$SECONDS
  env -i HOME="$home" PATH="$CLEAN" TMPDIR="$home" LANG=en_US.UTF-8 NO_COLOR=1 PS5_BACKEND=fake UV_PYTHON=3.14 \
    UV_CACHE_DIR="$home/uv-cache" "$@" \
    uvx -v --from "ps5-remoteplay-mcp==$CHECK_VERSION" ps5-remoteplay-mcp check >"$home.out" 2>"$home.err"
  local code=$?
  echo "exit $code after $((SECONDS - t)) s"
  cat "$home.out"
  grep -iE "rust not found|rustup|downloading.*(rust|cargo)|^ *Built |openssl|xcrun|xcode|error:" "$home.err" |
    grep -vE "TRACE|DEBUG (Looking|Skipping)|cargo:" | cut -c1-220 | awk '!seen[$0]++' | tail -40
  echo "Rust that the installation brought: $(find "$home" \( -type f -o -type l \) -name cargo | head -3 | tr '\n' ' ')"
  [ $code = 0 ] && grep -q "components: ok" "$home.out" && result=installs || result=fails
}

brew_away
try no-rust-at-all MATURIN_NO_INSTALL_RUST=1
verdict "no Rust, and none may be downloaded" "$result" fails   # if it installs, Rust was not hidden
verdict "the reason is the missing Rust" "$(grep -qi "cargo in your PATH" "$WORK/no-rust-at-all.err" && echo yes || echo no)" yes
try clean-mac
echo "RESULT a Mac with Apple's command line tools, without Rust and Homebrew: $result"
echo "cryptography<49" >"$WORK/limit.txt"
try limited-and-no-compiler MATURIN_NO_INSTALL_RUST=1 DEVELOPER_DIR=/nowhere UV_CONSTRAINT="$WORK/limit.txt"
verdict "cryptography<49, without Rust, OpenSSL and a compiler" "$result" installs
brew_back
ls -d /usr/local/opt/openssl* 2>/dev/null
try homebrew-openssl
echo "RESULT the same Mac with OpenSSL from Homebrew: $result"
exit $bad
