import asyncio
import logging
import os
import re
from typing import Any, Dict, List, Optional, Set
import requests

from database.jml.db import AsyncSession
from database.jml.models.iga_audit import IGAAudit
from database.jml.models.iga_provisioning import IGAProvisioning
from database.jml.models.iga_user import IGAUser
from database.jml.models.enums import EmploymentStatus
from database.jml.models.enums import ProvisioningAction
from database.jml.models.enums import SyncStatus
from database.jml.models.jml_cycle_run import JMLCycleRun
from database.jml.models.iga_department import IGADepartment
from .base import Connector, ProvisionResult, ConnectorStatus, TargetConnector

from schemas.iga.iga import (
    AttributeChange,
    CorrelatedUser,
    CorrelationStatus,
)


logger = logging.getLogger(__name__)


DISABLED_EMPLOYMENT_STATUSES = {
    EmploymentStatus.PENDING,
    EmploymentStatus.SUSPENDED,
    EmploymentStatus.LONG_TERM_ABSENCE,
    EmploymentStatus.TERMINATED,
    EmploymentStatus.RETIRED,
}

TERMINAL_EMPLOYMENT_STATUSES = {
    EmploymentStatus.TERMINATED,
    EmploymentStatus.RETIRED,
}


class LdapConnector(TargetConnector):
    """Target connector that provisions IGAUsers into OpenLDAP via the /directory API."""

    def __init__(
        self,
        target_ou_dn: str,
        token: str,
        base_url: Optional[str] = None,
        directory_prefix: str = "/directory",
        directory_base_dn: Optional[str] = None,
        update_http_method: str = "PATCH",
        timeout: float = 30.0,
    ):
        resolved_base_url = (
            base_url
            or os.environ.get("LDAP_API_BASE_URL")
            or "http://localhost:8000"
        )
        super().__init__(
            target_system="OPENLDAP",
            token=token,
            base_url=resolved_base_url,
            timeout=timeout,
        )
        self.target_ou_dn = target_ou_dn.strip()
        self.directory_prefix = "/" + directory_prefix.strip("/")
        self.directory_base_dn = directory_base_dn.strip() if directory_base_dn else None
        self.update_http_method = update_http_method.strip().upper()


    # -----------------------------------------------------------------------
    # Auth & HTTP Helpers (using requests inside asyncio.to_thread)
    # -----------------------------------------------------------------------

    def _clean_token(self) -> str:
        clean = self.token.strip()
        if clean.lower().startswith("bearer "):
            clean = clean[7:].strip()
        return clean

    def _build_session(self) -> requests.Session:
        clean_token = self._clean_token()
        print("BUILDING SESSION", clean_token)
        session = requests.Session()
        session.headers.update(
            {
                "Authorization": f"Bearer {clean_token}",
                "Accept": "application/json",
            }
        )
        session.cookies.update({"access_token": clean_token})
        return session

    def _endpoint(self, path: str) -> str:
        return f"{self.base_url}{self.directory_prefix}/{path.lstrip('/')}"

    @staticmethod
    def _extract_error(exc: Exception) -> str:
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            return f"HTTP {exc.response.status_code}: {exc.response.text}"
        return str(exc)

    # -----------------------------------------------------------------------
    # DN & UID Helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _normalize_dn(dn: str) -> str:
        return ",".join(part.strip().lower() for part in dn.split(","))

    def _is_in_target_ou(self, user_dn: Optional[str]) -> bool:
        """Return True if user_dn sits directly inside self.target_ou_dn."""
        if not user_dn or "," not in user_dn:
            return True
        _, parent_dn = user_dn.split(",", 1)
        return self._normalize_dn(parent_dn) == self._normalize_dn(self.target_ou_dn)

    @staticmethod
    def _compute_base_uid(first_name: str, last_name: str) -> str:
        first_clean = re.sub(r"[^a-z0-9]", "", first_name.lower())
        last_clean = re.sub(r"[^a-z0-9]", "", last_name.lower())
        base_uid = f"{first_clean[:1]}{last_clean}"
        return base_uid[:64]

    @staticmethod
    def _allocate_unique_uid(base_uid: str, used_uids: Set[str]) -> str:
        candidate = base_uid
        suffix = 2
        while candidate.lower() in used_uids:
            suffix_str = str(suffix)
            trimmed_base = base_uid[: 64 - len(suffix_str)]
            candidate = f"{trimmed_base}{suffix_str}"
            suffix += 1
        used_uids.add(candidate.lower())
        return candidate

    @staticmethod
    def _should_be_enabled(status: EmploymentStatus) -> bool:
        return status not in DISABLED_EMPLOYMENT_STATUSES

    # -----------------------------------------------------------------------
    # Attribute Mapping
    # -----------------------------------------------------------------------

    def map_user(self, iga_user: IGAUser, uid: str) -> Dict[str, Any]:
        """Map an IGAUser to the LDAPUser create schema."""
        cn = f"{iga_user.first_name} {iga_user.last_name}".strip()
        department_name = (
            iga_user.department.name
            if getattr(iga_user, "department", None) is not None
            else None
        )

        return {
            "uid": uid,
            "cn": cn,
            "sn": iga_user.last_name,
            "given_name": iga_user.first_name,
            "mail": iga_user.email,
            "department": department_name,
            "title": iga_user.job_title,
            "employee_number": iga_user.source_id,
            "employee_type": iga_user.employment_type.value,
            "dn": f"uid={uid},{self.target_ou_dn}",
        }

    def _build_update_payload(
        self,
        mapped: Dict[str, Any],
        existing_ldap_user: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return only the LDAPUserUpdate fields whose values differ from LDAP."""
        updatable_fields = (
            "cn",
            "sn",
            "given_name",
            "mail",
            "department",
            "title",
            "employee_number",
            "employee_type",
        )
        updates: Dict[str, Any] = {}
        for field in updatable_fields:
            new_val = mapped.get(field)
            old_val = existing_ldap_user.get(field)
            if new_val != old_val:
                updates[field] = new_val
        return updates

    # -----------------------------------------------------------------------
    # LDAP API Calls
    # -----------------------------------------------------------------------

    async def fetch_users(self, target_dn: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Fetch LDAP users via GET /directory/users.
        When target_dn is None (and directory_base_dn is None), the API defaults
        to LDAP_BASE_DN so users in other OUs are also visible for collision/OU checks.
        """
        url = self._endpoint("users")
        effective_dn = target_dn or self.directory_base_dn
        params = {"target_dn": effective_dn} if effective_dn else None

        def _sync() -> List[Dict[str, Any]]:
            with self._build_session() as session:
                resp = session.get(url, params=params, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()

        return await asyncio.to_thread(_sync)

    async def _create_ldap_user(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = self._endpoint("users")

        def _sync() -> Dict[str, Any]:
            with self._build_session() as session:
                resp = session.post(url, json=payload, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()

        return await asyncio.to_thread(_sync)

    async def _update_ldap_user(self, uid: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        url = self._endpoint(f"users/{uid}")

        def _sync() -> Dict[str, Any]:
            with self._build_session() as session:
                resp = session.request(
                    self.update_http_method,
                    url,
                    json=updates,
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                return resp.json()

        return await asyncio.to_thread(_sync)

    async def _disable_ldap_user(self, uid: str) -> Dict[str, Any]:
        url = self._endpoint(f"users/{uid}/disable")

        def _sync() -> Dict[str, Any]:
            with self._build_session() as session:
                resp = session.post(url, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()

        return await asyncio.to_thread(_sync)

    # -----------------------------------------------------------------------
    # Provisioning Workflow
    # -----------------------------------------------------------------------

    async def provision(
        self,
        users: List[IGAUser],
        jml_db: AsyncSession,
    ) -> List[ProvisionResult]:
        """
        Provision a list of IGAUsers into self.target_ou_dn via the LDAP API
        and record state/audit logs in IGAProvisioning and IGAAudit.
        """
        existing_ldap_users = await self.fetch_users()

        by_employee_number: Dict[str, Dict[str, Any]] = {}
        used_uids: Set[str] = set()

        for ldap_user in existing_ldap_users:
            uid = ldap_user.get("uid")
            if uid:
                used_uids.add(uid.lower())
            emp_num = ldap_user.get("employee_number")
            if emp_num:
                by_employee_number[emp_num] = ldap_user

        results: List[ProvisionResult] = []

        for iga_user in users:
            existing_ldap = by_employee_number.get(iga_user.source_id)
            should_be_enabled = self._should_be_enabled(iga_user.employment_status)
            is_terminal = iga_user.employment_status in TERMINAL_EMPLOYMENT_STATUSES

            # 1. Check if matched user exists in another OU -> skip and log
            if existing_ldap is not None:
                existing_dn = existing_ldap.get("dn")
                if existing_dn and not self._is_in_target_ou(existing_dn):
                    msg = (
                        f"Skipping user source_id={iga_user.source_id} "
                        f"(uid={existing_ldap.get('uid')}): exists in another OU ({existing_dn})"
                    )
                    logger.warning(msg)
                    await IGAAudit.create_one(
                        db=jml_db,
                        entity_type="USER",
                        entity_id=iga_user.user_id,
                        action="PROVISIONING_SKIPPED",
                        description=msg,
                        target_system=self.target_system,
                        details={
                            "existing_dn": existing_dn,
                            "target_ou_dn": self.target_ou_dn,
                        },
                    )
                    results.append(
                        ProvisionResult(
                            user_id=iga_user.user_id,
                            source_id=iga_user.source_id,
                            target_system=self.target_system,
                            action="SKIPPED",
                            uid=existing_ldap.get("uid"),
                            target_id=existing_dn,
                            message=msg,
                        )
                    )
                    continue

            # 2. If user does not exist in LDAP and is already TERMINATED/RETIRED, skip creation
            if existing_ldap is None and is_terminal:
                msg = (
                    f"Skipping creation for terminal user source_id={iga_user.source_id} "
                    f"(status={iga_user.employment_status.value})"
                )
                logger.info(msg)
                prov = await IGAProvisioning.upsert_target_state(
                    db=jml_db,
                    entity_type="USER",
                    entity_id=iga_user.user_id,
                    target_system=self.target_system,
                    source_system=iga_user.source_system,
                    source_id=iga_user.source_id,
                    sync_status=SyncStatus.DEPROVISIONED,
                    pending_action=None,
                )
                await IGAAudit.create_one(
                    db=jml_db,
                    entity_type="USER",
                    entity_id=iga_user.user_id,
                    action="PROVISIONING_SKIPPED",
                    description=msg,
                    target_system=self.target_system,
                )
                results.append(
                    ProvisionResult(
                        user_id=iga_user.user_id,
                        source_id=iga_user.source_id,
                        target_system=self.target_system,
                        action="SKIPPED",
                        message=msg,
                    )
                )
                continue

            # 3. Validate required LDAP fields before calling the API
            if not iga_user.email:
                err_msg = f"Cannot provision source_id={iga_user.source_id}: missing email required by LDAPUser"
                prov = await IGAProvisioning.upsert_target_state(
                    db=jml_db,
                    entity_type="USER",
                    entity_id=iga_user.user_id,
                    target_system=self.target_system,
                    source_system=iga_user.source_system,
                    source_id=iga_user.source_id,
                    sync_status=SyncStatus.PENDING,
                    pending_action=(
                        ProvisioningAction.CREATE
                        if existing_ldap is None
                        else ProvisioningAction.UPDATE
                    ),
                )
                if prov is not None:
                    await IGAProvisioning.mark_failed(jml_db, prov.provisioning_id, err_msg)
                await IGAAudit.create_one(
                    db=jml_db,
                    entity_type="USER",
                    entity_id=iga_user.user_id,
                    action="PROVISIONING_FAILED",
                    description=err_msg,
                    target_system=self.target_system,
                )
                results.append(
                    ProvisionResult(
                        user_id=iga_user.user_id,
                        source_id=iga_user.source_id,
                        target_system=self.target_system,
                        action="FAILED",
                        message=err_msg,
                    )
                )
                continue

            # 4. Determine action and queue/lock IGAProvisioning as IN_PROGRESS
            pending_action = (
                ProvisioningAction.JOINER
                if existing_ldap is None
                else (ProvisioningAction.LEAVER if is_terminal else ProvisioningAction.UPDATE)
            )
            prov = await IGAProvisioning.upsert_target_state(
                db=jml_db,
                entity_type="USER",
                entity_id=iga_user.user_id,
                target_system=self.target_system,
                source_system=iga_user.source_system,
                source_id=iga_user.source_id,
                sync_status=SyncStatus.PENDING,
                pending_action=pending_action,
            )
            if prov is not None:
                await IGAProvisioning.mark_in_progress(jml_db, prov.provisioning_id)

            try:
                if existing_ldap is None:
                    # CREATE PATH
                    base_uid = self._compute_base_uid(iga_user.first_name, iga_user.last_name)
                    uid = self._allocate_unique_uid(base_uid, used_uids)
                    payload = self.map_user(iga_user, uid=uid)

                    created_ldap = await self._create_ldap_user(payload)
                    target_dn = created_ldap.get("dn") or payload["dn"]

                    if not should_be_enabled:
                        await self._disable_ldap_user(uid)

                    if prov is not None:
                        await IGAProvisioning.mark_synced(
                            db=jml_db,
                            provisioning_id=prov.provisioning_id,
                            target_id=target_dn,
                            final_status=SyncStatus.SYNCED,
                        )

                    await IGAAudit.create_one(
                        db=jml_db,
                        entity_type="USER",
                        entity_id=iga_user.user_id,
                        action="PROVISIONING_CREATED",
                        description=(
                            f"Created LDAP user uid='{uid}' in '{self.target_ou_dn}' "
                            f"(enabled={should_be_enabled})"
                        ),
                        target_system=self.target_system,
                        details={"uid": uid, "dn": target_dn, "enabled": should_be_enabled},
                    )
                    results.append(
                        ProvisionResult(
                            user_id=iga_user.user_id,
                            source_id=iga_user.source_id,
                            target_system=self.target_system,
                            action="CREATED",
                            uid=uid,
                            target_id=target_dn,
                            details={"enabled": should_be_enabled},
                        )
                    )
                else:
                    # UPDATE / DISABLE PATH
                    uid = existing_ldap["uid"]
                    mapped = self.map_user(iga_user, uid=uid)
                    updates = self._build_update_payload(mapped, existing_ldap)
                    target_dn = existing_ldap.get("dn") or mapped["dn"]

                    if updates:
                        updated_ldap = await self._update_ldap_user(uid, updates)
                        target_dn = updated_ldap.get("dn") or target_dn

                    if not should_be_enabled:
                        await self._disable_ldap_user(uid)

                    final_status = (
                        SyncStatus.DEPROVISIONED if is_terminal else SyncStatus.SYNCED
                    )
                    if prov is not None:
                        await IGAProvisioning.mark_synced(
                            db=jml_db,
                            provisioning_id=prov.provisioning_id,
                            target_id=target_dn,
                            final_status=final_status,
                        )

                    if updates or not should_be_enabled:
                        action_label = "DISABLED" if is_terminal else "UPDATED"
                        audit_action = (
                            "PROVISIONING_DEPROVISIONED"
                            if is_terminal
                            else "PROVISIONING_UPDATED"
                        )
                        await IGAAudit.create_one(
                            db=jml_db,
                            entity_type="USER",
                            entity_id=iga_user.user_id,
                            action=audit_action,
                            description=(
                                f"Synchronised LDAP user uid='{uid}' "
                                f"(updated_fields={list(updates.keys())}, disabled={not should_be_enabled})"
                            ),
                            target_system=self.target_system,
                            details={
                                "uid": uid,
                                "dn": target_dn,
                                "updated_fields": updates,
                                "disabled": not should_be_enabled,
                            },
                        )
                    else:
                        action_label = "UNCHANGED"

                    results.append(
                        ProvisionResult(
                            user_id=iga_user.user_id,
                            source_id=iga_user.source_id,
                            target_system=self.target_system,
                            action=action_label,
                            uid=uid,
                            target_id=target_dn,
                            details={"updated_fields": updates},
                        )
                    )

            except Exception as exc:
                err_msg = self._extract_error(exc)
                logger.error(
                    "Failed provisioning source_id=%s to %s: %s",
                    iga_user.source_id,
                    self.target_system,
                    err_msg,
                )
                if prov is not None:
                    await IGAProvisioning.mark_failed(jml_db, prov.provisioning_id, err_msg)
                await IGAAudit.create_one(
                    db=jml_db,
                    entity_type="USER",
                    entity_id=iga_user.user_id,
                    action="PROVISIONING_FAILED",
                    description=f"Failed provisioning to {self.target_system}: {err_msg}",
                    target_system=self.target_system,
                )
                results.append(
                    ProvisionResult(
                        user_id=iga_user.user_id,
                        source_id=iga_user.source_id,
                        target_system=self.target_system,
                        action="FAILED",
                        message=err_msg,
                    )
                )

        return results


    async def correlate(
            self,
            users: List[IGAUser],
        ) -> List[CorrelatedUser]:
            """
            Match a list of IGAUsers against LDAP users in the directory and mark each as:
            - UNCORRELATED: no matching employee_number (source_id) found in LDAP
            - ACTIVE: matched in target_ou_dn with matching attributes and enabled state
            - CHANGED: matched in target_ou_dn with attribute and/or enabled differences
            - OTHER_OU: matched in LDAP outside target_ou_dn
            """
            existing_ldap_users = await self.fetch_users()

            by_employee_number: Dict[str, Dict[str, Any]] = {}
            for ldap_user in existing_ldap_users:
                emp_num = ldap_user.get("employee_number")
                if emp_num:
                    by_employee_number[emp_num] = ldap_user

            correlated_results: List[CorrelatedUser] = []

            for iga_user in users:
                full_name = f"{iga_user.first_name} {iga_user.last_name}".strip()
                expected_enabled = self._should_be_enabled(iga_user.employment_status)
                existing_ldap = by_employee_number.get(iga_user.source_id)

                # 1. Not found in LDAP -> UNCORRELATED
                if existing_ldap is None:
                    note = None
                    if iga_user.employment_status in TERMINAL_EMPLOYMENT_STATUSES:
                        note = f"Terminal status ({iga_user.employment_status.value}); not in LDAP"

                    correlated_results.append(
                        CorrelatedUser(
                            iga_user_id=iga_user.user_id,
                            source_id=iga_user.source_id,
                            employee_number=iga_user.employee_number,
                            full_name=full_name,
                            email=iga_user.email,
                            employment_status=iga_user.employment_status,
                            target_system=self.target_system,
                            status=CorrelationStatus.UNCORRELATED,
                            current_enabled=None,
                            expected_enabled=expected_enabled,
                            notes=note,
                        )
                    )
                    continue

                existing_uid = existing_ldap.get("uid")
                existing_dn = existing_ldap.get("dn")
                current_enabled = existing_ldap.get("enabled")

                # 2. Found in LDAP, but under a different OU -> OTHER_OU
                if existing_dn and not self._is_in_target_ou(existing_dn):
                    correlated_results.append(
                        CorrelatedUser(
                            iga_user_id=iga_user.user_id,
                            source_id=iga_user.source_id,
                            employee_number=iga_user.employee_number,
                            full_name=full_name,
                            email=iga_user.email,
                            employment_status=iga_user.employment_status,
                            target_system=self.target_system,
                            status=CorrelationStatus.OTHER_OU,
                            target_uid=existing_uid,
                            target_dn=existing_dn,
                            current_enabled=current_enabled,
                            expected_enabled=expected_enabled,
                            notes=f"Exists in another OU ({existing_dn}); expected '{self.target_ou_dn}'",
                        )
                    )
                    continue

                # 3. Found in target_ou_dn -> compare mapped attributes + enabled state
                mapped = self.map_user(iga_user, uid=existing_uid or "")
                updates = self._build_update_payload(mapped, existing_ldap)

                changed_attributes: Dict[str, AttributeChange] = {
                    field: AttributeChange(
                        old=existing_ldap.get(field),
                        new=new_val,
                    )
                    for field, new_val in updates.items()
                }

                if current_enabled is not None and current_enabled != expected_enabled:
                    changed_attributes["enabled"] = AttributeChange(
                        old=current_enabled,
                        new=expected_enabled,
                    )

                status = (
                    CorrelationStatus.CHANGED
                    if changed_attributes
                    else CorrelationStatus.ACTIVE
                )

                correlated_results.append(
                    CorrelatedUser(
                        iga_user_id=iga_user.user_id,
                        source_id=iga_user.source_id,
                        employee_number=iga_user.employee_number,
                        full_name=full_name,
                        email=iga_user.email,
                        employment_status=iga_user.employment_status,
                        target_system=self.target_system,
                        status=status,
                        target_uid=existing_uid,
                        target_dn=existing_dn,
                        current_enabled=current_enabled,
                        expected_enabled=expected_enabled,
                        changed_attributes=changed_attributes,
                    )
                )

            return correlated_results

    async def get_connector_status(
        self,
        status_path: Optional[str] = None,
    ) -> ConnectorStatus:
        """
        Verify connectivity and auth against the LDAP API using LDAP_API_BASE_URL
        (falling back to self.base_url). Defaults to calling GET /directory/users
        scoped to self.target_ou_dn unless a dedicated status_path (e.g. '/health') is passed.
        """
        resolved_base_url = (
            os.environ.get("LDAP_API_BASE_URL") or self.base_url
        ).rstrip("/")

        if status_path:
            url = f"{resolved_base_url}/{status_path.lstrip('/')}"
            params = None
        else:
            url = f"{resolved_base_url}{self.directory_prefix}/users"
            params = {"target_dn": self.target_ou_dn}

        def _check_sync() -> ConnectorStatus:
            try:
                with self._build_session() as session:
                    response = session.get(
                        url,
                        params=params,
                        timeout=self.timeout,
                    )

                if 200 <= response.status_code < 300:
                    return ConnectorStatus(
                        target_system=self.target_system,
                        connected=True,
                        status_code=response.status_code,
                        message="Connected to LDAP API",
                    )

                return ConnectorStatus(
                    target_system=self.target_system,
                    connected=False,
                    status_code=response.status_code,
                    message=response.text or f"HTTP {response.status_code}",
                )
            except requests.RequestException as exc:
                return ConnectorStatus(
                    target_system=self.target_system,
                    connected=False,
                    status_code=None,
                    message=str(exc),
                )

        return await asyncio.to_thread(_check_sync)