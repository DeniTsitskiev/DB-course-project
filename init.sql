\set ON_ERROR_STOP on
\getenv owner_password OWNER_PASSWORD
\getenv app_password DELIVERY_APP_DB_PASSWORD
BEGIN;
CREATE ROLE delivery_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE delivery_app LOGIN PASSWORD :'app_password';
ALTER DATABASE delivery OWNER TO delivery_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SET ROLE delivery_owner;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
\i /schema.sql
COMMIT;
