import tempfile
import unittest
from pathlib import Path

from panel.projects import project_folder, shown_names


class ProjectFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.repo = self.make("code/website/src/deep").parents[1]
        (self.repo / ".git").mkdir()

    def make(self, path):
        folder = self.home / path
        folder.mkdir(parents=True)
        return folder

    def find(self, folder, **options):
        return project_folder(str(folder), self.home, **options)

    def test_repository(self):
        self.assertEqual(self.find(self.repo), str(self.repo))
        self.assertEqual(self.find(self.repo / "src/deep"), str(self.repo))

    def test_worktree_counts_as_its_main_repository(self):
        tree = self.make("trees/fix/src").parent
        (tree / ".git").write_text(f"gitdir: {self.repo}/.git/worktrees/fix\n")
        self.assertEqual(self.find(tree / "src"), str(self.repo))
        (tree / ".git").write_text("gitdir: ../../code/website/.git/worktrees/fix\n")
        self.assertEqual(self.find(tree / "src"), str(self.repo))

    def test_worktree_of_a_bare_repository(self):
        tree = self.make("trees/fix")
        (tree / ".git").write_text("gitdir: /srv/shop.git/worktrees/fix\n")
        self.assertEqual(self.find(tree), "/srv/shop.git")
        self.assertEqual(shown_names(["/srv/shop.git"], {}), {"/srv/shop.git": "shop"})

    def test_submodule_and_unreadable_git_file(self):
        module = self.make("code/website/lib/x")
        (module / ".git").write_text("gitdir: ../../.git/modules/x\n")
        self.assertEqual(self.find(module), str(module))
        (module / ".git").write_bytes(b"\xff\xfe\x00")
        self.assertEqual(self.find(module), str(module))

    def test_huge_git_file_is_not_read_whole(self):
        folder = self.make("odd")
        (folder / ".git").write_text("gitdir: /srv/shop/.git/worktrees/" + "x" * 100_000)
        self.assertEqual(self.find(folder), str(folder))

    def test_folder_without_git(self):
        self.assertEqual(self.find(self.make("notes/a")), str(self.home / "notes/a"))

    def test_home_is_a_repository(self):
        (self.home / ".git").mkdir()
        self.assertEqual(self.find(self.make("notes/a")), str(self.home / "notes/a"))
        self.assertEqual(self.find(self.repo / "src"), str(self.repo))
        self.assertEqual(self.find(self.home), "")
        tree = self.make("trees/dots")
        (tree / ".git").write_text(f"gitdir: {self.home}/.git/worktrees/dots\n")
        self.assertEqual(self.find(tree), str(tree))

    def test_no_project(self):
        for folder in (self.home, "/", "", "relative/x", "/a\0b", f"{self.home}/"):
            self.assertEqual(self.find(folder), "", folder)
        self.assertEqual(project_folder(None, self.home), "")

    def test_folder_that_is_gone(self):
        self.assertEqual(self.find(self.repo / "gone/x"), str(self.repo))
        self.assertEqual(self.find("/old/place"), "/old/place")
        known = ["/old", "/old/place", "/old/pl"]
        self.assertEqual(self.find("/old/place/deep", known=known), "/old/place")
        self.assertEqual(self.find(self.home / "gone", known=["", "/"]), str(self.home / "gone"))


class ShownNames(unittest.TestCase):
    def test_last_part_of_the_path(self):
        self.assertEqual(shown_names(["/w/api"], {}), {"/w/api": "api"})

    def test_equal_names_get_their_parents(self):
        a, b, c = "/w/client-a/website", "/w/client-b/website", "/w/api"
        self.assertEqual(shown_names([a, b, c], {}),
                         {a: "client-a/website", b: "client-b/website", c: "api"})
        self.assertEqual(shown_names(["/x/p/site", "/y/p/site"], {}),
                         {"/x/p/site": "x/p/site", "/y/p/site": "y/p/site"})
        self.assertEqual(shown_names(["/site", "/y/site"], {}), {"/site": "/site", "/y/site": "y/site"})

    def test_bare_repository_beside_its_clone(self):
        names = shown_names(["/w/shop", "/w/shop.git"], {})
        self.assertEqual(len(set(names.values())), 2, names)

    def test_chosen_names(self):
        a, b = "/w/a/site", "/w/b/site"
        self.assertEqual(shown_names([a, b], {a: "Shop", b: "Shop"}), {a: "Shop", b: "Shop"})
        self.assertEqual(shown_names([a, b], {a: "Shop"}), {a: "Shop", b: "site"})

    def test_chosen_name_never_swallows_another_project(self):
        self.assertEqual(shown_names(["/w/x", "/w/api"], {"/w/x": "api"}),
                         {"/w/x": "api", "/w/api": "w/api"})


if __name__ == "__main__":
    unittest.main()
