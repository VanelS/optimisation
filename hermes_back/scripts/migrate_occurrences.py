"""Script de migration et rattachement des exécutions historiques aux occurrences de contrôle."""
import argparse
import csv
from datetime import date, timedelta
from pathlib import Path
from app.api.deps import AppContext
from app.core import database, repository
from app.domain.scheduling.periods import Frequency, Period
from app.services.occurrence_service import OccurrenceService
def migrate(
    csv_path: Path | None,
    dry_run: bool = False,
    target_control: str | None = None,
    ctx: AppContext | None = None,
) -> None:
    context = ctx or AppContext.from_config()
    db_path = context.db_path
    database.initialize_raw_db(db_path)
    service = OccurrenceService(db_path, context.controls_root, context.untracked_dir)
    # 1. Lire le CSV de seed s'il existe
    schedules_by_ctrl: dict[str, dict] = {}
    if csv_path and csv_path.is_file():
        with open(csv_path, mode="r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=";")
            for row in reader:
                cid = row.get("control_id")
                if not cid:
                    continue
                schedules_by_ctrl[cid] = {
                    "frequency": row.get("frequency", "monthly"),
                    "interval": int(row.get("interval") or 1),
                    "due_offset_days": int(row.get("due_offset_days") or 10),
                    "default_owner_name": row.get("owner_name"),
                }
    print(f"--- Migration des occurrences (dry_run={dry_run}, control={target_control}) ---")
    # 2. Créer ou mettre à jour les schedules
    if not dry_run:
        for cid, sc_data in schedules_by_ctrl.items():
            if target_control and cid != target_control:
                continue
            service.upsert_schedule(cid, sc_data)
    # 3. Rattacher chaque exécution existante
    query = "SELECT * FROM executions ORDER BY started_at ASC"
    rows = database.fetch_all(db_path, query)
    rattachements = []
    for r in rows:
        cid = r["control_id"]
        if target_control and cid != target_control:
            continue
        run_id = r["run_id"]
        c_date = r["control_date"] if "control_date" in r.keys() else None
        s_at = r["started_at"] if "started_at" in r.keys() else None
        run_date_str = (c_date or s_at or "")[:10]
        try:
            run_d = date.fromisoformat(run_date_str) if run_date_str else date.today()
        except Exception:
            run_d = date.today()
        sc_info = service.get_schedule(cid) or schedules_by_ctrl.get(cid)
        if sc_info:
            freq = Frequency(sc_info["frequency"])
            interval = sc_info.get("interval", 1)
            offset = sc_info.get("due_offset_days", 10)
            # Période = date - offset
            ref_d = run_d - timedelta(days=offset)
            period = Period.for_date(ref_d, freq, interval=interval)
        else:
            period = Period.for_date(run_d, Frequency.ad_hoc)
        rattachements.append(
            {
                "run_id": run_id,
                "control_id": cid,
                "period_key": period.key,
                "run_date": run_date_str,
            }
        )
        if not dry_run:
            sched_to_use = sc_info or {
                "due_offset_days": 0,
                "due_in_business_days": False,
            }
            occ = service.create_occurrence_if_absent(cid, period, sched_to_use, today=run_d)
            c_version = r["control_version"] if "control_version" in r.keys() else None
            service.link_run_to_occurrence(occ["id"], run_id, c_version)
    # 4. Mettre à jour les dispositions existantes (valid_from_period = période du run)
    if not dry_run:
        disp_rows = database.fetch_all(db_path, "SELECT * FROM dispositions WHERE valid_from_period IS NULL")
        for d in disp_rows:
            origin_run = d["run_id_at_disposition"] if "run_id_at_disposition" in d.keys() else None
            from_per = None
            if origin_run:
                ex = repository.get_execution(db_path, origin_run)
                if ex and ex.get("occurrence_id"):
                    occ = service.get_occurrence(ex["occurrence_id"])
                    if occ:
                        from_per = occ["period_key"]
                if not from_per and ex and ex.get("control_date"):
                    from_per = str(ex["control_date"])[:7]
            if from_per:
                with database.transaction(db_path) as conn:
                    conn.execute(
                        "UPDATE dispositions SET valid_from_period = ? WHERE disposition_id = ?",
                        (from_per, d["disposition_id"]),
                    )
    print(f"Exécutions traitées : {len(rattachements)}")
    if dry_run:
        for it in rattachements[:10]:
            print(f"  [DRY-RUN] Run {it['run_id'][:12]} -> {it['control_id']} / {it['period_key']}")
        if len(rattachements) > 10:
            print(f"  ... et {len(rattachements) - 10} autre(s)")
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migration des occurrences Hermès")
    parser.add_argument("--dry-run", action="store_true", help="Simuler sans modifier la base")
    parser.add_argument("--control", type=str, default=None, help="Cibler un seul contrôle")
    parser.add_argument("--csv", type=Path, default=Path("data/schedules_seed.csv"), help="Chemin du CSV de seed")
    args = parser.parse_args()
    migrate(csv_path=args.csv, dry_run=args.dry_run, target_control=args.control)

