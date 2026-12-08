import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '5050')}"
workers = min(multiprocessing.cpu_count() * 2 + 1, 4)
threads = 2
timeout = 120
keepalive = 5
preload_app = True
accesslog = "-"
errorlog = "-"
loglevel = "info"
