# Attended bootstrap role-capability evidence

- Recorded: 2026-12-20
- Access date: 2026-12-20
- Status: source evidence only. This note is not a PostgreSQL connection,
  grant change, or sitting authorization.
- Real development cluster: `NOT_RUN`

This assignment did not connect to `127.0.0.1:5433` or any other
PostgreSQL instance. Role capability is therefore established from
first-party PostgreSQL 16 documentation and existing repository policy,
not from a live `pg_control_system()` result.

## First-party sources

1. Title: PostgreSQL 16 Documentation, 9.26 System Information Functions
   and Operators, 9.26.10 Control Data Functions
   Canonical URL: https://www.postgresql.org/docs/16/functions-info.html
   Access date: 2026-12-20
   Claim supported: `pg_control_system()` returns cluster-wide control
   file state, including `system_identifier` as `bigint`. The page does
   not list a role-specific `EXECUTE` grant for that function.

2. Title: PostgreSQL 16 Documentation, 5.7 Privileges
   Canonical URL: https://www.postgresql.org/docs/16/ddl-priv.html
   Access date: 2026-12-20
   Claim supported: the default privilege granted to `PUBLIC` for
   functions and procedures is `EXECUTE`. The object owner can `REVOKE`
   both default and expressly granted privileges. Table 5.2 lists default
   `PUBLIC` privileges for `FUNCTION` or `PROCEDURE` as `X`.

3. Title: PostgreSQL 16 Documentation, GRANT
   Canonical URL: https://www.postgresql.org/docs/16/sql-grant.html
   Access date: 2026-12-20
   Claim supported: `PUBLIC` includes every role. A role holds the sum of
   privileges granted directly to it, privileges of roles it belongs to,
   and privileges granted to `PUBLIC`. Superusers can access objects
   regardless of object privilege settings.

4. Title: PostgreSQL 16 Documentation, 9.26 System Information Functions
   Canonical URL: https://www.postgresql.org/docs/16/functions-info.html
   Access date: 2026-12-20
   Claim supported: `has_function_privilege(..., 'EXECUTE')` reports
   whether a user has `EXECUTE` on a function.

## Existing repository policy

`docs/CURRENT_STATE.md` records that `pg_control_system()` is not assumed
to be available to `swingtrade_migrator`. If same-connection identity
proof cannot be obtained, the guard fails closed. Host `pg_controldata`
does not prove which cluster a connection reached. This path does not
grant `pg_monitor`, superuser, server-file access, or function `EXECUTE`.

`docs/lane4/item29_stage_e_evidence_matrix.md` records the same stop
rule: if `pg_control_system()` is denied to the migrator, stop. Do not
use the bootstrap role and do not infer identity from the port.

## Attended verification approach

Each of `swingtrade_cluster_admin`, `swingtrade_migrator`, and
`swingtrade_app` must prove cluster identity on its own connection:

1. `current_user`, `current_database()`, `inet_server_addr()`, and
   `inet_server_port()`
2. `has_function_privilege(current_user, 'pg_catalog.pg_control_system()', 'EXECUTE')`
3. `SELECT system_identifier FROM pg_control_system()` only when step 2
   is true

If step 2 is false or the identifier query cannot run, the result is
`SYSTEM_IDENTIFIER_UNAVAILABLE`. The implementation does not broaden
`swingtrade_app` grants, does not grant `EXECUTE`, and does not infer
the system identifier from an environment variable or connection URL.

Default PostgreSQL 16 `PUBLIC EXECUTE` makes the query expected to
succeed for all three roles on an unmodified cluster. That expectation
is not treated as proof. The sitting still fails closed if the live
privilege check fails.

## Unverified live facts

- Whether this development cluster still has default `PUBLIC EXECUTE` on
  `pg_control_system()`: `NOT_RUN`
- Whether any of the three roles can currently connect: `NOT_RUN`
