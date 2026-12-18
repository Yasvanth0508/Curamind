"""CuraMind source package."""

import os

# OpenBLAS can fail to allocate memory at NumPy import when it starts many threads
# (observed on the development PC). Default to one thread; an explicit value wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
