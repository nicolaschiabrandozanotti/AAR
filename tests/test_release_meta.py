"""Version pins agree, and build-release.sh / install-from-artifact.sh accept a semver pre-release."""
import json, os, re, unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def rd(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


class ReleaseMeta(unittest.TestCase):
    def test_versions_agree_and_changelog_section_exists(self):
        v = json.loads(rd("plugin", ".claude-plugin", "plugin.json"))["version"]
        self.assertEqual(json.loads(rd(".claude-plugin", "marketplace.json"))["plugins"][0]["version"], v)
        self.assertRegex(rd("CHANGELOG.md"), r"(?m)^## \[%s\]" % re.escape(v))  # build-release.sh extracts notes by this heading

    def test_prerelease_accepted_by_install_version_check(self):
        rx = re.search(r'\[\[ "\$V" =~ (\^[^ ]+\$) \]\]', rd("scripts", "install-from-artifact.sh")).group(1)
        self.assertTrue(re.match(rx, "1.3.0-rc.1"))


if __name__ == "__main__":
    unittest.main()
