# Deployment

The service runs in one container. Roll back by deploying the previous image tag.

## Environment variables

`RENTAL_DB` points at the database file. `RENTAL_PORT` defaults to 8080.

## Health check

The load balancer calls `/healthz` every ten seconds.
