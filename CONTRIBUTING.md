# Contributing

## Workflow

1. Open or pick a GitHub issue.
2. Branch from `dev`: `#<issue>-<type>/<snake_case_title>` (quote the name in zsh).
3. Open a PR **into `dev`** (`gh pr create --base dev`).
4. After merge: delete the task branch; close the issue if not auto-closed.

See [docs/git-standards.md](docs/git-standards.md).

## Local checks

```bash
make bootstrap
make lint          # ruff + format check + mypy
make test          # unit/smoke suite (Postgres-dependent tests may skip)
```

Isolation / Temporal / Helm jobs mirror CI — run when you touch those areas:

```bash
make test-isolation
make test-temporal-d6   # needs Postgres + Temporal
make helm-validate
```

## Commit messages

One-line subjects with a type prefix (`task:`, `feat:`, `fix:`, `docs:`,
`test:`, `refactor:`). Do not add AI co-author trailers.

## Scope

Prefer small, reviewable PRs. Do not rewrite git history, force-push `main`/`dev`,
or change live infrastructure without explicit maintainer approval.
