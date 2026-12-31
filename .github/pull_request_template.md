## Summary

<!-- Describe what this PR changes and why. -->

## Checklist

- [ ] Core remains **zero-dependency** (`pyproject.toml` `dependencies = []`, standard library only) and **AGPL-free**.
- [ ] All unit and E2E tests pass (`python -B -X utf8 -m unittest discover -s tests`).
- [ ] `python -B -X utf8 scripts/release_audit.py --repo . --dist <dist_dir> --require-sdist` returns `RESULT=PASS`.
- [ ] No private paths, personal notes, secrets, or proprietary domain strings were added.
- [ ] `README.md` / `README.ko.md` / `CHANGELOG.md` updated if user-facing behavior changed.
