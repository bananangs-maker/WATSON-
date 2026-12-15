"""SQLite-consistent backup. Existing files are never overwritten."""
import argparse,sqlite3,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ci_studio.db import db_path
p=argparse.ArgumentParser();p.add_argument('destination');a=p.parse_args()
destination=Path(a.destination).resolve();source=db_path().resolve()
if destination==source or destination.exists():raise SystemExit('Choose a new destination file; existing files are preserved.')
if not source.exists():raise SystemExit('Database does not exist.')
destination.parent.mkdir(parents=True,exist_ok=True)
with sqlite3.connect(source) as src,sqlite3.connect(destination) as dst:src.backup(dst)
with sqlite3.connect(destination) as db:
 if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise SystemExit('Backup integrity check failed.')
print(destination)
