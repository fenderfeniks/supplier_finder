from pathlib import Path
from typing import Callable

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from supplier_finder.backend.database.models import Base, RunRow, SupplierRow, utcnow
from supplier_finder.backend.domain.models import RunResult, SupplierCard
from supplier_finder.config.settings import DatabaseConfig, get_settings


def region_key(region: str) -> str:
    return " ".join(region.casefold().replace("ё", "е").split())


class Repository:
    def __init__(self, url: str, config: DatabaseConfig | None = None):
        cfg = config or get_settings().database
        parsed = make_url(url)
        sqlite = parsed.get_backend_name() == "sqlite"
        if sqlite and parsed.database and parsed.database != ":memory:":
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        options = {"pool_pre_ping": True}
        if sqlite:
            options["connect_args"] = {"check_same_thread": False, "timeout": cfg.sqlite_timeout_seconds}
        else:
            options.update(
                connect_args={"connect_timeout": cfg.connect_timeout_seconds},
                pool_timeout=cfg.pool_timeout_seconds,
                pool_size=cfg.pool_size,
                max_overflow=0,
            )
        self.engine = create_engine(url, **options)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)

    def save_card(self, card: SupplierCard) -> int:
        with self.sessions.begin() as session:
            row = session.scalar(
                select(SupplierRow).where(
                    SupplierRow.domain == card.domain,
                    SupplierRow.category == card.category,
                    SupplierRow.region_key == region_key(card.requested_region),
                )
            )
            if row is None:
                row = SupplierRow(
                    domain=card.domain,
                    category=card.category,
                    region_key=region_key(card.requested_region),
                    requested_region=card.requested_region,
                    notes="",
                )
                session.add(row)
            row.status = card.status
            row.snapshot = card.model_dump(mode="json")
            row.checked_at = utcnow()
            session.flush()
            return row.id

    def list_cards(
        self,
        category: str | None = None,
        region: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        statement = select(SupplierRow)
        if category:
            statement = statement.where(SupplierRow.category == category)
        if region and region.strip():
            statement = statement.where(SupplierRow.region_key == region_key(region))
        if status:
            statement = statement.where(SupplierRow.status == status)
        with self.sessions() as session:
            rows = session.scalars(
                statement.order_by(SupplierRow.checked_at.desc(), SupplierRow.id).limit(limit)
            )
            return [{"id": row.id, "card": row.snapshot, "notes": row.notes} for row in rows]

    def save_notes(self, supplier_id: int, notes: str) -> None:
        with self.sessions.begin() as session:
            row = session.get(SupplierRow, supplier_id)
            if row is None:
                raise ValueError("Карточка не найдена")
            row.notes = notes

    def known_domains(self, category: str, region: str) -> list[str]:
        """All saved cards in this scope, independent of the UI display limit."""
        with self.sessions() as session:
            return list(
                session.scalars(
                    select(SupplierRow.domain)
                    .where(
                        SupplierRow.category == category,
                        SupplierRow.region_key == region_key(region),
                    )
                    .order_by(SupplierRow.checked_at.desc(), SupplierRow.id)
                )
            )

    def apply_source_exclusions(self, rejection: Callable[[str], str | None]) -> int:
        """Reclassify legacy sources without deleting records, notes or evidence timestamps."""
        changed = 0
        with self.sessions.begin() as session:
            for row in session.scalars(select(SupplierRow).where(SupplierRow.status != "excluded")):
                card = SupplierCard.model_validate(row.snapshot)
                reason = rejection(card.website)
                if reason:
                    card.status = "excluded"
                    card.reasons = ["Источник исключён повторной проверкой: " + reason]
                    row.status = card.status
                    row.snapshot = card.model_dump(mode="json")
                    changed += 1
        return changed

    def list_regions(self, limit: int = 1000) -> list[str]:
        with self.sessions() as session:
            statement = (
                select(SupplierRow.requested_region)
                .distinct()
                .order_by(SupplierRow.requested_region)
                .limit(limit)
            )
            return list(session.scalars(statement))

    def start_run(self, run_id: str, category: str, region: str) -> None:
        with self.sessions.begin() as session:
            session.add(RunRow(id=run_id, category=category, region=region, state="running", result={}))

    def finish_run(self, result: RunResult, state: str = "completed") -> None:
        with self.sessions.begin() as session:
            row = session.get(RunRow, result.run_id)
            if row:
                row.state = state
                row.finished_at = utcnow()
                row.result = result.model_dump(mode="json")

    def recent_runs(self, limit: int = 10) -> list[dict]:
        with self.sessions() as session:
            rows = session.scalars(select(RunRow).order_by(RunRow.started_at.desc()).limit(limit))
            return [
                {
                    "id": row.id,
                    "category": row.category,
                    "region": row.region,
                    "state": row.state,
                    "started_at": row.started_at.isoformat(),
                    "result": row.result,
                }
                for row in rows
            ]
