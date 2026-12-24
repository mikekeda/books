"""Gunicorn config for dev/https.sh only."""

bind = "0.0.0.0:8443"
certfile = ".certs/server.crt"
keyfile = ".certs/server.key"
threads = 4
timeout = 60
reload = True
