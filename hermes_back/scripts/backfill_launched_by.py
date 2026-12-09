"""Script de backfill de launched_by et launched_by_name depuis history_events et activity_logs."""
import argparse
import sqlite3
import sys
from pathlib import Path
# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from app.config import settings  # noqa: E402
def backfill(db_path: Path, dry_run: bool = False) -> None:
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    # Vérifier que les colonnes existent
    cursor.execute("PRAGMA table_info(executions)")
    cols = {row["name"] for row in cursor.fetchall()}
    if "launched_by" not in cols or "launched_by_name" not in cols:
        print("Columns launched_by or launched_by_name missing in executions table.")
        conn.close()
        return
    cursor.execute("SELECT run_id, launched_by, launched_by_name, control_id FROM executions")
    runs = cursor.fetchall()
    updated_count = 0
    # Vérifier si history_events existe
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='history_events'")
    has_history = bool(cursor.fetchone())
    # Vérifier si logs existe
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='logs'")
    has_logs = bool(cursor.fetchone())
    for r in runs:
        run_id = r["run_id"]
        current_lb = r["launched_by"]
        current_lbn = r["launched_by_name"]
        new_lb = current_lb
        new_lbn = current_lbn
        # 1. Chercher dans history_events
        if has_history and (not new_lb or not new_lbn):
            cursor.execute(
                """
                SELECT author_id, author_label FROM history_events
                WHERE run_id = ? AND action_type IN ('execution', 'rerun_submitted')
                ORDER BY occurred_at ASC LIMIT 1
                """,
                (run_id,),
            )
            h = cursor.fetchone()
            if h:
                if not new_lb and h["author_id"]:
                    new_lb = h["author_id"]
                if not new_lbn and h["author_label"]:
                    new_lbn = h["author_label"]
        # 2. Chercher dans logs (activity_logger)
        if has_logs and (not new_lb or not new_lbn):
            cursor.execute(
                """
                SELECT email, full_name FROM logs
                WHERE description LIKE ? OR description LIKE ?
                ORDER BY action_start_time ASC LIMIT 1
                """,
                (f"%{run_id}%", f"%{r['control_id']}%"),
            )
            log_row = cursor.fetchone()
            if log_row:
                if not new_lb and log_row["email"]:
                    new_lb = log_row["email"]
                if not new_lbn and log_row["full_name"]:
                    new_lbn = log_row["full_name"]
        if new_lb != current_lb or new_lbn != current_lbn:
            updated_count += 1
            print(f"[{'DRY RUN' if dry_run else 'APPLY'}] run_id={run_id} -> launched_by={new_lb}, launched_by_name={new_lbn}")
            if not dry_run:
                cursor.execute(
                    "UPDATE executions SET launched_by = ?, launched_by_name = ? WHERE run_id = ?",
                    (new_lb, new_lbn, run_id),
                )
    if not dry_run:
        conn.commit()
    conn.close()
    print(f"Finished backfill. Total updated: {updated_count}")
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill launched_by in executions table")
    parser.add_argument("--dry-run", action="store_true", help="Do not commit changes")
    parser.add_argument("--db-path", type=Path, default=Path(settings.data_dir) / "hermes.db")
    args = parser.parse_args()
    backfill(args.db_path, dry_run=args.dry_run)

