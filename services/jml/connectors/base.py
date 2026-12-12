from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from uuid import UUID

from database.jml.db import AsyncSession
from database.jml.models.iga_user import IGAUser
from schemas.iga.iga import CorrelatedUser


@dataclass
class ConnectorStatus:
    target_system: str
    connected: bool
    status_code: Optional[int] = None
    message: Optional[str] = None


@dataclass
class ProvisionResult:
    user_id: UUID
    source_id: str
    target_system: str
    action: str  # CREATED, UPDATED, DISABLED, UNCHANGED, SKIPPED, FAILED
    uid: Optional[str] = None
    target_id: Optional[str] = None
    message: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)


class Connector(ABC):
    """Base class for all JML connectors (source and target systems)."""

    target_system: str

    def __init__(self, target_system: str, token: str, base_url: str, timeout: float = 30.0):
        self.target_system = target_system.strip().upper()
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    @abstractmethod
    async def fetch_users(self, **kwargs) -> List[Dict[str, Any]]:
        """Fetch users from the external system via API."""
        raise NotImplementedError

    @abstractmethod
    async def get_connector_status(self) -> ConnectorStatus:
        """Check connectivity and authentication against the external system."""
        raise NotImplementedError


class TargetConnector(Connector, ABC):
    """Base class for JML target systems that support correlation and provisioning."""

    @abstractmethod
    def map_user(self, iga_user: IGAUser, uid: str) -> Dict[str, Any]:
        """Map an IGAUser record into the target system's user payload."""
        raise NotImplementedError

    @abstractmethod
    async def provision(
        self,
        users: List[IGAUser],
        jml_db: AsyncSession,
    ) -> List[ProvisionResult]:
        """Provision a list of IGAUsers to the target system and update JML state."""
        raise NotImplementedError

    @abstractmethod
    async def correlate(
        self,
        users: List[IGAUser],
    ) -> List[CorrelatedUser]:
        """Compare IGAUsers against the target directory without making changes."""
        raise NotImplementedError