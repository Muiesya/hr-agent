def lock_runtime_grants(connection):
    # Different runtime roles still update the same PostgreSQL catalog rows.
    connection.execute("SELECT pg_advisory_xact_lock(hashtext('hr_agent.test.runtime_grants'))")
