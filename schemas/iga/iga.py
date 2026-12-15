import enum
from datetime import date, datetime
from typing import Any, Dict, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from database.jml.models.enums import EmploymentStatus, EmploymentType


# ---------------------------------------------------------------------------
# HR -> IGA Ingest Mapping Schemas
# ---------------------------------------------------------------------------

class HRDepartmentToIGADepartment(BaseModel):
    """Maps a department object from the HR API to IGADepartment.upsert_from_source."""
    model_config = ConfigDict(extra="ignore")

    source_id: UUID = Field(..., alias="department_id")
    name: str
    description: Optional[str] = None
    parent_department_id: Optional[UUID] = None

    def to_upsert_kwargs(self, source_system: str = "HR_SYSTEM") -> Dict[str, Any]:
        return {
            "source_system": source_system,
            "source_id": str(self.source_id),
            "name": self.name,
            "description": self.description,
            "parent_department_id": self.parent_department_id,
        }


class HREmployeeToIGAUser(BaseModel):
    """Maps an employee object from GET /hr/employees to IGAUser.upsert_from_source."""
    model_config = ConfigDict(extra="ignore")

    source_id: UUID = Field(..., alias="employee_id")
    employee_number: Optional[str] = None
    username: Optional[str] = None
    first_name: str
    last_name: str
    email: Optional[str] = None
    job_title: str
    department_id: Optional[UUID] = None
    manager_id: Optional[UUID] = None
    employment_status: EmploymentStatus
    employment_type: EmploymentType
    start_date: date
    end_date: Optional[date] = None
    department: Optional[HRDepartmentToIGADepartment] = None

    def to_upsert_kwargs(
        self,
        source_system: str = "HR_SYSTEM",
        resolved_department_id: Optional[UUID] = None,
    ) -> Dict[str, Any]:
        return {
            "source_system": source_system,
            "source_id": str(self.source_id),
            "employee_number": self.employee_number,
            "username": self.username,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "email": self.email,
            "job_title": self.job_title,
            "department_id": (
                resolved_department_id
                if resolved_department_id is not None
                else self.department_id
            ),
            "manager_id": self.manager_id,
            "employment_status": self.employment_status,
            "employment_type": self.employment_type,
            "start_date": self.start_date,
            "end_date": self.end_date,
        }


# ---------------------------------------------------------------------------
# JML Model Read / Response Schemas
# ---------------------------------------------------------------------------

class IGADepartmentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    department_id: UUID
    source_system: str
    source_id: str
    name: str
    description: Optional[str] = None
    parent_department_id: Optional[UUID] = None


class IGADepartmentResponse(IGADepartmentSummary):
    created_at: datetime
    updated_at: datetime


class IGAUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    source_system: str
    source_id: str
    employee_number: Optional[str] = None
    username: Optional[str] = None
    first_name: str
    last_name: str
    email: Optional[str] = None
    job_title: str
    department_id: Optional[UUID] = None
    manager_id: Optional[UUID] = None
    employment_status: EmploymentStatus
    employment_type: EmploymentType
    start_date: date
    end_date: Optional[date] = None
    created_at: datetime
    updated_at: datetime
    department: Optional[IGADepartmentSummary] = None

class CorrelationStatus(str, enum.Enum):
    UNCORRELATED = "UNCORRELATED"  # Does not exist in LDAP
    ACTIVE = "ACTIVE"              # Exists in target OU and all attributes + enabled match
    CHANGED = "CHANGED"            # Exists in target OU with attribute or enabled differences
    OTHER_OU = "OTHER_OU"          # Exists in LDAP, but under a different OU than target_ou_dn


class AttributeChange(BaseModel):
    old: Optional[Any] = None
    new: Optional[Any] = None


class CorrelatedUser(BaseModel):
    iga_user_id: UUID
    source_id: str
    employee_number: Optional[str] = None
    full_name: str
    email: Optional[str] = None
    employment_status: EmploymentStatus
    target_system: str
    status: CorrelationStatus
    target_uid: Optional[str] = None
    target_dn: Optional[str] = None
    current_enabled: Optional[bool] = None
    expected_enabled: bool
    changed_attributes: Dict[str, AttributeChange] = Field(default_factory=dict)
    notes: Optional[str] = None

class OnboardInputSchema(BaseModel):
    source_system : str = "HR_SYSTEM"