import os

__version__ = "1.0.0"
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")  # each thread reserves memory up front, and nothing here needs twelve
