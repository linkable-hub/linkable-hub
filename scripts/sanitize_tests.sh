#!/bin/bash
# The host tests again, built with AddressSanitizer and UndefinedBehaviorSanitizer: finds reads and writes outside
# buffers, use after free or return, and undefined arithmetic that the normal run doesn't notice.
#   scripts/sanitize_tests.sh               all suites with C++ code, then the names of those that failed
#   scripts/sanitize_tests.sh elk_bledom    only these
# The suites' own run.sh files are used unchanged. Two things differ: g++ gets the sanitizer flags, and `ulimit -v` does
# nothing, because AddressSanitizer reserves far more address space than it uses. hard_rss_limit_mb caps the memory.
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "${HOME}/.cache"
tmp=$(mktemp -d "${HOME}/.cache/ble-bridge-asan.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
real=$(command -v g++) || { echo "g++ is missing" >&2; exit 1; }
cat > "$tmp/g++" <<E2
#!/bin/bash
exec "$real" "\$@" -g -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
E2
chmod +x "$tmp/g++"
ulimit() { :; }
export -f ulimit
export PATH="$tmp:$PATH"
# No leak check: components are created once and live until the board restarts, so the tests never free them.
export ASAN_OPTIONS=detect_leaks=0:hard_rss_limit_mb=4000:detect_stack_use_after_return=1:strict_string_checks=1
export UBSAN_OPTIONS=print_stacktrace=1
[ $# -gt 0 ] || set -- elk_bledom fastcon bridge_link self_test light_shows
failed=()
for suite in "$@"; do
  echo "== $suite (sanitizers)"
  bash "$here/tests/$suite/run.sh" || failed+=("$suite")
done
if [ ${#failed[@]} -gt 0 ]; then echo "failed with sanitizers: ${failed[*]}" >&2; exit 1; fi
echo "all sanitizer runs passed"
