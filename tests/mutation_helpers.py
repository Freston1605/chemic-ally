"""Shared mutation-negative assertion helper for repository contract guards."""


def assert_mutations_rejected(
    test_case,
    source_text,
    mutations,
    guard,
    message,
    *,
    replace_all=False,
):
    """Assert every source mutation makes *guard* report an error."""
    for label, old, new in mutations:
        with test_case.subTest(mutation=label):
            test_case.assertIn(old, source_text)
            if replace_all:
                mutated = source_text.replace(old, new)
            else:
                mutated = source_text.replace(old, new, 1)
            test_case.assertNotEqual(mutated, source_text)
            test_case.assertTrue(
                guard(mutated),
                f"{message}: {label}",
            )
