from services.ldap.ldap import LDAPService
import os, dotenv

dotenv_file = ".env"
if os.path.isfile(dotenv_file):
    dotenv.load_dotenv(dotenv_file)

JML_LARK_PASSWORD = os.environ.get("JML_LARK_PASSWORD")

def main():
    ldap_service = LDAPService()
    #ldap_service.reset_password("alovelace","LowBattery64=")
    # ldap_service.reset_password("jsmith","StrongArm12?")
    # ldap_service.reset_password("duser","UpL82N!ght")
    ldap_service.reset_password("jml",JML_LARK_PASSWORD)


    # auth_response = ldap_service.authenticate_user("alovelace","LowBattery64=")
    # print("AUTH RESPONSE CORRECT PW", auth_response)
    # auth_response = ldap_service.authenticate_user("alovelace","NotAPassword64=")
    # print("AUTH RESPONSE WRONG PW", auth_response)


if __name__ == "__main__":
    main()

