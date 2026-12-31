#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Runs one share of the browser tests, so that several machines can do them side by side: browser_share.py 2/3 runs every third
test, starting with the second. The shares are cut from one list of all tests in test_browser*.py, so together they are complete."""
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent


def every_test(folder=HERE):
    def flat(suite):
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                yield from flat(test)
            else:
                yield test
    names = sorted(p.stem for p in folder.glob("test_browser*.py"))
    return [test for name in names for test in flat(unittest.defaultTestLoader.loadTestsFromName(name))]


def share(tests, number, of):
    if not 1 <= number <= of:
        raise SystemExit(f"there is no share {number} of {of}")
    return tests[number - 1::of]


def main():
    number, of = map(int, sys.argv[1].split("/"))
    tests = every_test()
    mine = share(tests, number, of)
    print(f"browser tests: share {number} of {of}, {len(mine)} of {len(tests)} tests", flush=True)
    if not mine:
        sys.exit("no tests found")
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(mine)).wasSuccessful())


if __name__ == "__main__":
    main()
