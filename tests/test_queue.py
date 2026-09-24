import json
import threading
import time

from Backend.benchmark_queue import BenchmarkQueueClient


def test_queue_round_trip(tmp_path) -> None:
    inbox = tmp_path / "inbox"
    results = tmp_path / "results"
    inbox.mkdir()
    results.mkdir()

    captured = {}

    def fake_runner() -> None:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            requests = list(inbox.glob("*.json"))
            if requests:
                request = requests[0]
                payload = json.loads(request.read_text(encoding="utf-8"))
                captured.update(payload)
                result_path = results / f"{payload['job_id']}.json"
                result_path.write_text(
                    json.dumps({"success": True, "results": []}), encoding="utf-8"
                )
                return
            time.sleep(0.01)

    thread = threading.Thread(target=fake_runner)
    thread.start()
    result = BenchmarkQueueClient(tmp_path, timeout_seconds=5).run(
        "a", "b", verification_matrix={"inputs": []}
    )
    thread.join(timeout=5)

    assert result["success"] is True
    assert captured["verification_matrix"] == {"inputs": []}
    assert not list(inbox.iterdir())
    assert not list(results.iterdir())

