#!/bin/sh
# Monta o banco da demo como na AWS: baseline do BDSD, grants do kit e migrations (pasta migracoes/bdsd).
set -e
for arquivo in /bdsd/*.sql /bdsd/migrations/*.sql; do
  echo "BDSD: $arquivo"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f "$arquivo"
done
