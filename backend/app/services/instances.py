"""Named app instances for `uvicorn app.services.instances:<key>_app`."""
from .factory import create_service_app
from .profiles import load_all_service_profiles

_PROFILES = load_all_service_profiles()

identity_app = create_service_app(_PROFILES["identity"])
core_api_app = create_service_app(_PROFILES["core_api"])
query_app = create_service_app(_PROFILES["query"])
worker_app = create_service_app(_PROFILES["worker"])
heavy_compute_app = create_service_app(_PROFILES["heavy_compute"])

APPS = {
    "identity": identity_app,
    "core_api": core_api_app,
    "query": query_app,
    "worker": worker_app,
    "heavy_compute": heavy_compute_app,
}