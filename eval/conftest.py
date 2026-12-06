# Keep a repo-wide `pytest` run from collecting the demo project (it ships with a failing test on purpose)
# or the hidden tests (they only make sense inside a task workspace).
collect_ignore = ["demo_repo", "hidden_tests", "results"]
