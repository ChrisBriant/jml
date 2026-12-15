
from typing import AsyncGenerator, Dict, List, Optional, Set
from uuid import UUID
from schemas.iga.iga import CorrelatedUser, OnboardInputSchema
from database.jml.db import AsyncSession, SessionLocal
from database.jml.models.jml_cycle_run import JMLCycleRun
from database.jml.models.iga_user import IGAUser
from services.jml.connectors.ldap_connector import LdapConnector
from services.jml.connectors.hr_connector import HRConnector
from services.jml.auth import get_token_hr,get_token_lark
from services.jml.user_onboarding import sync_hr_employees_and_report,fetch_all_hr_employees
from schemas.iga.iga import IGAUserResponse
from fastapi import APIRouter, Depends, HTTPException, Query, status, Response, Depends
import os
import asyncio
import requests
import logging
import traceback
from services.jml.connectors.base import ConnectorStatus
from services.jml.connectors.registry import get_connector_config

logger = logging.getLogger(__name__)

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


@router.post(
    "/onboard/users",
    response_model=Dict,
    status_code=status.HTTP_200_OK,
    summary="Onboard new users",
)
async def onboard_users(
    system_data: OnboardInputSchema,
    db: AsyncSession = Depends(get_db),
):
    """Perform the onboarding process."""
    cycle = await JMLCycleRun.start_cycle(
        db=db,
        source_system=system_data.source_system,
        cycle_type="HR_SYNC",
        triggered_by="MANUAL",
    )
    cycle_id = cycle.cycle_id if cycle is not None else None
    config = get_connector_config(1)

    try:
        token = await asyncio.to_thread(config.token_provider)
    except requests.RequestException as exc:
        if cycle_id is not None:
            await JMLCycleRun.fail_cycle(
                db=db,
                cycle_id=cycle_id,
                error_message=f"Source system unavailable: {exc}",
            )
        raise HTTPException(status_code=400, detail="Source system unavailable")

    try:
        all_employees = await fetch_all_hr_employees(token)
        onboarded_report = await sync_hr_employees_and_report(
            db,
            all_employees["items"],
            system_data.source_system,
            "MANUAL",
            cycle_id,
        )
    except Exception as exc:
        traceback.print_exc()
        await db.rollback()
        if cycle_id is not None:
            await JMLCycleRun.fail_cycle(
                db=db,
                cycle_id=cycle_id,
                error_message=str(exc),
            )
        raise HTTPException(status_code=400, detail="JML Cycle Failed to Run")

    return onboarded_report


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
    config = get_connector_config(connector_id)
    try:
        token = await asyncio.to_thread(config.token_provider)
    except requests.RequestException as exc:
        status_code = (
            exc.response.status_code
            if getattr(exc, "response", None) is not None
            else None
        )
        return ConnectorStatus(
            target_system=config.target_system,
            connected=False,
            status_code=status_code,
            message=f"{config.target_system} authentication endpoint unreachable: {exc}",
        )

    connector = config.builder(token)
    connector_status = await connector.get_connector_status()

    if connector_status.connected:
        logger.info("%s connector is ready (%s)", config.target_system, connector_status.status_code)
    else:
        logger.warning(
            "%s connector unavailable (%s): %s",
            config.target_system,
            connector_status.status_code,
            connector_status.message,
        )

    return connector_status