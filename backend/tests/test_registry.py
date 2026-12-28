"""Tests for Contract Registry persistence, upload API, null dates, and supersession."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_upload_registry_lifecycle_and_null_dates(
    client: TestClient, sample_contract_pdf: bytes
) -> None:
    res = client.post(
        "/api/registry/upload",
        files={"file": ("mitc_v1.pdf", sample_contract_pdf, "application/pdf")},
        data={
            "issuer": "Sample Test Bank",
            "product_name": "Sample Test Card",
            "document_kind": "mitc",
        },
    )
    assert res.status_code == 200
    body = res.json()
    doc1 = body["document"]
    assert doc1["provenance"] == "user_upload_public"
    assert doc1["acquisition_method"] == "user_upload"
    assert doc1["page_count"] == 2
    assert len(doc1["document_sha256"]) == 64
    # Must NEVER invent effective/publication dates
    assert doc1["effective_from"] is None
    assert doc1["effective_until"] is None
    assert doc1["publication_date"] is None

    # Fetch rendered PNG page image
    img_res = client.get(f"/api/registry/documents/{doc1['document_id']}/pages/1/image")
    assert img_res.status_code == 200
    assert img_res.headers["content-type"] == "image/png"
    assert img_res.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Upload revision PDF superseding doc1
    res2 = client.post(
        "/api/registry/upload",
        files={"file": ("mitc_v2_rev.pdf", sample_contract_pdf, "application/pdf")},
        data={
            "issuer": "Sample Test Bank",
            "product_name": "Sample Test Card",
            "document_kind": "revision_notice",
            "supersedes_document_id": doc1["document_id"],
        },
    )
    assert res2.status_code == 200
    doc2 = res2.json()["document"]
    assert any(r["relation_type"] == "supersedes" and r["target_document_id"] == doc1["document_id"] for r in doc2["relationships"])

    old_refreshed = client.get(f"/api/registry/documents/{doc1['document_id']}").json()
    assert any(r["relation_type"] == "superseded_by" and r["target_document_id"] == doc2["document_id"] for r in old_refreshed["relationships"])


def test_upload_rejects_malicious_and_non_pdf(client: TestClient) -> None:
    bad = client.post(
        "/api/registry/upload",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
        data={"issuer": "Sample", "product_name": "Card"},
    )
    assert bad.status_code == 422

    bad_js = client.post(
        "/api/registry/upload",
        files={"file": ("evil.pdf", b"%PDF-1.7\n/JavaScript (alert(1))", "application/pdf")},
        data={"issuer": "Sample", "product_name": "Card"},
    )
    assert bad_js.status_code == 422
