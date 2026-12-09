import tempfile
import unittest
from pathlib import Path

import lists


class ListTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "packages.org"

    def parse(self, content):
        self.path.write_text(content, encoding="utf-8")
        return lists.parse_package_lists([str(self.path)])

    def test_mixed_lists(self):
        self.assertEqual(self.parse("emacs pac:emacs &pac:foo fp:org.videolan.VLC uv:My_Tool uv:my.tool"),
                         ({"pac": {"emacs"}, "fp": {"org.videolan.VLC"}, "uv": {"my-tool"}}, {"foo"}))

    def test_invalid_token(self):
        for token in ("xyz:a", "fp:", "uv:", "&", "&fp:org.a.B", "&uv:ruff", "uv:ruff==1",
                      "uv:ruff[extra]", "fp:org.a.B//beta", "-foo", "uv:--all", "pac::foo",
                      "fp:foo", "uv:foo-", "fp:org.a.-b"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, r"packages\.org:2:"):
                self.parse("# title\n" + token)

    def test_explicit_arch_reason_wins_in_both_orders(self):
        for content in ("foo &foo", "&foo foo", "pac:foo &pac:foo",
                        "&pac:foo pac:foo", "foo &pac:foo", "&foo pac:foo",
                        "&foo &foo foo &pac:foo &bar"):
            with self.subTest(content=content):
                expected_deps = {"bar"} if "&bar" in content else set()
                self.assertEqual(self.parse(content),
                                 ({"pac": {"foo"}, "fp": set(), "uv": set()}, expected_deps))

    def test_explicit_arch_reason_wins_across_files_in_both_orders(self):
        other = self.path.with_name("fractal.txt")
        self.path.write_text("foo &bar fp:org.a.B uv:ruff", encoding="utf-8")
        other.write_text("&pac:foo &baz", encoding="utf-8")
        for paths in ([self.path, other], [other, self.path]):
            with self.subTest(paths=paths):
                self.assertEqual(lists.parse_package_lists([str(p) for p in paths]),
                                 ({"pac": {"foo"}, "fp": {"org.a.B"}, "uv": {"ruff"}}, {"bar", "baz"}))

    def test_fractal_duplicate_declaration_regression(self):
        content = "ocrmypdf &tesseract-data-eng &tesseract-data-pol\ntesseract-data-eng\n"
        self.assertEqual(self.parse(content),
                         ({"pac": {"ocrmypdf", "tesseract-data-eng"}, "fp": set(), "uv": set()},
                          {"tesseract-data-pol"}))

    def test_repo_qualified_arch_rejected(self):
        for token in ("extra/foo", "pac:extra/foo", "&extra/foo", "&pac:extra/foo"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, r"packages\.org:1:"):
                self.parse(token)

    def test_comments_and_dedup(self):
        self.assertEqual(self.parse("* heading\na b # comment\n&c ; ignored\nfp:org.a.B fp:org.a.B"),
                         ({"pac": {"a", "b"}, "fp": {"org.a.B"}, "uv": set()}, {"c"}))

    def test_case_sensitive_fp(self):
        desired, _ = self.parse("fp:org.a.B fp:org.a.b")
        self.assertEqual(desired["fp"], {"org.a.B", "org.a.b"})

    def test_format(self):
        self.assertEqual(lists.format_entries({"pac": {"b", "a"}, "fp": {"org.a.B"}, "uv": {"ruff"}}),
                         ["a", "b", "fp:org.a.B", "uv:ruff"])

    def test_new_roundtrip(self):
        packages = {"pac": {"a", "b"}, "fp": {"org.a.B"}, "uv": {"ruff"}}
        self.assertEqual(self.parse("\n".join(lists.format_entries(packages))), (packages, set()))
