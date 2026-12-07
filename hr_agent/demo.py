"""Create a synthetic local HR account and print a short-lived workbench token."""

import os
import uuid

import psycopg

from .auth import TokenCodec


def main():
    codec = TokenCodec(os.environ["HR_AGENT_INTAKE_SIGNING_KEY"].encode())
    subject = "local-demo-" + uuid.uuid4().hex
    with psycopg.connect(os.environ["HR_AGENT_DEMO_ADMIN_DSN"]) as conn:
        org_id = conn.execute(
            "INSERT INTO recruitment.organizations(name) VALUES ('Synthetic demo') RETURNING id",
        ).fetchone()[0]
        user_id = conn.execute(
            "INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id", (subject,),
        ).fetchone()[0]
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (org_id, user_id))
    print("Organization ID:", org_id)
    print("One-hour HR token:", codec.issue(kind="hr", subject=subject, org_id=org_id, ttl=3600))


if __name__ == "__main__":
    main()
