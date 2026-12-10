"""Create a synthetic local HR account and print a short-lived workbench token."""

import argparse
import os
import uuid

import psycopg

from .auth import TokenCodec


def main(*, with_mail_account=False):
    codec = TokenCodec(os.environ["HR_AGENT_INTAKE_SIGNING_KEY"].encode())
    subject = "local-demo-" + uuid.uuid4().hex
    account_id = None
    with psycopg.connect(os.environ["HR_AGENT_DEMO_ADMIN_DSN"]) as conn:
        org_id = conn.execute(
            "INSERT INTO recruitment.organizations(name) VALUES ('Synthetic demo') RETURNING id",
        ).fetchone()[0]
        user_id = conn.execute(
            "INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id", (subject,),
        ).fetchone()[0]
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (org_id, user_id))
        if with_mail_account:
            account_id = conn.execute(
                "INSERT INTO recruitment.communication_accounts (org_id, provider, external_key, credential_ref) "
                "VALUES (%s, 'demo', %s, 'vault://synthetic-demo') RETURNING id",
                (org_id, f"{subject}@example.invalid"),
            ).fetchone()[0]
    print("Organization ID:", org_id)
    print("One-hour HR token:", codec.issue(kind="hr", subject=subject, org_id=org_id, ttl=3600))
    if account_id is not None:
        print("Mail account ID:", account_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-mail-account", action="store_true", help="create a synthetic mail account")
    main(with_mail_account=parser.parse_args().with_mail_account)
