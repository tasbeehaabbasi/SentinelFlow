
from locust import HttpUser, between, task


class SentinelFlowSmokeUser(HttpUser):
    """
    Initial low-load smoke test.
    All workload traffic passes through the SentinelFlow Gateway.
    """

    wait_time = between(1, 2)

    def validate_response(self, response, expected_service, expected_route):
        if response.status_code != 200:
            response.failure(
                f"Expected HTTP 200, received {response.status_code}; "
                f"body={response.text[:500]}"
            )
            return

            try:
                data = response.json()
            except ValueError:
                response.failure("Response was not valid JSON")
                return

            required_fields = [
                "serviceKey",
                "route",
                "status",
                "durationMs",
                "degraded",
                "saturated",
                "requestId",
            ]

            missing = [field for field in required_fields if field not in data]

            if missing:
                response.failure(f"Missing response fields: {missing}")
                return

            if data["serviceKey"] != expected_service:
                response.failure("Unexpected serviceKey")
                return

            if data["route"] != expected_route:
                response.failure("Unexpected downstream route")
                return

            if data["status"] != "ok":
                response.failure("Service did not return status=ok")
                return

            request_id = data["requestId"]
            response_header_id = response.headers.get("X-Request-ID")

            if not request_id or request_id != response_header_id:
                response.failure("Request ID header/body mismatch")
                return

    @task(1)
    def identity_verify(self):
        with self.client.post(
            "/gateway/identity/verify",
            json={"token": "locust-smoke"},
            name="POST identity/verify",
            catch_response=True,
        ) as response:
            self.validate_response(response, "identity", "/verify")

    @task(1)
    def core_process(self):
        with self.client.post(
            "/gateway/core_api/process",
            json={"operation": "locust-smoke"},
            name="POST core_api/process",
            catch_response=True,
        ) as response:
            self.validate_response(response, "core_api", "/process")

    @task(1)
    def core_items(self):
        with self.client.get(
            "/gateway/core_api/items",
            name="GET core_api/items",
            catch_response=True,
        ) as response:
            self.validate_response(response, "core_api", "/items")

    @task(1)
    def query_search(self):
        with self.client.get(
            "/gateway/query/search",
            params={"q": "sentinel", "limit": 10},
            name="GET query/search",
            catch_response=True,
        ) as response:
            self.validate_response(response, "query", "/search")

    @task(1)
    def worker_jobs(self):
        with self.client.post(
            "/gateway/worker/jobs",
            json={},
            name="POST worker/jobs",
            catch_response=True,
        ) as response:
            self.validate_response(response, "worker", "/jobs")

    @task(1)
    def heavy_compute(self):
        with self.client.post(
            "/gateway/heavy_compute/compute",
            json={"iterations": 5},
            name="POST heavy_compute/compute",
            catch_response=True,
        ) as response:
            self.validate_response(response, "heavy_compute", "/compute")
