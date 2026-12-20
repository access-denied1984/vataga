from tests.product.world import Git, World


def test_remove_records_and_forgets_worktree(tmp_path):
    world = World()
    git = Git(world, tmp_path)
    folder = git.folder(12)
    git.prepare('feat/sp-12/a-title', folder)

    git.remove('feat/sp-12/a-title', folder)

    assert world.removed == [('feat/sp-12/a-title', folder)]
    assert git.worktree_of('feat/sp-12/a-title') is None
