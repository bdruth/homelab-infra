import hashlib
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import subprocess
import tempfile
import unittest


MODULE = (
    Path(__file__).resolve().parents[2]
    / "infrastructure/nas/gitea-restore/check-repositories.py"
)
SPEC = spec_from_file_location("check_repositories", MODULE)
checker = module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


def entry(path, empty=False):
    return {
        "path_sha256": hashlib.sha256(path.encode()).hexdigest(),
        "canonical": True,
        "empty": empty,
    }


class TestArchiveRepositories(unittest.TestCase):
    def setUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(workspace).resolve()
        self.owner = self.root / "test"
        self.owner.mkdir()
        self.path = self.owner / "project.git"
        self.git("init", "--bare", "-q", "-b", "main")
        self.oid = self.git("hash-object", "-w", "--stdin", input=b"test\n").strip()
        self.git("update-ref", "refs/tags/v1", self.oid.decode())
        self.manifest = {"rows": [entry("test/project.git")]}

    def git(self, *args, input=None):
        return subprocess.run(
            ["git", "--git-dir", str(self.path), *args],
            input=input, capture_output=True, check=True,
        ).stdout

    def test_existing_refs_and_head_match_across_phases(self):
        baseline = checker.verify(self.manifest, self.root)
        self.git("pack-refs", "--all")
        self.assertTrue(checker.verify(self.manifest, self.root, baseline)["accepted"])

    def test_missing_repository_is_refused_even_with_equal_counts(self):
        self.manifest["rows"] = [entry("test/other.git")]
        result = checker.verify(self.manifest, self.root)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["missing_nonempty"], 1)
        self.assertEqual(result["additional_bare_repositories"], 1)

    def test_missing_empty_repository_is_reported(self):
        self.manifest["rows"].append(entry("test/empty.git", empty=True))
        result = checker.verify(self.manifest, self.root)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["missing_empty"], 1)

    def test_ref_change_fails_parity_without_exposing_names(self):
        baseline = checker.verify(self.manifest, self.root)
        self.git("update-ref", "refs/tags/new", self.oid.decode())
        result = checker.verify(self.manifest, self.root, baseline)
        self.assertFalse(result["accepted"])
        self.assertFalse(result["matches_prior"])
        self.assertNotIn("test/project.git", str(result))

    def test_changed_head_fails_parity(self):
        baseline = checker.verify(self.manifest, self.root)
        self.git("symbolic-ref", "HEAD", "refs/heads/different")
        self.assertFalse(checker.verify(self.manifest, self.root, baseline)["accepted"])

    def test_wiki_is_accepted_and_lost_wiki_fails_parity(self):
        wiki = self.owner / "project.wiki.git"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(wiki)], check=True)
        baseline = checker.verify(self.manifest, self.root)
        self.assertEqual(baseline["wiki_repositories"], 1)
        wiki.rename(self.root / "wiki-withheld")
        self.assertFalse(checker.verify(self.manifest, self.root, baseline)["accepted"])

    def test_linked_repository_is_refused(self):
        relocated = self.root / "outside-repository"
        self.path.rename(relocated)
        self.path.symlink_to(relocated, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "layout"):
            checker.verify(self.manifest, self.root)

    def test_shared_objects_are_refused(self):
        (self.path / "objects/info/alternates").write_text("/var/git/other\n")
        with self.assertRaisesRegex(ValueError, "shared object storage"):
            checker.verify(self.manifest, self.root)

    def test_missing_refs_in_nonempty_repository_are_refused(self):
        self.git("update-ref", "-d", "refs/tags/v1")
        with self.assertRaisesRegex(ValueError, "no refs"):
            checker.verify(self.manifest, self.root)

    def test_duplicate_database_paths_are_refused(self):
        self.manifest["rows"].append(entry("test/project.git"))
        with self.assertRaisesRegex(ValueError, "invalid database repository inventory"):
            checker.verify(self.manifest, self.root)


if __name__ == "__main__":
    unittest.main()
