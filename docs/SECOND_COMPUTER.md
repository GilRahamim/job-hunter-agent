# Job Hunter on another computer

The other computer needs only Docker Desktop. The app comes as a finished image
(`ghcr.io/gilrahamim/job-hunter-agent`, published by CI after the tests pass on `master`), so there is no
Python to install and no packages to update. Your CV, jobs and statuses travel in one zip.

**The zip is private**: it holds your CV and applications. Move it by USB stick or your own cloud drive,
and never commit it. API keys are not in it.

## 1. On the computer you use now

```powershell
.venv\Scripts\python -m jobhunter.transfer export
```

It prints where the zip is (`data/transfer/`). It can run while the dashboard is open, but not during a search.

## 2. On the other computer, the first time

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
2. Unzip into a folder of its own, e.g. `C:\job-hunter`, and open a terminal there.
3. Optional: if you use API keys, copy your `.env` file into the same folder.
4. Start the app, then load your data into it:
   ```powershell
   docker compose up -d
   docker compose exec app python -m jobhunter.transfer import /transfer
   ```
5. Open http://localhost:8501.

From then on it starts together with Docker Desktop.

## Update the app

```powershell
docker compose pull
docker compose up -d
```

Your data stays; it lives in Docker volumes. **`docker compose down -v` deletes it** (plain `down` does not).

## Take the data back, or bring it over again

Importing **replaces** the jobs and statuses, it does not merge them. Work on one computer at a time and
move the data when you switch. The database that was replaced is kept in `data/backups/`.

- From the Docker computer (the zip appears in its folder):
  ```powershell
  docker compose exec app python -m jobhunter.transfer export --out /transfer
  ```
- Into the main computer:
  ```powershell
  .venv\Scripts\python -m jobhunter.transfer import <path to the zip>
  ```
- Into the Docker computer again: put the new zip in its folder, then
  ```powershell
  docker compose exec app python -m jobhunter.transfer import /transfer/<name of the zip>
  ```

`config.yaml` is never imported. To carry over changed settings, copy the file yourself and run
`docker compose restart`.

## What works there

- The dashboard, status tracking and the regular search: everything, with no AI model
  (`matching.llm_scoring: false` in `config.yaml`).
- The smart agent needs a model: LM Studio on that computer, server running on port 1234, with the model
  named in `config.yaml` (`llm.model`); or a cloud provider with its key in `.env`.
- Not in a container: opening Claude Code from the dashboard and desktop notifications.
- Mac with Apple Silicon: works through emulation, slower.
