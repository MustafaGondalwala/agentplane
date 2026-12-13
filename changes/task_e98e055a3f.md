kind: fixed
GET tickets/concerns answers an empty list on a project with no database yet, instead of an internal error.
A task id that does not exist shows one error on the dashboard task page, not two.
The dashboard Home line says "project databases ok" when its checks are the project database checks, and "checks ok" for the daemon's own checks.
