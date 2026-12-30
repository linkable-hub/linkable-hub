#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Tests for scripts/git-hooks/pre-push: what may go to the public remote and to a marked private remote.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; root="$(cd "$here/../.." && pwd)"
base="${XDG_CACHE_HOME:-$HOME/.cache}/linkable-hub-tests/hooks-$$"
trap 'rm -rf "$base"' EXIT
mkdir -p "$base/github.com" "$base/private"
git init -q --bare "$base/public.git"; git init -q --bare "$base/private/repo.git"; git init -q --bare "$base/github.com/fake.git"
w="$base/work"; git init -q -b main "$w"; cd "$w"
git config user.name Test; git config user.email test@users.noreply.github.com
mkdir -p scripts; cp -r "$root/scripts/git-hooks" scripts/; cp "$root/scripts/check_secrets.py" scripts/
git config core.hooksPath scripts/git-hooks
git remote add origin "$base/public.git"; git remote add private "$base/private/repo.git"; git remote add ghpriv "$base/github.com/fake.git"
git config --add hooks.privateRemote private; git config --add hooks.privateRemote ghpriv; git config --add hooks.privateRemote renamed
git config --add hooks.privateUrlPrefix "$base/private/"; git config --add hooks.privateUrlPrefix "$base/github.com/"
git remote add renamed "$base/public.git"   # marked by name, but its URL isn't a private prefix
echo hello > a.txt; git add -A; git commit -qm init
fail=0
ok()  { if "$@" >/dev/null 2>&1; then echo "ok: $*"; else echo "FAIL (should pass): $*"; fail=1; fi; }
bad() { if "$@" >/dev/null 2>&1; then echo "FAIL (should be refused): $*"; fail=1; else echo "ok (refused): $*"; fi; }
ok  git push -q origin main
git checkout -qb feat/x; echo more >> a.txt; git commit -qam feat
bad git push -q origin feat/x                 # feature branch to the public remote
ok  git push -q private feat/x                # feature branch to the marked private remote
bad git push -q ghpriv feat/x                 # a github.com URL is never private, even if marked
bad git push -q "$base/private/repo.git" feat/x:feat/y   # by URL, not by a marked name
bad git push -q private :feat/x               # deletes are refused everywhere
bad git push -q renamed feat/x                # name marked private but URL not: not private
bad git push -q origin feat/x:main            # feature commits can't reach the public main
git tag v9.9 feat/x; git tag -a -m t v9.8 feat/x
bad git push -q origin v9.9                   # nor a release tag on a feature commit
bad git push -q origin v9.8                   # annotated, too
bad git push -q origin feat/x:refs/tags/vleak # nor a tag that isn't v<digit>*
git checkout -q main; git tag v1.0 main
ok  git push -q origin v1.0                   # a release tag on main is fine
git checkout -q feat/x
git remote add ghcase "$base/private/x.git"; git config remote.ghcase.pushurl "$base/GitHub.COM/x.git"
git config --add hooks.privateRemote ghcase; git config --add hooks.privateUrlPrefix "$base/GitHub.COM/"; mkdir -p "$base/GitHub.COM"; git init -q --bare "$base/GitHub.COM/x.git"
bad git push -q ghcase feat/x                 # GitHub in any case is never private
git checkout -qb feat/leak; printf 'wifi:\n  password: hunter22x\n' > s.yaml; git add s.yaml; git commit -qm leak
bad git push -q private feat/leak             # the secret check still runs on private pushes
[ "$fail" = 0 ] && echo "hook tests: all ok"
exit "$fail"
