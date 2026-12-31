"""The web wizard of a new install. It runs only as a server of its own (config/setup_settings.py), never inside the site: it has no
access to Docker, and what the host must change it leaves in a file for install.sh. It is closed once an administrator exists."""
