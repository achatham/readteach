# Project Rules (readteach)

- **Always commit completed work:** Before finishing any task that modifies this repository, verify the changes and commit everything to git on the current branch. Do not leave completed changes uncommitted.
- **Keep generated/local files ignored:** Rely on `.gitignore` so `data/`, `*.db` (`*.db-wal`, `*.db-shm`), `frontend/dist/`, `.venv/`, and `node_modules/` stay untracked. Never commit secrets, API keys, or credentials.
- **Build, test, and deploy:** After frontend or backend changes, run `cd frontend && npm run build` (when frontend code changed) and run the relevant `pytest` suite (`PYTHONPATH=. python3 -m pytest ...`). Merging to `main` automatically tests and deploys to Cloud Run and Firebase Hosting via `.github/workflows/deploy.yml` (use `systemctl --user restart readteach` only for legacy local systemd deployments).
