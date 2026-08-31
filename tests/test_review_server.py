from __future__ import annotations

import copy
import json
import os
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = (
    REPO_ROOT
    / "skills"
    / "document-processing"
    / "scan-pdf-to-text-epub"
    / "scripts"
)
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import review_server


_PAGE_ONE_BYTES = b"synthetic-page-one"
_PAGE_TWO_BYTES = b"synthetic-page-two"


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


class FakeReview:
    def __init__(self, page_images: dict[int, Path], secret_path: Path) -> None:
        self.apply_commands: list[dict[str, Any]] = []
        self.undo_calls = 0
        self.export_calls: list[tuple[str, bool, bool]] = []
        self.read_includes: list[tuple[str, ...] | None] = []
        self.can_undo = False
        self._secret_path = secret_path
        self._applied_decision: dict[str, Any] | None = None
        self._views: dict[int, dict[str, Any]] = {
            1: {
                "page": {
                    "number": 1,
                    "width": 600,
                    "height": 800,
                    "image_path": str(secret_path),
                    "text_path": secret_path,
                    "nested": {"source_path": str(secret_path)},
                },
                "visual_candidates": [
                    {"candidate_id": "visual-pending", "page": 1, "kind": "figure"},
                    {"candidate_id": "visual-configured", "page": 1, "kind": "figure"},
                    {"candidate_id": "visual-ignored", "page": 1, "kind": "figure"},
                ],
                "configured_visuals": [
                    {
                        "id": "configured-figure",
                        "candidate_id": "visual-configured",
                        "enabled": True,
                    }
                ],
                "structure_candidates": [
                    {
                        "candidate_id": "structure-pending",
                        "source_pages": [1],
                        "status": "pending",
                    },
                    {
                        "candidate_id": "structure-configured",
                        "source_pages": [1],
                        "status": "configured",
                    },
                ],
                "configured_articles": [],
                "ocr_findings": [{"finding_id": "finding-one", "page": 1}],
                "configured_text_checks": [],
                "global_text_checks": [],
                "configured_forbidden_text": [],
                "decisions": {},
            },
            2: {
                "page": {
                    "number": 2,
                    "width": 600,
                    "height": 800,
                    "image_path": str(page_images[2]),
                },
                "visual_candidates": [],
                "configured_visuals": [
                    {"id": "manual-figure", "page": 2, "enabled": True}
                ],
                "structure_candidates": [
                    {"candidate_id": "structure-ignored", "source_pages": [2]}
                ],
                "configured_articles": [],
                "ocr_findings": [],
                "configured_text_checks": [],
                "global_text_checks": [],
                "configured_forbidden_text": [],
                "decisions": {},
            },
        }

    def read(self, page: int, include: object = None) -> dict[str, Any]:
        if include is None:
            self.read_includes.append(None)
        else:
            self.read_includes.append(tuple(include))
        return copy.deepcopy(self._views[page])

    def apply(self, command: dict[str, Any]) -> dict[str, Any]:
        self.apply_commands.append(copy.deepcopy(command))
        self._applied_decision = {
            "decision": "ignore",
            "reason": "synthetic review",
        }
        self._views[1]["decisions"] = {
            "visuals": {"visual-pending": self._applied_decision}
        }
        self.can_undo = True
        return {
            "decision": "ignore",
            "reason": "synthetic review",
            "nested": {"path": self._secret_path},
        }

    def undo(self) -> dict[str, Any] | None:
        self.undo_calls += 1
        restored = self._applied_decision
        self._applied_decision = None
        self._views[1]["decisions"] = {}
        self.can_undo = False
        if restored is None:
            return None
        return {
            **restored,
            "source_path": str(self._secret_path),
        }

    def replace_candidates(
        self,
        page: int,
        *,
        visuals: list[dict[str, Any]],
        structure: list[dict[str, Any]],
    ) -> None:
        self._views[page]["visual_candidates"] = copy.deepcopy(visuals)
        self._views[page]["structure_candidates"] = copy.deepcopy(structure)

    def export(
        self,
        destination: str,
        *,
        overwrite: bool = False,
        upgrade_v1: bool = False,
    ) -> Path:
        self.export_calls.append((destination, overwrite, upgrade_v1))
        return Path(destination)


class RunningApp:
    def __init__(
        self,
        server: Any,
        thread: threading.Thread,
        review: FakeReview,
        config_path: Path,
        secret_path: Path,
    ) -> None:
        self.server = server
        self.thread = thread
        self.review = review
        self.config_path = config_path
        self.secret_path = secret_path
        self.base_url = f"http://127.0.0.1:{server.server_port}"

    def request(
        self,
        method: str,
        path: str,
        *,
        body: object = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        request_headers = dict(headers or {})
        payload: bytes | None
        if body is None:
            payload = None
        elif isinstance(body, bytes):
            payload = body
        else:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body=payload, headers=request_headers)
        response = connection.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        connection.close()
        return result

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        assert not self.thread.is_alive()


@pytest.fixture
def app(tmp_path: Path) -> RunningApp:
    root = tmp_path / "book"
    root.mkdir()
    image_one = root / "page-one.bin"
    image_two = root / "page-two.bin"
    image_one.write_bytes(_PAGE_ONE_BYTES)
    image_two.write_bytes(_PAGE_TWO_BYTES)
    secret_path = tmp_path / "private-secret.txt"
    secret_path.write_text("must not be returned", encoding="utf-8")

    manifest_path = root / "manifest.json"
    _write_json(
        manifest_path,
        {
            "schema_version": 1,
            "pages": [
                {
                    "page": 2,
                    "image": image_two.name,
                    "pdf_width": 600,
                    "pdf_height": 800,
                },
                {
                    "page": 1,
                    "image": image_one.name,
                    "pdf_width": 600,
                    "pdf_height": 800,
                },
            ],
        },
    )
    config_path = root / "book-config.json"
    _write_json(
        config_path,
        {
            "schema_version": 2,
            "manifest": manifest_path.name,
            "metadata": {"title": "Synthetic Review Book"},
            "ignored_visual_candidates": ["visual-ignored"],
            "ignored_structure_candidates": ["structure-ignored"],
        },
    )

    assets = root / "assets"
    (assets / "nested").mkdir(parents=True)
    (assets / "index.html").write_text("<h1>synthetic ui</h1>", encoding="utf-8")
    (assets / "nested" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (root / "outside.txt").write_text("outside", encoding="utf-8")

    review = FakeReview({1: image_one, 2: image_two}, secret_path)

    def review_factory(
        received_config: Path,
        state_path: Path | None = None,
    ) -> FakeReview:
        assert received_config == config_path.resolve()
        assert state_path is None
        return review

    server = review_server.create_server(
        config_path,
        asset_dir=assets,
        review_factory=review_factory,
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, name="review-server")
    thread.start()
    running = RunningApp(server, thread, review, config_path, secret_path)
    try:
        yield running
    finally:
        running.close()


def _json_body(body: bytes) -> dict[str, Any]:
    return json.loads(body.decode("utf-8"))


def _assert_security_headers(headers: dict[str, str]) -> None:
    lowered = {key.lower(): value for key, value in headers.items()}
    assert lowered["x-content-type-options"] == "nosniff"
    assert lowered["referrer-policy"] == "no-referrer"
    csp = lowered["content-security-policy"]
    assert "connect-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "frame-ancestors 'none'" in csp


def test_session_sorts_pages_and_counts_pending_candidates(app: RunningApp) -> None:
    status, headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body) == {
        "title": "Synthetic Review Book",
        "schema_version": 2,
        "pages": [
            {
                "number": 1,
                "status": "pending",
                "pending_count": 2,
                "candidate_count": 5,
            },
            {
                "number": 2,
                "status": "ignored",
                "pending_count": 0,
                "candidate_count": 1,
            },
        ],
        "totals": {"pages": 2, "pending": 2},
        "can_undo": False,
    }
    assert headers["Cache-Control"] == "no-store"
    _assert_security_headers(headers)
    assert not app.review.apply_commands
    assert app.review.read_includes == [
        ("visuals", "structure"),
        ("visuals", "structure"),
    ]


def test_session_deduplicates_pending_candidates_by_namespace_and_id(
    app: RunningApp,
) -> None:
    app.review.replace_candidates(
        1,
        visuals=[
            {"candidate_id": "shared", "page": 1},
            {"candidate_id": None, "page": 1},
            {"candidate_id": "", "page": 1},
        ],
        structure=[
            {"candidate_id": "shared", "source_pages": [1, 2]},
            {"candidate_id": [], "source_pages": [1]},
        ],
    )
    app.review.replace_candidates(
        2,
        visuals=[
            {"candidate_id": "shared", "page": 2},
            {"candidate_id": None, "page": 2},
        ],
        structure=[
            {"candidate_id": "shared", "source_pages": [1, 2]},
            {"candidate_id": {}, "source_pages": [2]},
        ],
    )

    status, _headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body)["pages"] == [
        {
            "number": 1,
            "status": "pending",
            "pending_count": 5,
            "candidate_count": 5,
        },
        {
            "number": 2,
            "status": "pending",
            "pending_count": 4,
            "candidate_count": 4,
        },
    ]
    assert _json_body(body)["totals"] == {"pages": 2, "pending": 7}

    app.review._views[1]["decisions"] = {
        "visuals": {"shared": {"decision": "accept"}},
        "structure": {"shared": {"decision": "ignore"}},
    }
    app.review._views[2]["decisions"] = {
        "visuals": {"shared": {"decision": "accept"}},
        "structure": {"shared": {"decision": "ignore"}},
    }

    status, _headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body)["pages"] == [
        {
            "number": 1,
            "status": "pending",
            "pending_count": 3,
            "candidate_count": 5,
        },
        {
            "number": 2,
            "status": "pending",
            "pending_count": 2,
            "candidate_count": 4,
        },
    ]
    assert _json_body(body)["totals"] == {"pages": 2, "pending": 5}


def test_page_view_uses_safe_page_dto_and_removes_nested_paths(app: RunningApp) -> None:
    status, headers, body = app.request("GET", "/api/pages/1")

    assert status == 200
    payload = _json_body(body)
    assert payload["page"] == {
        "number": 1,
        "width": 600,
        "height": 800,
        "image_url": "/api/pages/1/image",
    }
    serialized = body.decode("utf-8")
    assert "image_path" not in serialized
    assert "text_path" not in serialized
    assert "source_path" not in serialized
    assert str(app.secret_path) not in serialized
    assert app.review.read_includes == [
        ("visuals", "structure", "ocr", "checks"),
    ]
    assert headers["Cache-Control"] == "no-store"
    _assert_security_headers(headers)


def test_page_image_is_loaded_from_manifest_page_mapping(app: RunningApp) -> None:
    status, headers, body = app.request("GET", "/api/pages/1/image")

    assert status == 200
    assert body == _PAGE_ONE_BYTES
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["Cache-Control"] == "no-store"
    _assert_security_headers(headers)


def test_apply_undo_and_export_forward_public_review_operations(app: RunningApp) -> None:
    command = {
        "type": "visual",
        "candidate_id": "visual-pending",
        "decision": "ignore",
        "reason": "synthetic reason",
    }
    status, _headers, body = app.request("POST", "/api/apply", body=command)
    assert status == 200
    assert _json_body(body)["decision"]["decision"] == "ignore"
    assert app.review.apply_commands == [command]

    status, _headers, body = app.request("GET", "/api/session")
    assert status == 200
    assert _json_body(body)["totals"] == {"pages": 2, "pending": 1}
    assert _json_body(body)["can_undo"] is True

    status, _headers, body = app.request("POST", "/api/undo", body={})
    assert status == 200
    assert _json_body(body) == {"restored": {"decision": "ignore", "reason": "synthetic review"}}
    assert app.review.undo_calls == 1

    destination = str(app.config_path.parent / "exported.json")
    status, _headers, body = app.request(
        "POST",
        "/api/export",
        body={"destination": destination, "overwrite": True, "upgrade_v1": False},
    )
    assert status == 200
    assert _json_body(body) == {"destination": destination}
    assert app.review.export_calls == [(destination, True, False)]


def test_session_page_status_distinguishes_accepted_ignored_and_empty(
    app: RunningApp,
) -> None:
    app.review.replace_candidates(
        1,
        visuals=[
            {"candidate_id": "accepted", "page": 1, "status": "configured"},
            {"candidate_id": "ignored", "page": 1, "status": "ignored"},
        ],
        structure=[],
    )
    status, _headers, body = app.request("GET", "/api/session")
    assert status == 200
    assert _json_body(body)["pages"] == [
        {
            "number": 1,
            "status": "accepted",
            "pending_count": 0,
            "candidate_count": 2,
        },
        {
            "number": 2,
            "status": "ignored",
            "pending_count": 0,
            "candidate_count": 1,
        },
    ]

    app.review.replace_candidates(
        1,
        visuals=[{"candidate_id": "visual-ignored"}],
        structure=[],
    )
    status, _headers, body = app.request("GET", "/api/session")
    assert status == 200
    assert _json_body(body)["pages"][0]["status"] == "ignored"

    app.review.replace_candidates(1, visuals=[], structure=[])
    status, _headers, body = app.request("GET", "/api/session")
    assert status == 200
    assert _json_body(body)["pages"][0]["status"] == "empty"


def test_session_current_visual_accept_overrides_report_and_config_ignore(
    app: RunningApp,
) -> None:
    app.review.replace_candidates(
        1,
        visuals=[
            {
                "candidate_id": "visual-ignored",
                "page": 1,
                "status": "ignored",
            }
        ],
        structure=[],
    )
    app.review._views[1]["decisions"] = {
        "visuals": {"visual-ignored": {"decision": "accept"}}
    }

    status, _headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body)["pages"][0] == {
        "number": 1,
        "status": "accepted",
        "pending_count": 0,
        "candidate_count": 1,
    }


def test_session_current_structure_accept_overrides_report_and_config_ignore(
    app: RunningApp,
) -> None:
    app.review.replace_candidates(
        2,
        visuals=[],
        structure=[
            {
                "candidate_id": "structure-ignored",
                "source_pages": [2],
                "status": "ignored",
            }
        ],
    )
    app.review._views[2]["decisions"] = {
        "structure": {"structure-ignored": {"decision": "accept"}}
    }

    status, _headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body)["pages"][1] == {
        "number": 2,
        "status": "accepted",
        "pending_count": 0,
        "candidate_count": 1,
    }


def test_session_can_undo_is_false_without_review_can_undo_signal(
    app: RunningApp,
) -> None:
    app.review._views[1]["decisions"] = {
        "visuals": {"existing": {"decision": "ignore"}}
    }
    app.review.can_undo = False

    status, _headers, body = app.request("GET", "/api/session")

    assert status == 200
    assert _json_body(body)["can_undo"] is False


def test_embedded_absolute_paths_are_redacted_as_whole_values(
    app: RunningApp,
) -> None:
    app.review._views[1]["evidence"] = (
        f"confirmed near {app.secret_path} and /tmp/another-private-file"
    )

    status, _headers, body = app.request("GET", "/api/pages/1")

    assert status == 200
    payload = _json_body(body)
    assert payload["evidence"] == "[redacted]"
    assert str(app.secret_path) not in body.decode("utf-8")
    assert "/tmp/another-private-file" not in body.decode("utf-8")


def test_session_csp_has_same_origin_connection_and_document_guards(
    app: RunningApp,
) -> None:
    status, headers, _body = app.request("GET", "/api/session")

    assert status == 200
    csp = headers["Content-Security-Policy"]
    assert "connect-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'none'" in csp


@pytest.mark.parametrize(
    ("body", "headers", "expected_status"),
    [
        (b"{}", {"Content-Type": "text/plain"}, 415),
        (b"not-json", {"Content-Type": "application/json"}, 400),
        (b"[]", {"Content-Type": "application/json"}, 400),
        (b"{}", {"Content-Type": "application/json", "Content-Length": "bad"}, 400),
    ],
)
def test_post_rejects_invalid_json_requests(
    app: RunningApp,
    body: bytes,
    headers: dict[str, str],
    expected_status: int,
) -> None:
    status, _response_headers, response_body = app.request(
        "POST", "/api/apply", body=body, headers=headers
    )

    assert status == expected_status
    payload = _json_body(response_body)
    assert set(payload) == {"error"}
    assert set(payload["error"]) == {"code", "message"}
    assert "Traceback" not in response_body.decode("utf-8")


def test_invalid_content_length_returns_json_before_closing_unread_body(
    app: RunningApp,
) -> None:
    body = b"x" * review_server.MAX_BODY_BYTES

    for _ in range(20):
        status, _headers, response_body = app.request(
            "POST",
            "/api/apply",
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": "bad"},
        )

        assert status == 400
        assert _json_body(response_body)["error"]["code"] == "invalid_content_length"


def test_post_rejects_oversized_body(app: RunningApp) -> None:
    body = b"{" + b"\"x\":\"" + b"a" * review_server.MAX_BODY_BYTES + b"\"}"
    status, _headers, response_body = app.request(
        "POST",
        "/api/apply",
        body=body,
        headers={"Content-Type": "application/json"},
    )

    assert status == 413
    assert _json_body(response_body)["error"]["code"] == "body_too_large"


def test_cross_origin_requests_are_rejected_without_cors_headers(app: RunningApp) -> None:
    status, headers, body = app.request(
        "GET",
        "/api/session",
        headers={"Origin": "http://evil.example"},
    )

    assert status == 403
    assert _json_body(body)["error"]["code"] == "origin_not_allowed"
    assert "Access-Control-Allow-Origin" not in headers


def test_current_origin_is_allowed(app: RunningApp) -> None:
    status, _headers, _body = app.request(
        "GET",
        "/api/session",
        headers={"Origin": app.base_url},
    )
    assert status == 200


def test_invalid_host_is_rejected(app: RunningApp) -> None:
    status, _headers, body = app.request(
        "GET",
        "/api/session",
        headers={"Host": "localhost:%d" % app.server.server_port},
    )

    assert status == 400
    assert _json_body(body)["error"]["code"] == "invalid_host"


@pytest.mark.parametrize(
    "path",
    [
        "/missing",
        "/nested/",
        "/../outside.txt",
        "/%2e%2e/outside.txt",
        "/%252e%252e/outside.txt",
        "/api/pages/999",
        "/api/pages/1/unknown",
        "/api/unknown",
    ],
)
def test_unknown_and_traversal_paths_return_uniform_404(
    app: RunningApp,
    path: str,
) -> None:
    status, _headers, body = app.request("GET", path)

    assert status == 404
    payload = _json_body(body)
    assert set(payload) == {"error"}
    assert set(payload["error"]) == {"code", "message"}
    assert str(app.secret_path) not in body.decode("utf-8")


def test_static_symlink_cannot_escape_asset_root(app: RunningApp) -> None:
    link = app.server.context.asset_dir / "outside-link.txt"
    target = app.config_path.parent / "outside.txt"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are unavailable")

    try:
        status, _headers, body = app.request("GET", "/outside-link.txt")
    finally:
        link.unlink(missing_ok=True)

    assert status == 404
    assert b"outside" not in body


def test_options_is_not_a_cors_endpoint(app: RunningApp) -> None:
    status, headers, body = app.request("OPTIONS", "/api/session")

    assert status == 405
    assert _json_body(body)["error"]["code"] == "method_not_allowed"
    assert "Access-Control-Allow-Origin" not in headers


def test_server_shutdown_releases_thread() -> None:
    assert review_server.ReviewHTTPServer.daemon_threads is True
