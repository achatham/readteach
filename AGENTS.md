# Project Rules (readteach)

- **Always commit completed work:** Before finishing any task that modifies this repository, verify the changes and commit everything to git on the current branch. Do not leave completed changes uncommitted.
- **Keep generated/local files ignored:** Rely on `.gitignore` so `data/`, `*.db` (`*.db-wal`, `*.db-shm`), `frontend/dist/`, `.venv/`, and `node_modules/` stay untracked. Never commit secrets, API keys, or credentials.
- **Build, test, and deploy:** After frontend or backend changes, run `cd frontend && npm run build` (when frontend code changed), run the relevant `pytest` suite (`python3 -m pytest ...`), and restart `systemctl --user restart readteach` when deploying live changes.
