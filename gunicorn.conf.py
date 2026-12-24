"""
Gunicorn config.
"""

bind = "unix:/uwsgi/books.sock"
# A lookup takes up to 8 seconds and a cover download longer. Others must not wait for it, nor for a worker's restart.
workers = 2
threads = 8
timeout = 60
max_requests = 1000
max_requests_jitter = 200
# Reads the settings from the instance metadata once, not again with every new worker.
preload_app = True
umask = 0o117  # The socket is only for nginx, which runs as the same user.
control_socket_disable = True  # Its default place would be shared by all apps of that user.
forwarder_headers = ""  # Nobody may change the address of a request, because nginx limits logins by address.
loglevel = "info"
