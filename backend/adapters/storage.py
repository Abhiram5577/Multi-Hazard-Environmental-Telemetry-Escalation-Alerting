from pathlib import Path
from backend.config import DATASET_DIR, REPORTS_DIR

class LocalStorage:
    def save_dataset(self, name, content):
        path = (DATASET_DIR / Path(name).name).resolve()
        path.write_bytes(content)
        return path
    def save_report(self, name, content):
        path = REPORTS_DIR / Path(name).name
        path.write_bytes(content)
        return path

storage = LocalStorage()  # Replaceable by an S3 adapter later.
