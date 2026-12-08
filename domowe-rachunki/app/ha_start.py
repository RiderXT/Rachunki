"""Start kontenera. Jako aplikacja Home Assistant (istnieje /data/options.json) uruchamia panel, wejście
z menu HA i pobieranie faktur. Bez tego pliku (docker compose) uruchamia sam panel, jak dotąd."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

OPTIONS = Path("/data/options.json")
DB = Path("/data/rachunki.sqlite")
IMPORT_DIR = Path("/share/rachunki_import")
PANEL = [sys.executable, "-m", "app.panel", "run", "app/dashboard.py", "--server.headless=true", "--server.port=8501"]


def is_empty(db):
    """True, gdy bazy nie ma albo nie zawiera żadnych danych użytkownika."""
    if not db.exists():
        return True
    c = sqlite3.connect(db)
    try:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return not any(c.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                       for t in ("bills", "subscriptions", "manual_items") if t in tables)
    finally:
        c.close()


def import_database():
    """Jednorazowe przeniesienie bazy ze starej instalacji; nigdy nie nadpisuje bazy z danymi."""
    source = IMPORT_DIR / DB.name
    if not source.is_file() or not is_empty(DB):
        return
    src, dst = sqlite3.connect(source), sqlite3.connect(DB)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    device = IMPORT_DIR / "pgnig_device_id"
    if device.is_file():
        shutil.copy(device, DB.parent / device.name)
    print(f"Zaimportowano bazę z {source}", flush=True)


def link_pdf_dir(target):
    """Baza przechowuje ścieżki /pdf/..., więc /pdf wskazuje na wybrany katalog."""
    Path(target).mkdir(parents=True, exist_ok=True)
    link = Path("/pdf")
    if link.is_symlink():
        link.unlink()
    elif link.exists():
        link.rmdir()
    link.symlink_to(target)


def main():
    if not OPTIONS.exists():
        os.execvp(PANEL[0], PANEL + ["--server.address=0.0.0.0"])
    options = json.loads(OPTIONS.read_text())
    link_pdf_dir(options.pop("pdf_dir", None) or "/share/rachunki")
    for key, value in options.items():
        if value not in (None, ""):
            os.environ[key.upper()] = str(value)
    os.environ.update(DB_PATH=str(DB), PDF_DIR="/pdf")
    import_database()

    commands = [PANEL + ["--server.address=127.0.0.1", "--server.baseUrlPath=panel"],
                [sys.executable, "-m", "app.web"], ["nginx", "-c", "/srv/nginx-ha.conf"]]
    if os.environ.get("IMAP_HOST"):
        commands.append([sys.executable, "-m", "app.water_mail", "--loop"])
    if os.environ.get("PGNIG_LOGIN"):
        commands.append([sys.executable, "-m", "app.pgnig", "--loop"])
    procs = [subprocess.Popen(c) for c in commands]
    # gdy którykolwiek proces padnie, kończymy całość, żeby błąd był widoczny w HA
    while all(p.poll() is None for p in procs):
        time.sleep(5)
    for p in procs:
        p.terminate()
    sys.exit(1)


if __name__ == "__main__":
    main()
