"""Service de gestion du cycle de vie des occurrences et des calendriers de contrôle."""
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from fastapi import HTTPException, status
from loguru import logger
from app.core import database, repository
from app.core.planning_service import count_unjudged_ko
from app.core.utils_io import now_iso
from app.domain.scheduling.periods import (
    Frequency,
    Period,
    due_date,
)
from app.domain.scheduling.schedules import (
    DefaultPeriod,
    DispositionPolicy,
    OccurrenceStatus,
    ScheduleUpdate,
)
from app.infrastructure.activity_logger import LogAction, log_service
class OccurrenceService:
    def __init__(self, db_path: Path, controls_root: Path, untracked_dir: Path | None = None):
        self.db_path = db_path
        self.controls_root = controls_root
        self.untracked_dir = untracked_dir
    # -------------------------------------------------------------------------
    # Calendriers (control_schedules)
    # -------------------------------------------------------------------------
    def list_schedules(self) -> list[dict[str, Any]]:
        database.initialize_raw_db(self.db_path)
        rows = database.fetch_all(
            self.db_path,
            "SELECT * FROM control_schedules ORDER BY control_id ASC",
        )
        return [dict(r) for r in rows]
    def get_schedule(self, control_id: str) -> dict[str, Any] | None:
        database.initialize_raw_db(self.db_path)
        row = database.fetch_one(
            self.db_path,
            "SELECT * FROM control_schedules WHERE control_id = ?",
            (control_id,),
        )
        return dict(row) if row else None
    def upsert_schedule(
        self,
        control_id: str,
        data: ScheduleUpdate | dict[str, Any],
        user: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        database.initialize_raw_db(self.db_path)
        existing = self.get_schedule(control_id)
        update_dict = data if isinstance(data, dict) else data.model_dump(exclude_unset=True)
        now_str = now_iso()
        user_name = (user.get("name") or user.get("full_name") or "system") if user else "system"
        if existing is None:
            # Création avec valeurs par défaut
            freq = update_dict.get("frequency", Frequency.monthly.value)
            if hasattr(freq, "value"):
                freq = freq.value
            interval = update_dict.get("interval", 1)
            due_offset_days = update_dict.get("due_offset_days", 10)
            due_in_biz = int(bool(update_dict.get("due_in_business_days", True)))
            def_period = update_dict.get("default_period", DefaultPeriod.previous.value)
            if hasattr(def_period, "value"):
                def_period = def_period.value
            def_owner_sub = update_dict.get("default_owner_sub")
            def_owner_name = update_dict.get("default_owner_name")
            disp_pol = update_dict.get("disposition_policy", DispositionPolicy.carry_over.value)
            if hasattr(disp_pol, "value"):
                disp_pol = disp_pol.value
            disp_val = update_dict.get("disposition_validity_periods")
            req_val = int(bool(update_dict.get("requires_validation", False)))
            active = int(bool(update_dict.get("active", True)))
            with database.transaction(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO control_schedules (
                        control_id, frequency, interval, due_offset_days, due_in_business_days,
                        default_period, default_owner_sub, default_owner_name, disposition_policy,
                        disposition_validity_periods, requires_validation, active, updated_at, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        control_id,
                        freq,
                        interval,
                        due_offset_days,
                        due_in_biz,
                        def_period,
                        def_owner_sub,
                        def_owner_name,
                        disp_pol,
                        disp_val,
                        req_val,
                        active,
                        now_str,
                        user_name,
                    ),
                )
        else:
            merged = {**existing, **update_dict}
            freq = merged.get("frequency")
            if hasattr(freq, "value"):
                freq = freq.value
            def_period = merged.get("default_period")
            if hasattr(def_period, "value"):
                def_period = def_period.value
            disp_pol = merged.get("disposition_policy")
            if hasattr(disp_pol, "value"):
                disp_pol = disp_pol.value
            with database.transaction(self.db_path) as conn:
                conn.execute(
                    """
                    UPDATE control_schedules SET
                        frequency = ?, interval = ?, due_offset_days = ?, due_in_business_days = ?,
                        default_period = ?, default_owner_sub = ?, default_owner_name = ?,
                        disposition_policy = ?, disposition_validity_periods = ?,
                        requires_validation = ?, active = ?, updated_at = ?, updated_by = ?
                    WHERE control_id = ?
                    """,
                    (
                        freq,
                        merged["interval"],
                        merged["due_offset_days"],
                        int(bool(merged["due_in_business_days"])),
                        def_period,
                        merged.get("default_owner_sub"),
                        merged.get("default_owner_name"),
                        disp_pol,
                        merged.get("disposition_validity_periods"),
                        int(bool(merged["requires_validation"])),
                        int(bool(merged["active"])),
                        now_str,
                        user_name,
                        control_id,
                    ),
                )
        if user:
            log_service.add_log(
                email=user.get("email") or "system",
                full_name=user_name,
                action=LogAction.UpdateSchedule,
                description={"action": "upsert_schedule", "control_id": control_id, "changes": update_dict},
            )
        return self.get_schedule(control_id)
    # -------------------------------------------------------------------------
    # Occurrences (control_occurrences)
    # -------------------------------------------------------------------------
    def list_occurrences_for_control(
        self,
        control_id: str,
        limit: int = 24,
    ) -> list[dict[str, Any]]:
        database.initialize_raw_db(self.db_path)
        rows = database.fetch_all(
            self.db_path,
            "SELECT * FROM control_occurrences WHERE control_id = ? ORDER BY period_start DESC, id DESC LIMIT ?",
            (control_id, limit),
        )
        return [dict(r) for r in rows]
    def get_occurrence(self, occurrence_id: int) -> dict[str, Any] | None:
        database.initialize_raw_db(self.db_path)
        row = database.fetch_one(
            self.db_path,
            "SELECT * FROM control_occurrences WHERE id = ?",
            (occurrence_id,),
        )
        return dict(row) if row else None
    def get_occurrence_by_key(self, control_id: str, period_key: str) -> dict[str, Any] | None:
        database.initialize_raw_db(self.db_path)
        row = database.fetch_one(
            self.db_path,
            "SELECT * FROM control_occurrences WHERE control_id = ? AND period_key = ?",
            (control_id, period_key),
        )
        return dict(row) if row else None
    def create_occurrence_if_absent(
        self,
        control_id: str,
        period: Period,
        schedule: dict[str, Any],
        today: date | None = None,
    ) -> dict[str, Any]:
        database.initialize_raw_db(self.db_path)
        existing = self.get_occurrence_by_key(control_id, period.key)
        if existing:
            return existing
        now_d = today or date.today()
        due_d = due_date(
            period,
            offset_days=schedule.get("due_offset_days", 10),
            business_days=bool(schedule.get("due_in_business_days", 1)),
        )
        # Statut initial : planned si période pas terminée, sinon open
        init_status = OccurrenceStatus.planned.value if now_d < period.end else OccurrenceStatus.open.value
        now_ts = now_iso()
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO control_occurrences (
                    control_id, period_key, period_start, period_end, due_at,
                    owner_sub, owner_name, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    control_id,
                    period.key,
                    period.start.isoformat(),
                    period.end.isoformat(),
                    due_d.isoformat(),
                    schedule.get("default_owner_sub"),
                    schedule.get("default_owner_name"),
                    init_status,
                    now_ts,
                ),
            )
        created = self.get_occurrence_by_key(control_id, period.key)
        if created:
            self.copy_template_steps_to_occurrence(control_id, created["id"], period)
        return created
    def list_planning_templates(self, control_id: str) -> list[dict[str, Any]]:
        database.initialize_raw_db(self.db_path)
        rows = database.fetch_all(
            self.db_path,
            "SELECT * FROM control_planning_templates WHERE control_id = ? ORDER BY sort_order ASC, id ASC",
            (control_id,),
        )
        return [dict(r) for r in rows]
    def set_planning_templates(self, control_id: str, templates: list[dict[str, Any]]) -> None:
        database.initialize_raw_db(self.db_path)
        with database.transaction(self.db_path) as conn:
            conn.execute("DELETE FROM control_planning_templates WHERE control_id = ?", (control_id,))
            for idx, t in enumerate(templates):
                conn.execute(
                    """
                    INSERT INTO control_planning_templates (
                        control_id, name, owner_sub, owner_name, offset_start_days, offset_end_days, sort_order, trigger
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        control_id,
                        t["name"],
                        t.get("owner_sub"),
                        t.get("owner_name"),
                        t.get("offset_start_days", 0),
                        t.get("offset_end_days", 5),
                        idx,
                        t.get("trigger"),
                    ),
                )
    def list_occurrence_steps(self, occurrence_id: int) -> list[dict[str, Any]]:
        database.initialize_raw_db(self.db_path)
        rows = database.fetch_all(
            self.db_path,
            "SELECT * FROM occurrence_steps WHERE occurrence_id = ? ORDER BY sort_order ASC, id ASC",
            (occurrence_id,),
        )
        return [dict(r) for r in rows]
    def copy_template_steps_to_occurrence(self, control_id: str, occurrence_id: int, period: Period) -> None:
        """Copie les étapes modèles avec calcul des dates par rapport au début de période."""
        templates = self.list_planning_templates(control_id)
        if not templates:
            return
        with database.transaction(self.db_path) as conn:
            for idx, tmpl in enumerate(templates):
                start_d = period.start + timedelta(days=tmpl["offset_start_days"])
                end_d = period.start + timedelta(days=tmpl["offset_end_days"])
                conn.execute(
                    """
                    INSERT INTO occurrence_steps (
                        occurrence_id, name, owner_sub, owner_name, start_date, end_date, status, sort_order
                    ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        occurrence_id,
                        tmpl["name"],
                        tmpl.get("owner_sub"),
                        tmpl.get("owner_name"),
                        start_d.isoformat(),
                        end_d.isoformat(),
                        idx,
                    ),
                )
    def ensure_occurrences(self, today: date | None = None) -> int:
        """Génère pour chaque calendrier actif l'occurrence courante et la précédente si absentes."""
        now_d = today or date.today()
        schedules = self.list_schedules()
        count = 0
        for sched in schedules:
            if not sched.get("active"):
                continue
            freq_str = sched.get("frequency")
            if freq_str == Frequency.ad_hoc.value:
                continue
            try:
                freq = Frequency(freq_str)
                interval = sched.get("interval", 1)
                p_current = Period.for_date(now_d, freq, interval=interval)
                p_prev = p_current.previous(interval=interval)
                for p in (p_prev, p_current):
                    before = self.get_occurrence_by_key(sched["control_id"], p.key)
                    if not before:
                        self.create_occurrence_if_absent(sched["control_id"], p, sched, today=now_d)
                        count += 1
            except Exception as exc:
                logger.warning("Erreur ensure_occurrences sur {}: {}", sched.get("control_id"), exc)
        return count
    def mark_late(self, now: datetime | None = None) -> int:
        """Passe en 'late' les occurrences dont l'échéance est dépassée et qui ne sont pas closes."""
        database.initialize_raw_db(self.db_path)
        now_dt = now or datetime.now(UTC)
        today_str = now_dt.date().isoformat()
        # Ne modifie pas done, validated, waived
        with database.transaction(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE control_occurrences
                SET status = 'late'
                WHERE due_at < ?
                  AND status NOT IN ('done', 'validated', 'waived', 'late')
                """,
                (today_str,),
            )
            return cur.rowcount
    def refresh(self, occurrence_id: int) -> dict[str, Any] | None:
        """Recalcule statut, ko_total et ko_unjudged de l'occurrence."""
        occ = self.get_occurrence(occurrence_id)
        if not occ:
            return None
        # Si waived ou validated, on ne bascule pas automatiquement
        cur_status = occ.get("status")
        if cur_status in (OccurrenceStatus.waived.value, OccurrenceStatus.validated.value):
            return occ
        control_id = occ["control_id"]
        # Récupérer le dernier run lié à l'occurrence ou de la période
        current_run_id = occ.get("current_run_id")
        latest_run = None
        if current_run_id:
            latest_run = repository.get_execution(self.db_path, current_run_id)
        if not latest_run:
            runs = repository.list_executions(self.db_path, control_id=control_id, limit=20)
            for r in runs:
                # Match occurrence_id direct ou control_date/started_at débutant par period_key
                if r.get("occurrence_id") == occurrence_id or str(r.get("control_date") or "").startswith(occ["period_key"]):
                    latest_run = r
                    current_run_id = r["run_id"]
                    break
        new_status = cur_status
        ko_total = occ.get("ko_total")
        ko_unjudged = occ.get("ko_unjudged")
        now_d = date.today()
        due_d = date.fromisoformat(occ["due_at"]) if occ.get("due_at") else None
        if latest_run:
            run_status = latest_run.get("status")
            # halted : run fusionné arrêté à l'enrichissement, il attend une reprise ou une relance.
            if run_status in ("queued", "running", "halted"):
                new_status = OccurrenceStatus.in_progress.value
            elif run_status == "failed":
                new_status = OccurrenceStatus.blocked.value
            elif run_status == "succeeded":
                ko_total = int(latest_run.get("n_ko") or 0)
                # Calculer les KO non jugés valides pour la période de l'occurrence
                ko_unjudged = count_unjudged_ko(self.db_path, self.untracked_dir, latest_run, period_key=occ["period_key"])
                if ko_unjudged > 0:
                    new_status = OccurrenceStatus.to_judge.value
                else:
                    new_status = OccurrenceStatus.done.value
        else:
            # Aucun run
            period_end = date.fromisoformat(occ["period_end"])
            if now_d < period_end:
                new_status = OccurrenceStatus.planned.value
            else:
                new_status = OccurrenceStatus.open.value
        # Si l'échéance est dépassée et qu'on n'est pas done/validated/waived
        if (
            due_d
            and now_d > due_d
            and new_status not in (OccurrenceStatus.done.value, OccurrenceStatus.validated.value, OccurrenceStatus.waived.value)
        ):
            new_status = OccurrenceStatus.late.value
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                UPDATE control_occurrences
                SET status = ?, current_run_id = ?, ko_total = ?, ko_unjudged = ?
                WHERE id = ?
                """,
                (new_status, current_run_id, ko_total, ko_unjudged, occurrence_id),
            )
        return self.get_occurrence(occurrence_id)
    def resolve_or_create_occurrence_for_run(
        self,
        control_id: str,
        period_key: str | None = None,
        control_date: str | None = None,
        parent_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Résout ou crée l'occurrence associée à un lancement ou rejeu d'exécution.

        - Si rejeu (parent_run_id) : hérite de l'occurrence_id du parent s'il existe.
        - Si period_key fourni : trouve ou crée l'occurrence correspondante.
        - Si absent : utilise default_period du calendrier (previous ou current).
        - Sans calendrier : crée une occurrence ad_hoc (period_key = ADHOC-<date>).
        - Si l'occurrence était 'done' ou 'validated', relancer la repasse en 'in_progress'.
        """
        database.initialize_raw_db(self.db_path)
        if parent_run_id:
            parent = repository.get_execution(self.db_path, parent_run_id)
            if parent and parent.get("occurrence_id"):
                parent_occ = self.get_occurrence(parent["occurrence_id"])
                if parent_occ:
                    return parent_occ
        sched = self.get_schedule(control_id)
        now_d = date.today()
        if sched is None or sched.get("frequency") == Frequency.ad_hoc.value:
            # Occurrence ad hoc
            ref_date = date.fromisoformat(control_date) if control_date else now_d
            p_adhoc = Period.for_date(ref_date, Frequency.ad_hoc)
            if period_key:
                p_adhoc = Period.parse(period_key)
            occ = self.get_occurrence_by_key(control_id, p_adhoc.key)
            if not occ:
                dummy_sched = {
                    "due_offset_days": 0,
                    "due_in_business_days": False,
                    "default_owner_sub": None,
                    "default_owner_name": None,
                }
                occ = self.create_occurrence_if_absent(control_id, p_adhoc, dummy_sched, today=now_d)
            return occ
        # Calendrier périodique actif
        freq = Frequency(sched["frequency"])
        interval = sched.get("interval", 1)
        if period_key:
            target_period = Period.parse(period_key)
        else:
            def_per = sched.get("default_period", DefaultPeriod.previous.value)
            p_cur = Period.for_date(now_d, freq, interval=interval)
            target_period = p_cur.previous(interval=interval) if def_per == DefaultPeriod.previous.value else p_cur
        occ = self.create_occurrence_if_absent(control_id, target_period, sched, today=now_d)
        # Si l'occurrence était déjà done ou validated, un nouveau run la repasse en in_progress
        if occ.get("status") in (OccurrenceStatus.done.value, OccurrenceStatus.validated.value):
            with database.transaction(self.db_path) as conn:
                conn.execute(
                    "UPDATE control_occurrences SET status = 'in_progress' WHERE id = ?",
                    (occ["id"],),
                )
            occ = self.get_occurrence(occ["id"])
        return occ
    def link_run_to_occurrence(
        self,
        occurrence_id: int,
        run_id: str,
        control_version: str | None = None,
    ) -> dict[str, Any] | None:
        """Rattache une exécution à une occurrence, fige la version si premier run et rafraîchit."""
        database.initialize_raw_db(self.db_path)
        occ = self.get_occurrence(occurrence_id)
        if not occ:
            return None
        frozen_version = occ.get("control_version") or control_version
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                UPDATE control_occurrences
                SET current_run_id = ?, control_version = COALESCE(control_version, ?), status = 'in_progress'
                WHERE id = ?
                """,
                (run_id, frozen_version, occurrence_id),
            )
            conn.execute(
                "UPDATE executions SET occurrence_id = ? WHERE run_id = ?",
                (occurrence_id, run_id),
            )
        return self.refresh(occurrence_id)
    def compute_disposition_validity(
        self,
        control_id: str,
        period_key: str | None,
    ) -> tuple[str | None, str | None]:
        """Calcule (valid_from_period, valid_until_period) selon la politique du calendrier."""
        if not period_key:
            return None, None
        sched = self.get_schedule(control_id)
        if not sched:
            return period_key, None
        pol = sched.get("disposition_policy", DispositionPolicy.carry_over.value)
        if pol == DispositionPolicy.carry_over.value:
            return period_key, None
        elif pol == DispositionPolicy.per_period.value:
            return period_key, period_key
        elif pol == DispositionPolicy.expire_after.value:
            n_per = sched.get("disposition_validity_periods") or 1
            cur_p = Period.parse(period_key)
            target = cur_p
            for _ in range(n_per - 1):
                target = target.next()
            return period_key, target.key
        return period_key, None
    def close(self, occurrence_id: int, user: dict[str, Any]) -> dict[str, Any]:
        """Clôture manuelle d'une occurrence (statut -> done)."""
        occ = self.get_occurrence(occurrence_id)
        if not occ:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Occurrence introuvable")
        user_name = user.get("name") or user.get("full_name") or "user"
        now_ts = now_iso()
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                UPDATE control_occurrences
                SET status = 'done', closed_at = ?, closed_by = ?
                WHERE id = ?
                """,
                (now_ts, user_name, occurrence_id),
            )
        log_service.add_log(
            email=user.get("email") or "user",
            full_name=user_name,
            action=LogAction.UpdateOccurrence,
            description={"action": "close_occurrence", "occurrence_id": occurrence_id},
        )
        return self.get_occurrence(occurrence_id)
    def validate(self, occurrence_id: int, user: dict[str, Any]) -> dict[str, Any]:
        """Validation manager d'une occurrence (done -> validated)."""
        user_role = str(user.get("role") or "").lower()
        if user_role not in ("manager", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seuls les managers et administrateurs peuvent valider une occurrence.",
            )
        occ = self.get_occurrence(occurrence_id)
        if not occ:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Occurrence introuvable")
        user_name = user.get("name") or user.get("full_name") or "manager"
        now_ts = now_iso()
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                UPDATE control_occurrences
                SET status = 'validated', validated_at = ?, validated_by = ?
                WHERE id = ?
                """,
                (now_ts, user_name, occurrence_id),
            )
        log_service.add_log(
            email=user.get("email") or "manager",
            full_name=user_name,
            action=LogAction.UpdateOccurrence,
            description={"action": "validate_occurrence", "occurrence_id": occurrence_id},
        )
        return self.get_occurrence(occurrence_id)
    def waive(self, occurrence_id: int, reason: str, user: dict[str, Any]) -> dict[str, Any]:
        """Dispense d'une occurrence (statut -> waived, motif obligatoire, manager)."""
        user_role = str(user.get("role") or "").lower()
        if user_role not in ("manager", "admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Seuls les managers et administrateurs peuvent dispenser une occurrence.",
            )
        if not reason or not reason.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Le motif de dispense est obligatoire.",
            )
        occ = self.get_occurrence(occurrence_id)
        if not occ:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Occurrence introuvable")
        user_name = user.get("name") or user.get("full_name") or "manager"
        now_ts = now_iso()
        with database.transaction(self.db_path) as conn:
            conn.execute(
                """
                UPDATE control_occurrences
                SET status = 'waived', waived_reason = ?, closed_at = ?, closed_by = ?
                WHERE id = ?
                """,
                (reason.strip(), now_ts, user_name, occurrence_id),
            )
        log_service.add_log(
            email=user.get("email") or "manager",
            full_name=user_name,
            action=LogAction.UpdateOccurrence,
            description={"action": "waive_occurrence", "occurrence_id": occurrence_id, "reason": reason},
        )
        return self.get_occurrence(occurrence_id)
