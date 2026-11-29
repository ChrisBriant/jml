import requests
import os
import dotenv
import asyncio
from typing import Any, Dict, List, Optional

dotenv_file = ".env"
if os.path.isfile(dotenv_file):
    dotenv.load_dotenv(dotenv_file)

HR_ENDPOINT_URL = os.environ.get("HR_ENDPOINT_URL")
LDAP_ENDPOINT_URL = os.environ.get("LDAP_ENDPOINT_URL")

async def fetch_all_hr_employees(
    bearer_token: str,
    base_url: Optional[str] = None,
    page_size: int = 10,
    employment_status: Optional[str] = None,
    employment_type: Optional[str] = None,
    department_id: Optional[str] = None,
    manager_id: Optional[str] = None,
    search: Optional[str] = None,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """
    Fetch and depaginate all employees from GET /hr/employees using requests
    inside an async context via asyncio.to_thread.

    Returns:
        {"total": <int>, "items": [<employee_dict>, ...]}
    """
    resolved_base_url = (
        base_url
        or HR_ENDPOINT_URL
        or "http://localhost:8000"
    )
    url = f"{resolved_base_url.rstrip('/')}/hr/employees"

    clean_token = bearer_token.strip()
    if clean_token.lower().startswith("bearer "):
        clean_token = clean_token[7:].strip()

    headers = {
        "Authorization": f"Bearer {clean_token}",
        "Accept": "application/json",
    }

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

    def _fetch_sync() -> Dict[str, Any]:
        all_employees: List[Dict[str, Any]] = []
        page = 1

        with requests.Session() as session:
            session.headers.update(headers)

            while True:
                params = {**base_params, "page": page}
                response = session.get(url, params=params, timeout=timeout)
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

        return {
            "total": len(all_employees),
            "items": all_employees,
        }

    return await asyncio.to_thread(_fetch_sync)



async def fetch_ldap_users_by_ou(
    target_dn: str,
    token: Optional[str] = None,
    base_url: Optional[str] = None,
    timeout: float = 30.0,
) -> List[Dict[str, Any]]:
    """Fetch LDAP users under a given OU DN from GET /directory/users."""
    resolved_base_url = (
        base_url
        or LDAP_ENDPOINT_URL
        or "http://localhost:8000"
    )
    url = f"{resolved_base_url.rstrip('/')}/directory/users"
    print("URL", url)

    headers: Dict[str, str] = {"Accept": "application/json"}
    cookies: Dict[str, str] = {}


    if token:
        clean_token = token.strip()
        if clean_token.lower().startswith("bearer "):
            clean_token = clean_token[7:].strip()

        headers["Authorization"] = f"Bearer {clean_token}"
        cookies["access_token"] = clean_token

    def _fetch_sync() -> List[Dict[str, Any]]:
        response = requests.get(
            url,
            headers=headers,
            cookies=cookies or None,
            params={"target_dn": target_dn},
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()

    return await asyncio.to_thread(_fetch_sync)