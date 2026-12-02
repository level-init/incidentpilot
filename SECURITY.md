# Security policy

## Supported versions

Security fixes land on the `dev` integration branch and ship to `main` with
verified slices. Use the latest `main` (or a release tag when published).

## Reporting a vulnerability

Do **not** open a public GitHub issue for security reports.

Email the maintainers via the GitHub org [level-init](https://github.com/level-init)
(preferred: open a **private** security advisory on this repository when
available), and include:

- Affected component / version (commit SHA or tag)
- Reproduction steps
- Impact assessment (auth bypass, data exposure, remedia privilege, etc.)

We aim to acknowledge reports within a few business days.

## Local / demo credentials

`AUTH_MODE=stub` and Bearer tokens such as `local-dev*` are **local development
only**. Never expose a stub-auth deployment on a shared network. Helm base
values intentionally use stub for Compose/kind; staging charts must not imply
OIDC until OIDC is implemented.
