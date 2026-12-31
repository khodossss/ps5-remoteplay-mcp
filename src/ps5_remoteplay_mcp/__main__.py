import os
import sys

if log := os.environ.pop("PS5_DAEMON_LOG_FILE", None):
    # Started by WMI without usable handles, see winstart.py. Before the imports: their errors belong there.
    sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", buffering=1)

from .cli import main

main()
