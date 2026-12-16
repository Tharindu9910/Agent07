"""One Firestore client per process. Tests replace client() with an in-memory fake."""
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def client():
    from google.cloud import firestore

    return firestore.Client(
        project=os.getenv("GCP_PROJECT"),
        database=os.getenv("FIRESTORE_DATABASE", "(default)"),
    )
