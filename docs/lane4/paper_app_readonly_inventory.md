# Application-role read-only inventory

This procedure records the current `swingtrade_receipt_dev` schema and
privilege facts. It does not migrate, grant, admit a PAPER row, or submit
an order. It is not `OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`.

## Target

- Host `127.0.0.1`
- Port `5433`
- Database `swingtrade_receipt_dev`
- Role `swingtrade_app`
- System identifier `7707684291752896980`

Port `5432`, `postgresql-x64-16` data, and a `swingtrade_app` login to
`swingtrade_receipt_test` are refused. Isolation is checked with
`has_database_privilege` from the application database session.

## Authorization

The procedure refuses unless
`SWINGTRADE_PAPER_APP_INVENTORY_GRANT` equals
`LANE4_PAPER_APP_INVENTORY_20261221`. That grant is not issued by this
file.

## Entry command

Do not run this until the Operator authorizes the inventory sitting.

```powershell
$env:SWINGTRADE_PAPER_APP_INVENTORY_GRANT = "LANE4_PAPER_APP_INVENTORY_20261221"
C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe D:\SwingTrade\lane4-paper-runtime-ready\tests\integration\paper_app_readonly_inventory.py
```

The password is read with `getpass`. Up to three attempts are allowed
after an explicit authentication rejection. A rejected password is not a
synthetic certification attempt.

## Result

The secret-free record is written to
`D:\SwingTrade\stage-f-session\paper-app-inventory\inventory-result.txt`.
The dedicated service is restored to Stopped/Manual. The protected
service is left unchanged.
