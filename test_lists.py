import tempfile
import unittest
from pathlib import Path

import pipac  # exposes src/ during the source-layout migration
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

    def test_conflicting_arch_reason(self):
        with self.assertRaisesRegex(ValueError, r"packages\.org:1:"):
            self.parse("foo &pac:foo")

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
