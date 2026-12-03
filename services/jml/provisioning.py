import asyncio
import json
import os
import dotenv
from services.ldap.ldap import LDAPService
from database.jml.models.iga_user import IGAUser
from services.jml.connections import fetch_all_hr_employees, fetch_ldap_users_by_ou
from services.jml.auth import get_token_hr,get_token_lark
from database.jml.models.iga_user import IGAUser
from database.jml.db import SessionLocal
from .connectors.ldap_connector import LdapConnector

dotenv_file = ".env"
if os.path.isfile(dotenv_file):
    dotenv.load_dotenv(dotenv_file)

HR_ENDPOINT_URL = os.environ.get("HR_ENDPOINT_URL")
DIRECTORY_BASE_URL = os.environ.get("LARK_ENDPOINT_URL")



async def main():
    token_hr = get_token_hr()
    token_lark = get_token_lark()
    print("LARK TOKEN", token_lark)

    #Get the users from the target system
    # ldap_service = LDAPService()
    # target_system_users = ldap_service.get_users(
    #     search_base="ou=People,dc=neuropunk"
    # )
    target_system_users = await fetch_ldap_users_by_ou("ou=People,dc=neuropunk",token_lark)
    print("Target System Users",json.dumps(target_system_users[0],indent=4))


    #Get the onboarded users
    async with SessionLocal() as session:
        all_onboarded = await IGAUser.get_all(session)
        print("ONBOARDED USERS", all_onboarded[0].__dict__)
        print("ONBOARDED USER DEPARTMENT", all_onboarded[0].department.__dict__)
        ldap_connector = LdapConnector("ou=People,dc=neuropunk",token_lark,DIRECTORY_BASE_URL)
        provision_response = await ldap_connector.provision(all_onboarded,session)
        print("Provision response", provision_response)


if __name__ == "__main__":
    asyncio.run(main())