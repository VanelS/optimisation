"""Job quotidien pour la mise à jour des occurrences et le calcul des retards."""

from datetime import UTC, date, datetime

from loguru import logger

from app.api.deps import AppContext
from app.services.occurrence_service import OccurrenceService


def run_daily_job(ctx: AppContext | None = None) -> None:
    context = ctx or AppContext.from_config()
    service = OccurrenceService(
        db_path=context.db_path,
        controls_root=context.controls_root,
        untracked_dir=context.untracked_dir,
    )
    today = date.today()
    created = service.ensure_occurrences(today=today)
    lates = service.mark_late(now=datetime.now(UTC))
    logger.info("Daily occurrences job exécuté : {} occurrence(s) créée(s), {} passée(s) en retard", created, lates)


if __name__ == "__main__":
    run_daily_job()
