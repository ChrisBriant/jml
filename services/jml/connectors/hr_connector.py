import asyncio
import os
from typing import Any, Dict, List, Optional
import requests

from .base import Connector, ConnectorStatus


class HRConnector(Connector):
    """Source-of-truth connector for reading employees and health status from the HR API."""

    def __init__(
        self,
        token: str,
        base_url: Optional[str] = None,
        hr_prefix: str = "/hr",
        timeout: float = 30.0,
    ):
        resolved_base_url = (
            base_url
            or os.environ.get("HR_API_BASE_URL")
            or "http://localhost:8000"
        )
        super().__init__(
            target_system="HR_SYSTEM",
            token=token,
            base_url=resolved_base_url,
            timeout=timeout,
        )
        self.hr_prefix = "/" + hr_prefix.strip("/")

    def _clean_token(self) -> str:
        clean = self.token.strip()
        if clean.lower().startswith("bearer "):
            clean = clean[7:].strip()
        return clean

    def _build_session(self) -> requests.Session:
        clean_token = self._clean_token()
        session = requests.Session()
        session.headers.update(
            {
                "Authorization": f"Bearer {clean_token}",
                "Accept": "application/json",
            }
        )
        session.cookies.update({"hr_access_token": clean_token})
        return session

    def _endpoint(self, path: str) -> str:
        return f"{self.base_url}{self.hr_prefix}/{path.lstrip('/')}"

    async def fetch_users(
        self,
        page_size: int = 200,
        employment_status: Optional[str] = None,
        employment_type: Optional[str] = None,
        department_id: Optional[str] = None,
        manager_id: Optional[str] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fetch and depaginate all employees from GET /hr/employees,
        returning a flat list of employee dicts ready for sync_hr_employees_and_report.
        """
        url = self._endpoint("employees")
        resolved_page_size = max(1, min(page_size, 200))

        base_params: Dict[str, Any] = {"page_size": resolved_page_size}
        if employment_status is not None:
            base_params["employment_status"] = employment_status
        if employment_type is not None:
            base_params["employment_type"] = employment_type
        if department_id is not None:
            base_params["department_id"] = department_id
        if manager_id is not None:
            base_params["manager_id"] = manager_id
        if search is not None:
            base_params["search"] = search

        def _fetch_sync() -> List[Dict[str, Any]]:
            all_employees: List[Dict[str, Any]] = []
            page = 1

            with self._build_session() as session:
                while True:
                    params = {**base_params, "page": page}
                    response = session.get(url, params=params, timeout=self.timeout)
                    response.raise_for_status()

                    payload = response.json()
                    items = payload.get("items", [])
                    total = payload.get("total", 0)

                    if not items:
                        break

                    all_employees.extend(items)

                    if len(all_employees) >= total or len(items) < resolved_page_size:
                        break

                    page += 1

            return all_employees

        return await asyncio.to_thread(_fetch_sync)

    async def get_connector_status(
        self,
        status_path: Optional[str] = None,
    ) -> ConnectorStatus:
        """
        Verify connectivity, HR JWT auth, and HR DB access using HR_API_BASE_URL
        (falling back to self.base_url). Uses GET /hr/employees?page=1&page_size=1
        unless a custom status_path is provided.
        """
        resolved_base_url = (
            os.environ.get("HR_API_BASE_URL") or self.base_url
        ).rstrip("/")

        if status_path:
            url = f"{resolved_base_url}/{status_path.lstrip('/')}"
            params = None
        else:
            url = f"{resolved_base_url}{self.hr_prefix}/employees"
            params = {"page": 1, "page_size": 1}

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
                        message="Connected to HR API",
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