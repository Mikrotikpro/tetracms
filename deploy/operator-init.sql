-- The role of the operator (docs/arch/03, section 1): it creates and renames databases, and works as the role of the site.
-- No superuser. Run by deploy.sh as the owner of the server, every time; psql variables: operator, web, pass.
SELECT format('CREATE ROLE %I LOGIN', :'operator') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'operator') \gexec
ALTER ROLE :"operator" LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOREPLICATION PASSWORD :'pass';
GRANT :"web" TO :"operator";
