"""Moving personal data between computers: export to a zip, import from it (or from its unzipped folder)."""
import os
import sqlite3
import zipfile

import pytest

from jobhunter import db, transfer


def make_db(path, status="applied"):
    with db.connect(path) as con:
        con.execute("INSERT OR REPLACE INTO jobs (id, dedupe_key, source, title, company, url, first_seen, "
                    "last_seen, status) VALUES ('j1','k','ats','Dev','Acme','http://x','2026-01-01','2026-01-01',?)",
                    (status,))


def status_of(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT status FROM jobs WHERE id='j1'").fetchone()[0]
    finally:
        con.close()


@pytest.fixture
def pc(tmp_path):
    """A project folder with an owner, a second user, and files that must stay behind."""
    root = tmp_path / "pc"
    files = {"config.yaml": "llm: {}", ".env": "KEY=fake", "docker-compose.portable.yml": "services: {}",
             "docs/SECOND_COMPUTER.md": "# hi", "cv/me.txt": "my cv", "cv/notes/facts.md": "facts",
             "data/tailored/j1/cv.md": "tailored", "data/logs/run.log": "log", "data/run.lock": "1",
             "data/backups/old.db": "old", "users/dana/config.yaml": "a: 1", "users/dana/cv/dana.txt": "cv",
             "users/dana/.env": "KEY=fake"}
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    os.utime(root / "cv/me.txt", (1_700_000_000, 1_700_000_000))
    make_db(root / "data/jobs.db")
    make_db(root / "users/dana/data/jobs.db", "interview")
    return root


def test_export_holds_personal_data_but_no_secrets_or_leftovers(pc, tmp_path):
    out = transfer.export_bundle(tmp_path / "b.zip", pc)
    with zipfile.ZipFile(out) as z:
        assert set(z.namelist()) == {
            "config.yaml", "docker-compose.yml", "START_HERE.md", "cv/me.txt", "cv/notes/facts.md",
            "data/jobs.db", "data/tailored/j1/cv.md",
            "users/dana/config.yaml", "users/dana/cv/dana.txt", "users/dana/data/jobs.db"}


def test_export_without_a_database_fails_and_leaves_no_file(tmp_path):
    with pytest.raises(transfer.TransferError):
        transfer.export_bundle(tmp_path / "b.zip", tmp_path)
    assert not (tmp_path / "b.zip").exists()


@pytest.mark.parametrize("unzipped", [False, True])
def test_import_restores_everything(pc, tmp_path, unzipped):
    bundle = transfer.export_bundle(tmp_path / "b.zip", pc)
    if unzipped:
        with zipfile.ZipFile(bundle) as z:
            z.extractall(tmp_path / "kit")
        bundle = tmp_path / "kit"
    new = tmp_path / "laptop"
    transfer.import_bundle(bundle, new)
    assert status_of(new / "data/jobs.db") == "applied"
    assert status_of(new / "users/dana/data/jobs.db") == "interview"
    assert (new / "data/tailored/j1/cv.md").read_text() == "tailored"
    assert (new / "users/dana/cv/dana.txt").exists()
    assert not (new / "config.yaml").exists()            # the main settings are never overwritten


def test_import_keeps_cv_dates_because_the_newest_cv_wins(pc, tmp_path):
    transfer.import_bundle(transfer.export_bundle(tmp_path / "b.zip", pc), tmp_path / "laptop")
    assert abs((tmp_path / "laptop/cv/me.txt").stat().st_mtime - 1_700_000_000) <= 2


def test_import_backs_up_the_database_it_replaces_even_while_it_is_open(pc, tmp_path):
    bundle = transfer.export_bundle(tmp_path / "b.zip", pc)
    laptop = tmp_path / "laptop"
    make_db(laptop / "data/jobs.db", "new")
    reader = sqlite3.connect(laptop / "data/jobs.db")     # the dashboard
    try:
        transfer.import_bundle(bundle, laptop)
        assert reader.execute("SELECT status FROM jobs").fetchone()[0] == "applied"
    finally:
        reader.close()
    backups = list((laptop / "data/backups").glob("jobs-before-import-*.db"))
    assert [status_of(b) for b in backups] == ["new"]


def test_import_ignores_paths_outside_the_personal_folders(pc, tmp_path):
    bundle = transfer.export_bundle(tmp_path / "b.zip", pc)
    with zipfile.ZipFile(bundle, "a") as z:
        for name in ("cv/../../evil.txt", "dashboard.py", "/cv/evil.txt", "users/../evil.txt"):
            z.writestr(name, "x")
    transfer.import_bundle(bundle, tmp_path / "laptop")
    assert not list(tmp_path.rglob("evil.txt"))
    assert not (tmp_path / "laptop/dashboard.py").exists()


def test_import_rejects_something_that_is_not_a_bundle(tmp_path):
    (tmp_path / "x.zip").write_text("nope")
    for bad in (tmp_path / "x.zip", tmp_path / "missing.zip", tmp_path):
        with pytest.raises(transfer.TransferError):
            transfer.import_bundle(bad, tmp_path / "laptop")


def test_cli_refuses_while_a_search_is_running(monkeypatch, capsys):
    monkeypatch.setattr(transfer.runlock, "running_pid", lambda user=None: 123)
    assert transfer.main(["export"]) == 1
    assert "search is running" in capsys.readouterr().err
