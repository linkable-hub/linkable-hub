import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import registry_table as rt  # noqa: E402


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.models = rt.load()

    def names(self, text):
        return [m["model"] for m, _ in rt.lookup(self.models, text)]

    def test_lookup_advertised_name(self):
        self.assertEqual(self.names("MELK-OA21   2A"), ["MELK-OA21"])
        self.assertEqual(self.names("melk-oa21"), ["MELK-OA21"])

    def test_lookup_mac_prefix(self):
        self.assertEqual(self.names("BE:28:4A:00:00:00"), ["MELK-OA21"])
        self.assertEqual(self.names("be-28-4a"), ["MELK-OA21"])
        self.assertEqual(self.names("BE284A"), ["MELK-OA21"])
        self.assertEqual(self.names("11:22:33:44:55:66"), [])

    def test_lookup_app_brand_listing(self):
        self.assertIn("MELK-OA21", self.names("Magic Lantern"))
        self.assertEqual(self.names("duoco stripx"), ["MELK-OA21"])
        self.assertIn("MELK-OA21", self.names("lotuslamp"))
        self.assertEqual(self.names("Torchlet"), ["MELK-OA21"])
        self.assertEqual(self.names("melpo"), ["BRMesh / FastCon (generic)"])
        self.assertEqual(self.names("BRMesh"), ["BRMesh / FastCon (generic)", "FastCon RGBCW light",
                                                "FastCon RGBW light", "FastCon RGB light",
                                                "FastCon W light", "FastCon CW light"])

    def test_lookup_fastcon_type_id(self):
        self.assertEqual(self.names("43050"), ["FastCon RGBCW light"])
        self.assertEqual(self.names("45545"), ["FastCon W light"])
        self.assertEqual(self.names("45852"), ["FastCon CW light"])
        self.assertEqual(self.names("43169"), ["FastCon RGBW light"])
        self.assertEqual(self.names("43168"), ["FastCon RGB light"])
        self.assertEqual(self.names("43052"), [])

    def test_type_ids_match_firmware_table(self):
        """The registry's type classes and components/fastcon/fastcon_types.h must list the same IDs."""
        import re
        src = (Path(__file__).resolve().parents[2] / "components/fastcon/fastcon_types.h").read_text()
        fw = {k: sorted(int(x) for x in re.search(r"\b" + k + r"_IDS\[\] = \{([^}]*)\}", src).group(1).split(","))
              for k in ("RGBCW", "RGBW", "RGB", "W", "CW")}
        reg = {m["model"]: sorted(m["identify"].get("type_ids", [])) for m in self.models}
        self.assertEqual(fw["RGBCW"], reg["FastCon RGBCW light"])
        self.assertEqual(fw["W"], reg["FastCon W light"])
        self.assertEqual(fw["CW"], reg["FastCon CW light"])
        self.assertEqual(fw["RGBW"], reg["FastCon RGBW light"])
        self.assertEqual(fw["RGB"], reg["FastCon RGB light"])
        all_ids = [i for ids in fw.values() for i in ids]
        self.assertEqual(len(all_ids), len(set(all_ids)), "a type ID is in two firmware class tables")

    def test_type_ids_validation(self):
        idx = [m["model"] for m in self.models].index("FastCon RGBCW light")
        for badval in ([], [70000], ["43050"], [43050, 43050], [True]):
            bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
            bad["models"][idx]["identify"]["type_ids"] = badval
            with self.assertRaises(ValueError, msg=repr(badval)):
                rt.validate(bad)
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        bad["models"][0]["identify"]["type_ids"] = [43050]   # MELK board
        with self.assertRaises(ValueError):
            rt.validate(bad)
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        bad["models"][idx]["identify"]["extra"] = 1
        with self.assertRaises(ValueError):
            rt.validate(bad)

    def test_lookup_model_number(self):
        data = copy.deepcopy(self.models)
        data[0]["sold_as"][0]["model_number"] = "XJ-123"
        self.assertEqual([m["model"] for m, _ in rt.lookup(data, "xj-123")], ["MELK-OA21"])

    def test_short_substrings_do_not_match(self):
        self.assertEqual(self.names("tor"), [])
        self.assertEqual(self.names("MEL"), [])

    def test_untested_melk_name_has_no_match(self):
        self.assertEqual(self.names("MELK-XY99"), [])

    def test_missing_sold_as_fields_fail(self):
        for k in ("brand", "product", "source"):
            bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
            bad["models"][0]["sold_as"][0][k] = ""
            with self.assertRaises(ValueError, msg=k):
                rt.validate(bad)

    def test_lookup_no_match(self):
        self.assertEqual(self.names("zzzz"), [])
        self.assertEqual(self.names("unknown"), [])

    def test_validation_rejects_bad_entries(self):
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        bad["models"][0]["identify"]["mac_prefixes"] = ["BE:28"]
        with self.assertRaises(ValueError):
            rt.validate(bad)
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        bad["models"][0]["sold_as"][0]["status"] = "great"
        with self.assertRaises(ValueError):
            rt.validate(bad)
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        del bad["models"][1]["sold_as"]
        with self.assertRaises(ValueError):
            rt.validate(bad)
        bad = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(self.models)}
        bad["models"][0]["status"] = "great"
        with self.assertRaises(ValueError):
            rt.validate(bad)


M = {"tofuweasel"}


def sold(*reports, status="candidate"):
    return {"status": status, "reports": list(reports)}


def rep(result="works", by="a", **kw):
    n = kw.pop("n", by)
    return {"result": result, "by": by, "date": "2026-12-20", "ref": f"https://x/{n}", "firmware": "v", "notes": "", **kw}


def bench(by="tofuweasel", **kw):
    return rep(**{"by": by, "bench": True, "ref": None, **kw})


def cs(*reports, **kw):
    return rt.compute_status(sold(*reports, **kw), M)


class LadderTests(unittest.TestCase):
    def test_threshold_is_three(self):
        self.assertEqual(rt.VERIFY_THRESHOLD, 3)

    def test_promotion(self):
        self.assertEqual(cs(), "candidate")
        self.assertEqual(cs(rep(by="a")), "reported")
        self.assertEqual(cs(rep(by="a"), rep(by="b")), "reported")
        self.assertEqual(cs(rep(by="a"), rep(by="b"), rep(by="c")), "verified")
        self.assertEqual(cs(rep("partial", "a")), "reported")

    def test_distinct_people_and_normalization(self):
        self.assertEqual(cs(rep(by="a"), rep(by="A"), rep(by="a")), "reported")
        self.assertEqual(cs(rep(by="a"), rep(by="A"), rep(by="b")), "reported")   # lowercase matters
        self.assertEqual(cs(rep(by="a"), rep(by=" a "), rep(by="@a")), "reported")   # strip and @ matter
        self.assertEqual(cs(rep(by="a"), rep(by="@B"), rep(by=" c")), "verified")

    def test_username_validation(self):
        for good in ("a", "a-b", "A1", "x" * 39):
            self.assertEqual(rt.norm_user(good), good.lower())
        for bad in ("", "-a", "a-", "a--b", "a b", "x" * 40, "a_b", 123, None, "@"):
            self.assertIsNone(rt.norm_user(bad), bad)

    def test_partial_does_not_count_toward_verified(self):
        self.assertEqual(cs(rep(by="a"), rep(by="b"), rep("partial", "c")), "reported")

    def test_does_not_work_blocks_verified(self):
        three = [rep(by="a"), rep(by="b"), rep(by="c")]
        self.assertEqual(cs(*three, rep("does_not_work", "d")), "reported")
        self.assertEqual(cs(*three, rep("does_not_work", "d", resolved=True)), "verified")

    def test_bench(self):
        self.assertEqual(cs(bench()), "verified")
        self.assertEqual(cs(bench(by="@Tofuweasel")), "verified")
        self.assertEqual(cs(bench(result="partial")), "reported")
        self.assertEqual(cs(bench(by="stranger")), "reported")    # not a maintainer: no bypass
        self.assertEqual(cs(bench(bench="yes")), "reported")      # only literally true counts
        self.assertEqual(cs(bench(), rep("does_not_work", "d")), "reported")   # open failure blocks bench
        self.assertEqual(cs(bench(), rep("does_not_work", "d", resolved=True)), "verified")

    def test_not_working_is_kept(self):
        self.assertEqual(cs(rep(by="a"), status="not_working"), "not_working")

    def _bad(self, mutate):
        data = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(rt.load())}
        mutate(data["models"][0]["sold_as"][0])
        with self.assertRaises(ValueError) as cm:
            rt.validate(data)
        return str(cm.exception)

    def test_status_mismatch_fails_validation(self):
        self.assertIn("computed", self._bad(lambda s: s.update(reports=[])))

    def test_validation_rules(self):
        base = lambda **kw: rep(**{"by": "x", **kw})
        self.assertIn("not a maintainer", self._bad(lambda s: s.update(status="reported", reports=[bench(by="stranger")])))
        self.assertIn("valid GitHub username", self._bad(lambda s: s.update(status="reported", reports=[base(by=123)])))
        self.assertIn("valid GitHub username", self._bad(lambda s: s.update(status="reported", reports=[base(by="a b")])))
        self.assertIn("needs a ref", self._bad(lambda s: s.update(status="reported", reports=[base(ref=None)])))
        self.assertIn("http(s) URL", self._bad(lambda s: s.update(status="reported", reports=[base(ref="not a url")])))
        self.assertIn("more than one person", self._bad(lambda s: s.update(
            status="verified", reports=[rep(by="a", n=1), rep(by="b", n=1), rep(by="c", n=1)])))
        self.assertIn("true or false", self._bad(lambda s: s.update(status="reported", reports=[base(bench="no")])))
        self.assertIn("self_test", self._bad(lambda s: s.update(status="reported", reports=[base(self_test="XYZ")])))
        self.assertIn("self_test", self._bad(lambda s: s.update(status="reported", reports=[base(self_test="0239885E")])))
        self.assertIn("self_test", self._bad(lambda s: s.update(status="reported", reports=[base(self_test=239885)])))
        # "$" also matches before a final newline; the value must be exactly eight hex digits.
        self.assertIn("self_test", self._bad(lambda s: s.update(status="reported", reports=[base(self_test="0239885e\n")])))
        self.assertIn("optional", self._bad(lambda s: s.update(status="reported", reports=[base(selftest="0239885e")])))

    def test_self_test_field_accepted_and_not_counted(self):
        data = {"maintainers": ["tofuweasel"], "models": copy.deepcopy(rt.load())}
        s = data["models"][0]["sold_as"][0]
        s.update(status="reported", reports=[rep(by="a", self_test="0239885e")])
        rt.validate(data)  # accepted
        # A self-test report is one person's report like any other: still three different people for verified.
        self.assertEqual(cs(rep(by="a", self_test="0239885e"), rep(by="a", n=2, self_test="11111111")), "reported")
        self.assertEqual(cs(rep(by="a", self_test="0239885e"), rep(by="b"), rep(by="c")), "verified")
    def test_missing_maintainers_fails(self):
        with self.assertRaises(ValueError):
            rt.validate({"models": rt.load()})

    def test_check_fails_on_mismatch(self):
        import subprocess, tempfile, shutil
        tmp = tempfile.mkdtemp()
        try:
            root = Path(tmp)
            shutil.copytree(rt.ROOT / "scripts", root / "scripts")
            (root / "devices").mkdir(); (root / "docs").mkdir()
            shutil.copy(rt.DOC, root / "docs" / "SUPPORTED_DEVICES.md")
            text = (rt.ROOT / "devices" / "registry.yaml").read_text().replace("status: verified", "status: reported", 1)
            (root / "devices" / "registry.yaml").write_text(text)
            r = subprocess.run([sys.executable, "-B", str(root / "scripts" / "registry_table.py"), "--check"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("computed", r.stderr)
        finally:
            shutil.rmtree(tmp)

    def test_render_lists_candidates_with_call_to_action(self):
        out = rt.render(rt.load())
        self.assertIn("compatibility report", out)
        self.assertIn("MELPO", out.split("Possibly compatible")[1])


if __name__ == "__main__":
    unittest.main()
