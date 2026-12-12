import asyncio, os
from dataclasses import dataclass
from typing import Callable, Dict

from fastapi import HTTPException, status

from services.jml.auth import get_token_hr, get_token_lark
from services.jml.connectors.base import Connector
from services.jml.connectors.hr_connector import HRConnector
from services.jml.connectors.ldap_connector import LdapConnector

# Import or read LARK_ENDPOINT_URL from your config/env
LARK_ENDPOINT_URL = os.environ.get("LARK_ENDPOINT_URL")



@dataclass(frozen=True)
class ConnectorConfig:
    target_system: str
    token_provider: Callable[[], str]
    builder: Callable[[str], Connector]


CONNECTOR_REGISTRY: Dict[int, ConnectorConfig] = {
    1: ConnectorConfig(
        target_system="HR_SYSTEM",
        token_provider=get_token_hr,
        builder=lambda token: HRConnector(token=token),
    ),
    2: ConnectorConfig(
        target_system="OPENLDAP",
        token_provider=get_token_lark,
        builder=lambda token: LdapConnector(
            target_ou_dn="ou=People,dc=neuropunk",
            token=token,
            base_url=LARK_ENDPOINT_URL,
        ),
    ),
}


def get_connector_config(connector_id: int) -> ConnectorConfig:
    config = CONNECTOR_REGISTRY.get(connector_id)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Connector with id {connector_id} does not exist",
        )
    return config


async def build_connector(connector_id: int) -> Connector:
    """Resolve config, fetch a fresh token in a worker thread, and instantiate the connector."""
    config = get_connector_config(connector_id)
    token = await asyncio.to_thread(config.token_provider)
    return config.builder(token)