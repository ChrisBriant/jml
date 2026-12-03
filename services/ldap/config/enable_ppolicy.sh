#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

MODULE_LDIF="${SCRIPT_DIR}/load_ppolicy_module.ldif"
POLICY_LDIF="${SCRIPT_DIR}/default_policy.ldif"
OVERLAY_LDIF="${SCRIPT_DIR}/enable_ppolicy_overlay.ldif"

LDAP_URI="${LDAP_URI:-ldap://localhost}"
LDAP_ADMIN_DN="${LDAP_ADMIN_DN:-cn=admin,dc=neuropunk}"
LDAP_DB_DN="${LDAP_DB_DN:-olcDatabase={1}mdb,cn=config}"
DEFAULT_POLICY_DN="${DEFAULT_POLICY_DN:-cn=default,ou=Policies,dc=neuropunk}"

# Use sudo only if not already running as root
SUDO=""
if [[ "${EUID}" -ne 0 ]]; then
    SUDO="sudo"
fi

# Verify all required LDIF files exist
for file in "${MODULE_LDIF}" "${POLICY_LDIF}" "${OVERLAY_LDIF}"; do
    if [[ ! -f "${file}" ]]; then
        echo "ERROR: Missing LDIF file: ${file}" >&2
        exit 1
    fi
done

# Prompt once for admin password (or read from LDAP_ADMIN_PASSWORD env var)
if [[ -z "${LDAP_ADMIN_PASSWORD:-}" ]]; then
    read -r -s -p "Enter password for ${LDAP_ADMIN_DN}: " LDAP_ADMIN_PASSWORD
    echo
fi

PW_FILE="$(mktemp)"
chmod 600 "${PW_FILE}"
trap 'rm -f "${PW_FILE}"' EXIT
printf '%s' "${LDAP_ADMIN_PASSWORD}" > "${PW_FILE}"

echo "1/4 Checking ppolicy module..."
if ${SUDO} ldapsearch -Q -LLL -Y EXTERNAL -H ldapi:/// -b cn=config "(olcModuleLoad=*ppolicy*)" dn | grep -q "^dn:"; then
    echo "    ppolicy module already loaded — skipping."
else
    ${SUDO} ldapmodify -Y EXTERNAL -H ldapi:/// -f "${MODULE_LDIF}"
    echo "    ppolicy module loaded."
fi

echo "2/4 Checking default password policy (${DEFAULT_POLICY_DN})..."
if ldapsearch -x -LLL -H "${LDAP_URI}" -s base -b "${DEFAULT_POLICY_DN}" -D "${LDAP_ADMIN_DN}" -y "${PW_FILE}" dn >/dev/null 2>&1; then
    echo "    Default password policy already exists — skipping."
else
    ldapadd -x -H "${LDAP_URI}" -D "${LDAP_ADMIN_DN}" -y "${PW_FILE}" -f "${POLICY_LDIF}"
    echo "    Default password policy created."
fi

echo "3/4 Checking ppolicy overlay on ${LDAP_DB_DN}..."
if ${SUDO} ldapsearch -Q -LLL -Y EXTERNAL -H ldapi:/// -b "${LDAP_DB_DN}" "(objectClass=olcPPolicyConfig)" dn | grep -q "^dn:"; then
    echo "    ppolicy overlay already enabled — skipping."
else
    ${SUDO} ldapadd -Y EXTERNAL -H ldapi:/// -f "${OVERLAY_LDIF}"
    echo "    ppolicy overlay enabled."
fi

echo "4/4 Verifying pwdAccountLockedTime in cn=Subschema..."
if ldapsearch -x -LLL -H "${LDAP_URI}" -s base -b "cn=Subschema" attributeTypes | grep -qi "pwdAccountLockedTime"; then
    echo "    Verified: pwdAccountLockedTime is active in cn=Subschema."
else
    echo "ERROR: pwdAccountLockedTime was not found in cn=Subschema." >&2
    exit 1
fi

echo "OpenLDAP ppolicy setup complete."