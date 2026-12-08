
from typing import AsyncGenerator, Dict, List, Optional, Set
from uuid import UUID
from schemas.iga.iga import CorrelatedUser
from database.jml.db import AsyncSession, SessionLocal
from database.jml.models.iga_user import IGAUser
from services.jml.connectors.ldap_connector import LdapConnector
from services.jml.auth import get_token_hr,get_token_lark
from schemas.iga.iga import IGAUserResponse
from fastapi import APIRouter, Depends, HTTPException, Query, status, Response, Depends
import os
import asyncio
import requests
from services.jml.connectors.base import ConnectorStatus

router = APIRouter(tags=["Joiners Movers Leavers"])

HR_ENDPOINT_URL = os.environ.get("HR_ENDPOINT_URL")
DIRECTORY_BASE_URL = os.environ.get("LARK_ENDPOINT_URL")

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency provider for async database sessions."""
    async with SessionLocal() as session:
        yield session




@router.get(
    "/onboarded/users",
    response_model=List[IGAUserResponse],
    status_code=status.HTTP_200_OK,
    summary="List Users Onboarded from Source",
)
async def get_onboarded_users(
    db: AsyncSession = Depends(get_db),
):
    """
        Get a list of the user accounts onboarded to IGA
    """
    #Get from the database
    all_onboarded_users = await IGAUser.get_all(db)
    onboarded_users_result = [ IGAUserResponse.model_validate(user) for user in all_onboarded_users]
    return onboarded_users_result



@router.get(
    "/correlations",
    response_model=List[CorrelatedUser],
    status_code=status.HTTP_200_OK,
    summary="List User Correlations [CorrelatedUser]",
)
async def get_correlations(
    db: AsyncSession = Depends(get_db),
    token_lark = Depends(get_token_lark)
):
    """
        Get a list of the user accounts onboarded to IGA and the correlation records with the target system
    """
    #token_lark = get_token_lark()
    #Get from the database
    all_onboarded_users = await IGAUser.get_all(db)
    #Create LDAP connect
    ldap_connector = LdapConnector("ou=People,dc=neuropunk",token_lark,DIRECTORY_BASE_URL)
    correlation_result = await ldap_connector.correlate(all_onboarded_users)
    return correlation_result


@router.get(
    "/connector/status",
    response_model=ConnectorStatus,
    status_code=status.HTTP_200_OK,
    summary="Get the status of a connector",
)
async def get_connector_status(
    connector_id: int = Query(),
):
    """
        Get the status of a connector
    """
    #TODO : Needs to get the token for the HR system in the same manner
    #       Needs to have a form of selection
    #       Need to add the HR Connector class with get_connection_status implemented
    try:
        token_lark = await asyncio.to_thread(get_token_lark)
        print("Token Lark",token_lark)
    except requests.RequestException as exc:
        status_code = (
            exc.response.status_code
            if getattr(exc, "response", None) is not None
            else None
        )
        return ConnectorStatus(
            target_system="OPENLDAP",
            connected=False,
            status_code=status_code,
            message=f"Lark authentication endpoint unreachable: {exc}",
        )
    

    #Create LDAP connect
    ldap_connector = LdapConnector("ou=People,dc=neuropunk",token_lark,DIRECTORY_BASE_URL)
    connector_status = await ldap_connector.get_connector_status()
    print("CONNECTOR STATUS", connector_status)
    if connector_status.connected:
        print("LDAP connector is ready:", connector_status.status_code)
    else:
        print("LDAP connector unavailable:", connector_status.status_code, status.message)
    return connector_status