# Releasing the `latentlab` package to PyPI

The `python/` directory ships to PyPI as
[`latentlab`](https://pypi.org/project/latentlab/). The landing page
(`AgentMcpPanel`) instructs users to `pip install latentlab`, so a
working PyPI release is part of the user-facing contract.

Publishing is automated by `.github/workflows/publish-latentlab.yml`.
After the one-time bootstrap below, every release is a tag push.

## One-time bootstrap

The first release has to happen manually because PyPI's Trusted
Publishing requires the project to already exist before you can bind
a publisher to it. After this you never touch PyPI credentials again.

### 1. Create a PyPI account that will own the project

Either a personal account or a shared maintainer account. Enable 2FA.

### 2. Upload v0.2.0 manually to claim the name

```bash
# From the repo root
cd python
python -m pip install --upgrade build twine

# Optional dry-run on TestPyPI first
python -m build
python -m twine upload --repository testpypi dist/*
pip install --index-url https://test.pypi.org/simple/ \
            --extra-index-url https://pypi.org/simple/ \
            latentlab
python -c "import latentlab; print(latentlab.__version__)"

# Real PyPI
python -m twine upload dist/*
```

You'll be prompted for a PyPI API token. Generate one at
<https://pypi.org/manage/account/token/> with scope "Entire account"
(needed for the first upload of a brand-new project) and discard it
once the trusted publisher is wired below.

### 3. Wire Trusted Publishing for future releases

1. Open <https://pypi.org/manage/project/latentlab/settings/publishing/>.
2. Click "Add a new publisher" → GitHub.
3. Fill in:
   - **Owner**: `mitmedialab`
   - **Repository name**: `latent-lab`
   - **Workflow name**: `publish-latentlab.yml`
   - **Environment name**: `pypi`
4. Save.

### 4. Create the `pypi` environment in GitHub

`Repo → Settings → Environments → New environment → "pypi"`. No
secrets are needed (OIDC handles auth). Optionally add a "required
reviewer" rule so releases need a manual approval click before they
publish — recommended.

## Cutting a release

For every release after the bootstrap:

1. Make sure `main` is green and the change you want to ship is on it.
2. Bump `version` in `python/pyproject.toml`. The installed
   `__version__` is derived from package metadata, so this is the
   single source of truth.
3. Commit and push to `main`.
4. Tag and push:

   ```bash
   git tag v$(python -c "import tomllib,pathlib; print(tomllib.loads(pathlib.Path('python/pyproject.toml').read_text())['project']['version'])")
   git push origin --tags
   ```

5. Watch the Actions tab. The `Publish latentlab` workflow will:
   - Verify the tag matches `pyproject.toml`'s version.
   - Build sdist + wheel under `python/dist/`.
   - Upload to PyPI via OIDC (no token).
6. Confirm <https://pypi.org/project/latentlab/> shows the new
   version, then `pip install --upgrade latentlab` and run
   `python -c "import latentlab; print(latentlab.__version__)"` (or
   call the `latentlab_version` MCP tool from a connected host) to
   smoke-test.

## When NOT to release

- Server-only changes (FastAPI routes, processing pipeline, database
  migrations) do **not** require a `latentlab` release. The client
  adapts via OpenAPI discovery.
- Test-only or doc-only changes inside `python/` do not warrant a
  release. Bump `version` only when something a `pip install`er
  would observe changes — tool signatures, default behavior, new
  tool or submodule, bug fix.

## Versioning policy

Pre-1.0 follow rolling 0.x.y: every user-visible change to MCP tool
behavior bumps the patch number; namespace restructures or new
submodules bump the minor. See `python/CONTRIBUTING.md` for the
three regression classes each new endpoint must guard against.

## Migration note (one-time)

Pre-v0.2.0 this package was published as `latentlab-mcp` with module
path `latentlab_mcp`. v0.2.0+ ships as `latentlab` with module path
`latentlab.mcp`. The console script `latentlab-mcp` is preserved.
Host configs need to swap `"-m", "latentlab_mcp"` for
`"-m", "latentlab.mcp"`.
