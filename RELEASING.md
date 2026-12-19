# Releasing

Releases are published as GitHub releases. The package is not on PyPI.

1. Set `version` in `pyproject.toml`.
2. Rename the `Unreleased` heading in `CHANGELOG.md` to `<version> - <date>`.
3. Update the `@v<version>` install pin in `README.md` and in the example below.
4. Merge to `main`, then create a GitHub release with tag `v<version>` (e.g. `v0.2.0`).
   `.github/workflows/release.yml` checks that the tag matches the package version, then builds
   the wheel and sdist and attaches them to the release.

Users install with:

```bash
pip install git+https://github.com/12burb/justthespec@v0.2.0
```

or download the wheel from the release page.

The browser page is deployed separately: every push to `main` that touches `web/`, `src/` or
`pyproject.toml` rebuilds it through `.github/workflows/pages.yml`.
