
from typing import AsyncGenerator, Dict, List, Optional, Set
from uuid import UUID
from schemas.iga.iga import CorrelatedUser
from database.jml.db import AsyncSession, SessionLocal
from database.jml.models.iga_user import IGAUser
from services.jml.connectors.ldap_connector import LdapConnector
from services.jml.auth import get_token_hr,get_token_lark
from fastapi import APIRouter, Depends, HTTPException, Query, status, Response
import os

router = APIRouter(tags=["Joiners Movers Leavers"])

HR_ENDPOINT_URL = os.environ.get("HR_ENDPOINT_URL")
DIRECTORY_BASE_URL = os.environ.get("LARK_ENDPOINT_URL")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency provider for async database sessions."""
    async with SessionLocal() as session:
        yield session



@router.get(
    "/correlations",
    response_model=List[CorrelatedUser],
    status_code=status.HTTP_200_OK,
    summary="List User Correlations [CorrelatedUser]",
)
async def get_correlations(
    db: AsyncSession = Depends(get_db),
):
    """
        Get a list of the user accounts onboarded to IGA and the correlation records with the target system
    """
    token_lark = get_token_lark()
    #Get from the database
    all_onboarded_users = await IGAUser.get_all(db)
    #Create LDAP connect
    ldap_connector = LdapConnector("ou=People,dc=neuropunk",token_lark,DIRECTORY_BASE_URL)
    correlation_result = await ldap_connector.correlate(all_onboarded_users)
    return correlation_result
