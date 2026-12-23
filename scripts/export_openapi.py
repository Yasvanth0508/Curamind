"""Print the FastAPI OpenAPI schema as JSON (used by web/tools/gen-api.mjs)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.api.main import create_app
from src.api.settings import ApiSettings


class _NoEngine:
    def readiness(self):
        return {}

    def search(self, *args):
        return {}


if __name__ == '__main__':
    app = create_app(service=_NoEngine(), settings=ApiSettings(env_file=None, enable_dev_search=False))
    print(json.dumps(app.openapi(), indent=2, sort_keys=True))
