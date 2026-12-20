# bookmark-digest

**▶ Play:** https://ideafactory-labs.github.io/bookmark-digest/ — live once the first PR is merged.

> **Stage: experiment.** Created by [factory](https://github.com/krmayankk/factory) from
> [its idea file](https://github.com/krmayankk/factory/blob/main/ideas/bookmark-digest.md). Built by agents behind CI and human approval gates;
> expect rough edges until the stage changes.

## What it is

See the idea file. Agents replace this section as the project takes shape.

## Working on it

| Command | Does |
|---|---|
| `make test` | the project's checks (CI runs the same) |
| `make up` / `make down` | start / stop anything that costs money — only via the `live` workflow, after approval |
| `make verify` | the runtime check from the idea's "How we'll know it works" |
| `make evidence` | capture proof (logs, screenshots, cost) for the PR |

## X authorization (probe step 1)

One-time, on your laptop (Python 3.9+, stdlib only). The X app must be type "Web App,
Automated App or Bot" with callback `http://localhost:3000/callback`:

```
python3 scripts/x_authorize.py path/to/.env
```

It reads `X_CLIENT_ID` / `X_CLIENT_SECRET` from the `.env` (or asks), opens X's Allow page,
reads 5 bookmarks as a live test, and writes `X_REFRESH_TOKEN` into that `.env` (mode 600),
never printing it. Copy it into the GitHub secret `X_REFRESH_TOKEN` in environment `x`.
The probe (`proposed-workflows/probe.yml`, once moved to `.github/workflows/`) keeps the
rotating token alive in an encrypted Actions cache (`state/x.enc`, key `X_STATE_KEY`).
Install the dependency first: `pip install -r requirements.txt`.

Guardrails this repository was born with are listed in [`CLAUDE.md`](CLAUDE.md).
