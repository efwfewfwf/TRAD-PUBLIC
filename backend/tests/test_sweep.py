import numpy as np

from trad.analytics.sweep import candidates, walk_forward


def test_walk_forward_follows_the_regime_and_never_peeks() -> None:
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 0.001, (400, 2))
    mat = noise.copy()
    mat[:200, 0] += 0.01  # config 0 wins the first half
    mat[200:, 1] += 0.01  # config 1 wins the second half
    oos, picks = walk_forward(mat, train=100, test=50)
    assert len(oos) == 300  # folds start at 0, 50, ..., 250
    assert picks[0] == 0 and picks[-1] == 1
    # the fold whose train window is [100, 200) must still pick 0 even though its test window favours 1
    assert picks[2] == 0
    np.testing.assert_array_equal(oos[100:150], mat[200:250, 0])


def test_candidates_compile() -> None:
    cands = candidates()
    assert len(cands) == len({label for label, _, _ in cands})
    for _, prog, _ in cands:
        prog.compile()
