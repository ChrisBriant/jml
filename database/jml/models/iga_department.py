import uuid
from datetime import date, datetime, timezone
from enum import Enum as PyEnum
from typing import Any, Optional

from sqlalchemy import (
    Column,
    DateTime,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    delete,
    func,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import relationship, selectinload

from ..db import AsyncSession, Base


def _to_json_safe(value: Any) -> Any:
    if isinstance(value, PyEnum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


class IGADepartment(Base):
    __tablename__ = "iga_departments"
    __table_args__ = (
        UniqueConstraint(
            "source_system",
            "source_id",
            name="uq_iga_departments_source_system_source_id",
        ),
    )

    department_id = Column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    source_system = Column(
        String,
        nullable=False,
        default="HR_SYSTEM",
        index=True,
    )
    source_id = Column(
        String,
        nullable=False,
        index=True,
    )
    name = Column(String, nullable=False, index=True)
    description = Column(Text, nullable=True)
    # Kept without a DB FK so child departments can be synced before parent departments
    parent_department_id = Column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    users = relationship(
        "IGAUser",
        back_populates="department",
    )

    @classmethod
    def _default_options(cls):
        return (selectinload(cls.users),)

    @classmethod
    async def create_one(
        cls,
        db: AsyncSession,
        source_id: str,
        name: str,
        source_system: str = "HR_SYSTEM",
        description: Optional[str] = None,
        parent_department_id: Optional[uuid.UUID] = None,
        department_id: Optional[uuid.UUID] = None,
    ):
        resolved_department_id = department_id
        if resolved_department_id is None:
            try:
                resolved_department_id = uuid.UUID(str(source_id))
            except ValueError:
                resolved_department_id = uuid.uuid4()

        now = datetime.now(timezone.utc)
        department = cls(
            department_id=resolved_department_id,
            source_system=source_system.strip().upper(),
            source_id=str(source_id),
            name=name,
            description=description,
            parent_department_id=parent_department_id,
            created_at=now,
            updated_at=now,
        )

        try:
            db.add(department)
            await db.commit()
            await db.flush()
            await db.refresh(department)
        except IntegrityError as ie:
            print("Error inserting IGA department", ie)
            await db.rollback()
            return None

        inserted_dept = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(cls.department_id == department.department_id)
        )
        return inserted_dept.scalar_one_or_none()

    @classmethod
    async def update_one(
        cls,
        db: AsyncSession,
        department_id: uuid.UUID,
        updates: dict,
    ):
        dept_result = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(cls.department_id == department_id)
        )
        department = dept_result.scalar_one_or_none()

        if department is None:
            return None

        allowed_fields = {
            "name",
            "description",
            "parent_department_id",
        }

        try:
            for field, value in updates.items():
                if field not in allowed_fields:
                    continue

                if hasattr(department, field):
                    print("UPDATING", field, value)
                    setattr(department, field, value)

            department.updated_at = datetime.now(timezone.utc)

            await db.commit()
            await db.flush()
            await db.refresh(department)
        except IntegrityError as ie:
            print("Error updating IGA department", ie)
            await db.rollback()
            return None

        updated_dept = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(cls.department_id == department_id)
        )
        return updated_dept.scalar_one_or_none()

    @classmethod
    async def upsert_from_source(
        cls,
        db: AsyncSession,
        source_id: str,
        name: str,
        source_system: str = "HR_SYSTEM",
        description: Optional[str] = None,
        parent_department_id: Optional[uuid.UUID] = None,
    ):
        """
        Ingest or update an IGADepartment from a source system and write IGAAudit
        when a department is created or modified.

        Returns: (IGADepartment | None, event_type: str, changed_fields: dict)
        """
        from .iga_audit import IGAAudit

        source_system_norm = source_system.strip().upper()
        source_id_str = str(source_id)

        existing = await cls.get_by_source_id(
            db=db,
            source_id=source_id_str,
            source_system=source_system_norm,
        )

        if existing is None:
            created = await cls.create_one(
                db=db,
                source_system=source_system_norm,
                source_id=source_id_str,
                name=name,
                description=description,
                parent_department_id=parent_department_id,
            )
            if created is None:
                return None, "ERROR", {}

            created_id = created.department_id
            created_name = created.name

            await IGAAudit.create_one(
                db=db,
                entity_type="DEPARTMENT",
                entity_id=created_id,
                action="CREATED",
                description=(
                    f"Ingested department '{created_name}' from {source_system_norm} "
                    f"(source_id={source_id_str})"
                ),
                details={"source_system": source_system_norm, "source_id": source_id_str},
            )
            refreshed = await cls.get_by_id(db, created_id)
            return refreshed, "CREATED", {}

        incoming_values = {
            "name": name,
            "description": description,
            "parent_department_id": parent_department_id,
        }

        changed_fields: dict[str, dict[str, Any]] = {}
        raw_updates: dict[str, Any] = {}

        for field, new_val in incoming_values.items():
            old_val = getattr(existing, field)
            if old_val != new_val:
                raw_updates[field] = new_val
                changed_fields[field] = {
                    "old": _to_json_safe(old_val),
                    "new": _to_json_safe(new_val),
                }

        if not raw_updates:
            return existing, "UNCHANGED", {}

        updated = await cls.update_one(
            db=db,
            department_id=existing.department_id,
            updates=raw_updates,
        )
        if updated is None:
            return None, "ERROR", changed_fields

        updated_id = updated.department_id
        updated_name = updated.name

        await IGAAudit.create_one(
            db=db,
            entity_type="DEPARTMENT",
            entity_id=updated_id,
            action="UPDATED",
            description=(
                f"Updated department '{updated_name}' from {source_system_norm}"
            ),
            details=changed_fields,
        )
        refreshed = await cls.get_by_id(db, updated_id)
        return refreshed, "UPDATED", changed_fields

    @classmethod
    async def delete_by_id(
        cls,
        db: AsyncSession,
        department_id: uuid.UUID,
    ):
        try:
            result = await db.execute(
                delete(cls).where(cls.department_id == department_id)
            )
            await db.commit()
        except IntegrityError as ie:
            print("Error deleting IGA department", ie)
            await db.rollback()
            return False

        if result.rowcount > 0:
            return True
        else:
            return False

    @classmethod
    async def get_by_id(
        cls,
        db: AsyncSession,
        department_id: uuid.UUID,
    ):
        """Retrieve an IGA department by ID."""
        result = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(cls.department_id == department_id)
        )
        return result.scalar_one_or_none()

    @classmethod
    async def get_by_source_id(
        cls,
        db: AsyncSession,
        source_id: str,
        source_system: str = "HR_SYSTEM",
    ):
        """Retrieve an IGA department by source system and source ID."""
        result = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(
                cls.source_system == source_system.strip().upper(),
                cls.source_id == str(source_id),
            )
        )
        return result.scalar_one_or_none()

    @classmethod
    async def get_by_name(
        cls,
        db: AsyncSession,
        name: str,
    ):
        """Retrieve an IGA department by name."""
        result = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .where(cls.name == name)
        )
        return result.scalar_one_or_none()

    @classmethod
    async def get_all(cls, db: AsyncSession):
        """Get all IGA departments."""
        result = await db.execute(
            select(cls).options(*cls._default_options())
        )
        return result.scalars().all()

    @classmethod
    async def get_all_paginated(
        cls,
        db: AsyncSession,
        page: int = 1,
        page_size: int = 10,
    ):
        """Get all IGA departments paginated."""
        total_result = await db.execute(
            select(func.count()).select_from(cls)
        )
        total = total_result.scalar_one()

        offset = (page - 1) * page_size

        result = await db.execute(
            select(cls)
            .options(*cls._default_options())
            .order_by(cls.name.asc())
            .offset(offset)
            .limit(page_size)
        )

        return result.scalars().all(), total