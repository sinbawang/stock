from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

module_spec = importlib.util.spec_from_file_location(
    "upload_miniapp_publish_bundle",
    SCRIPTS / "upload_miniapp_publish_bundle.py",
)
assert module_spec and module_spec.loader
module = importlib.util.module_from_spec(module_spec)
sys.modules[module_spec.name] = module
module_spec.loader.exec_module(module)


def test_file_should_always_upload_matches_entry_points() -> None:
    assert module.file_should_always_upload("index.json") is True
    assert module.file_should_always_upload("groups/portfolio.json") is True
    assert module.file_should_always_upload("quotes.json") is True
    # base.json 是盘中基本不变的基本面快照，改走 manifest 哈希跳过；EOD 用 --force-upload 兜底。
    assert module.file_should_always_upload("stocks/00700/base.json") is False
    assert module.file_should_always_upload("stocks/00700/detail.json") is True
    assert module.file_should_always_upload("stocks/00700/summary.json") is True
    # 图表数据 JSON 必须每次上传（云端与 manifest 易漂移，否则图表长期不更新）。
    assert module.file_should_always_upload("stocks/00700/charts/30m.json") is True
    assert module.file_should_always_upload("stocks/00700/charts/1m.json") is True
    # 图表图片资产（svg/png/jpg）仍走增量哈希跳过，不进 always-upload。
    assert module.file_should_always_upload("stocks/00700/charts/30m.svg") is False


def test_plan_uploads_always_reuploads_chart_json_even_when_hash_unchanged(tmp_path: Path) -> None:
    """RS/上传闸门：charts/*.json 命中 always-upload，即使 sha256 与上次 manifest 相同也重新上传。"""
    chart_path = tmp_path / "stocks" / "00700" / "charts"
    chart_path.mkdir(parents=True, exist_ok=True)
    chart_file = chart_path / "1m.json"
    chart_file.write_text('{"bars": [1, 2, 3]}', encoding="utf-8")

    files = module.iter_local_files(tmp_path, "miniapp-publish/latest")
    chart_sha = next(item.sha256 for item in files if item.relative_path == "stocks/00700/charts/1m.json")
    previous_manifest = {
        "env_id": "env-1",
        "region": "ap-guangzhou",
        "cloud_prefix": "miniapp-publish/latest",
        "files": [
            {
                "relative_path": "stocks/00700/charts/1m.json",
                "cloud_path": "miniapp-publish/latest/stocks/00700/charts/1m.json",
                "file_id": "cloud://chart-json",
                "sha256": chart_sha,  # 与本地一致：旧逻辑会跳过
            }
        ],
    }

    upload_plan, skipped = module.plan_uploads(
        files,
        previous_manifest,
        env_id="env-1",
        region="ap-guangzhou",
        cloud_prefix="miniapp-publish/latest",
    )

    planned_paths = {item.relative_path for item in upload_plan}
    assert "stocks/00700/charts/1m.json" in planned_paths
    assert all(item.get("relative_path") != "stocks/00700/charts/1m.json" for item in skipped)


def test_plan_uploads_skips_unchanged_base_json_but_keeps_always_upload_files(tmp_path: Path) -> None:
    chart_path = tmp_path / "stocks" / "00700" / "charts"
    detail_path = tmp_path / "stocks" / "00700"
    chart_path.mkdir(parents=True, exist_ok=True)
    detail_path.mkdir(parents=True, exist_ok=True)

    chart_file = chart_path / "30m.svg"
    base_file = detail_path / "base.json"
    detail_file = detail_path / "detail.json"
    chart_file.write_text("same-chart", encoding="utf-8")
    base_file.write_text('{"base": true}', encoding="utf-8")
    detail_file.write_text('{"changed": false}', encoding="utf-8")

    files = module.iter_local_files(tmp_path, "miniapp-publish/latest")
    previous_manifest = {
        "env_id": "env-1",
        "region": "ap-guangzhou",
        "cloud_prefix": "miniapp-publish/latest",
        "files": [
            {
                "relative_path": "stocks/00700/charts/30m.svg",
                "cloud_path": "miniapp-publish/latest/stocks/00700/charts/30m.svg",
                "file_id": "cloud://chart",
                "sha256": next(item.sha256 for item in files if item.relative_path == "stocks/00700/charts/30m.svg"),
            },
            {
                "relative_path": "stocks/00700/base.json",
                "cloud_path": "miniapp-publish/latest/stocks/00700/base.json",
                "file_id": "cloud://base",
                "sha256": next(item.sha256 for item in files if item.relative_path == "stocks/00700/base.json"),
            },
            {
                "relative_path": "stocks/00700/detail.json",
                "cloud_path": "miniapp-publish/latest/stocks/00700/detail.json",
                "file_id": "cloud://detail",
                "sha256": next(item.sha256 for item in files if item.relative_path == "stocks/00700/detail.json"),
            },
        ],
    }

    upload_plan, skipped = module.plan_uploads(
        files,
        previous_manifest,
        env_id="env-1",
        region="ap-guangzhou",
        cloud_prefix="miniapp-publish/latest",
    )

    assert [item.relative_path for item in upload_plan] == ["stocks/00700/detail.json"]
    assert skipped == [
        {
            "relative_path": "stocks/00700/base.json",
            "cloud_path": "miniapp-publish/latest/stocks/00700/base.json",
            "file_id": "cloud://base",
            "size": base_file.stat().st_size,
            "sha256": next(item.sha256 for item in files if item.relative_path == "stocks/00700/base.json"),
            "status": "skipped",
        },
        {
            "relative_path": "stocks/00700/charts/30m.svg",
            "cloud_path": "miniapp-publish/latest/stocks/00700/charts/30m.svg",
            "file_id": "cloud://chart",
            "size": chart_file.stat().st_size,
            "sha256": next(item.sha256 for item in files if item.relative_path == "stocks/00700/charts/30m.svg"),
            "status": "skipped",
        },
    ]


def test_plan_uploads_uploads_changed_base_json_and_force_upload_bypasses_skips(tmp_path: Path) -> None:
    stock_dir = tmp_path / "stocks" / "00700"
    stock_dir.mkdir(parents=True, exist_ok=True)
    base_file = stock_dir / "base.json"
    base_file.write_text('{"base": "new"}', encoding="utf-8")

    files = module.iter_local_files(tmp_path, "miniapp-publish/latest")
    base_sha = next(item.sha256 for item in files if item.relative_path == "stocks/00700/base.json")
    previous_manifest = {
        "env_id": "env-1",
        "region": "ap-guangzhou",
        "cloud_prefix": "miniapp-publish/latest",
        "files": [
            {
                "relative_path": "stocks/00700/base.json",
                "cloud_path": "miniapp-publish/latest/stocks/00700/base.json",
                "file_id": "cloud://base",
                "sha256": "old-sha",
            }
        ],
    }

    upload_plan, skipped = module.plan_uploads(
        files,
        previous_manifest,
        env_id="env-1",
        region="ap-guangzhou",
        cloud_prefix="miniapp-publish/latest",
    )
    assert [item.relative_path for item in upload_plan] == ["stocks/00700/base.json"]
    assert skipped == []

    previous_manifest["files"][0]["sha256"] = base_sha
    upload_plan, skipped = module.plan_uploads(
        files,
        previous_manifest,
        env_id="env-1",
        region="ap-guangzhou",
        cloud_prefix="miniapp-publish/latest",
        force_upload=True,
    )
    assert [item.relative_path for item in upload_plan] == ["stocks/00700/base.json"]
    assert skipped == []


def test_load_previous_manifest_returns_none_for_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{not json}", encoding="utf-8")

    assert module.load_previous_manifest(path) is None


def test_filter_incremental_files_can_skip_stock_meta_and_index_groups(tmp_path: Path) -> None:
    stock_dir = tmp_path / "stocks" / "03690"
    charts_dir = stock_dir / "charts"
    groups_dir = tmp_path / "groups"
    alerts_dir = tmp_path / "alerts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    groups_dir.mkdir(parents=True, exist_ok=True)
    alerts_dir.mkdir(parents=True, exist_ok=True)

    (tmp_path / "index.json").write_text("{}", encoding="utf-8")
    (tmp_path / "quotes.json").write_text("{}", encoding="utf-8")
    (groups_dir / "portfolio.json").write_text("{}", encoding="utf-8")
    (alerts_dir / "missing_artifacts.json").write_text("[]", encoding="utf-8")
    (stock_dir / "summary.json").write_text("{}", encoding="utf-8")
    (stock_dir / "detail.json").write_text("{}", encoding="utf-8")
    (charts_dir / "5m.json").write_text("{}", encoding="utf-8")
    (charts_dir / "1m.json").write_text("{}", encoding="utf-8")

    files = module.iter_local_files(tmp_path, "miniapp-publish/latest")
    filtered = module.filter_incremental_files(
        files,
        chart_timeframes={"5m", "1m"},
        symbols={"03690"},
        include_stock_meta=False,
        include_index_groups=False,
    )

    assert [item.relative_path for item in filtered] == [
        "alerts/missing_artifacts.json",
        "quotes.json",
        "stocks/03690/charts/1m.json",
        "stocks/03690/charts/5m.json",
    ]


def test_validate_source_bundle_requires_index_and_portfolio_for_publish_payloads(tmp_path: Path) -> None:
    stock_dir = tmp_path / "stocks" / "03690"
    charts_dir = stock_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    (stock_dir / "summary.json").write_text("{}", encoding="utf-8")
    (stock_dir / "detail.json").write_text("{}", encoding="utf-8")
    (charts_dir / "5m.json").write_text("{}", encoding="utf-8")

    files = module.iter_local_files(tmp_path, "miniapp-publish/latest")

    try:
        module.validate_source_bundle(
            files,
            include_stock_meta=True,
            include_index_groups=True,
        )
    except module.CloudBaseUploadError as error:
        assert "missing required publish entry files" in str(error)
        assert "index.json" in str(error)
        assert "groups/portfolio.json" in str(error)
    else:
        raise AssertionError("expected validate_source_bundle to fail for incomplete publish bundle")


def test_verify_uploaded_files_retries_download_errors(monkeypatch, tmp_path: Path) -> None:
    local_path = tmp_path / "index.json"
    local_path.write_text('{"ok": true}', encoding="utf-8")
    payload = local_path.read_bytes()
    sha256 = module.hashlib.sha256(payload).hexdigest()
    local_file = module.LocalFile(
        relative_path="index.json",
        local_path=local_path,
        cloud_path="miniapp-publish/latest/index.json",
        size=len(payload),
        sha256=sha256,
    )
    uploaded = module.UploadedItem(file=local_file, file_id="cloud://index")
    attempts = {"count": 0}

    def fake_download(*args, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise module.requests.exceptions.ChunkedEncodingError("boom")
        return payload

    monkeypatch.setattr(module, "download_cloud_bytes", fake_download)
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)

    session = module.new_session()
    try:
        results = module.verify_uploaded_files(
            session,
            env_id="env",
            region="ap-guangzhou",
            api_key="key",
            uploaded_items=[uploaded],
            retries=3,
            retry_wait_seconds=0.0,
        )
    finally:
        session.close()

    assert attempts["count"] == 2
    assert results[0].matched is True


def _make_uploaded_item(tmp_path: Path, relative_path: str, payload: str = "{}") -> "module.UploadedItem":
    local_path = tmp_path / relative_path.replace("/", "_")
    local_path.write_text(payload, encoding="utf-8")
    data = local_path.read_bytes()
    local_file = module.LocalFile(
        relative_path=relative_path,
        local_path=local_path,
        cloud_path=f"miniapp-publish/latest/{relative_path}",
        size=len(data),
        sha256=module.hashlib.sha256(data).hexdigest(),
    )
    return module.UploadedItem(file=local_file, file_id=f"cloud://{relative_path}")


def test_run_uploads_parallel_preserves_plan_order(monkeypatch, tmp_path: Path) -> None:
    upload_plan = []
    for name in ("index.json", "stocks/00700/charts/1m.json", "stocks/00981/charts/1m.json"):
        local_path = tmp_path / name.replace("/", "_")
        local_path.write_text("{}", encoding="utf-8")
        data = local_path.read_bytes()
        upload_plan.append(
            module.LocalFile(
                relative_path=name,
                local_path=local_path,
                cloud_path=f"miniapp-publish/latest/{name}",
                size=len(data),
                sha256=module.hashlib.sha256(data).hexdigest(),
            )
        )

    def fake_metadata(session, *, env_id, region, api_key, cloud_path):
        return {"fileId": f"id::{cloud_path}", "url": "u", "token": "t", "authorization": "a", "cosFileId": "c"}

    uploaded_calls: list[str] = []
    lock = module.threading.Lock()

    def fake_upload_bytes(session, *, cloud_path, local_path, metadata):
        with lock:
            uploaded_calls.append(cloud_path)

    monkeypatch.setattr(module, "get_upload_metadata", fake_metadata)
    monkeypatch.setattr(module, "upload_bytes", fake_upload_bytes)

    pool = module._SessionPool()
    try:
        records, uploaded_items = module.run_uploads_parallel(
            upload_plan,
            env_id="env",
            region="ap-guangzhou",
            api_key="key",
            concurrency=8,
            pool=pool,
        )
    finally:
        pool.close_all()

    assert [record["relative_path"] for record in records] == [item.relative_path for item in upload_plan]
    assert [item.file.relative_path for item in uploaded_items] == [item.relative_path for item in upload_plan]
    assert all(record["status"] == "uploaded" for record in records)
    assert sorted(uploaded_calls) == sorted(item.cloud_path for item in upload_plan)


def test_select_items_to_verify_keeps_critical_and_samples_optional(tmp_path: Path) -> None:
    items = [
        _make_uploaded_item(tmp_path, "index.json"),
        _make_uploaded_item(tmp_path, "groups/portfolio.json"),
        _make_uploaded_item(tmp_path, "quotes.json"),
        _make_uploaded_item(tmp_path, "stocks/00700/base.json"),
        _make_uploaded_item(tmp_path, "stocks/00700/charts/1m.json"),
        _make_uploaded_item(tmp_path, "stocks/00981/charts/1m.json"),
        _make_uploaded_item(tmp_path, "stocks/03690/charts/1m.json"),
    ]

    full = module._select_items_to_verify(items, 1.0)
    assert len(full) == len(items)

    critical_only = module._select_items_to_verify(items, 0.0)
    critical_paths = {item.file.relative_path for item in critical_only}
    # 仅入口小文件强制校验；图表/meta 走抽样，避免每轮全量回读。
    assert critical_paths == {"index.json", "groups/portfolio.json", "quotes.json"}

    sampled = module._select_items_to_verify(items, 0.5)
    assert len(critical_only) <= len(sampled) <= len(items)


def test_get_download_url_caches_winning_combo(monkeypatch) -> None:
    module._download_combo_index = None
    attempts: list[str] = []
    winning_action = "storage.batchGetTempFileURL"

    def fake_admin_request(session, *, env_id, region, api_key, action, payload):
        attempts.append(action)
        if action == winning_action and payload == {"file_list": ["cloud/path"]}:
            return {"data": ["https://cdn.example/file"]}
        raise module.CloudBaseUploadError("unsupported combo")

    monkeypatch.setattr(module, "admin_request", fake_admin_request)
    session = module.new_session()
    try:
        first = module.get_download_url(session, env_id="e", region="r", api_key="k", cloud_path="cloud/path")
        first_attempts = len(attempts)
        attempts.clear()
        second = module.get_download_url(session, env_id="e", region="r", api_key="k", cloud_path="cloud/path")
    finally:
        session.close()
        module._download_combo_index = None

    assert first == "https://cdn.example/file"
    assert second == "https://cdn.example/file"
    assert first_attempts > 1
    # Second call reuses the cached combo and succeeds on the first probe.
    assert len(attempts) == 1


def test_api_key_cache_round_trip_and_expiry(tmp_path: Path) -> None:
    cache_path = tmp_path / "apikey.json"
    created = module.CreatedApiKey(key_id="key-1", api_key="secret-value")

    module.save_cached_api_key(cache_path, env_id="env", region="ap-guangzhou", created=created, expire_in=7200)
    loaded = module.load_cached_api_key(cache_path, env_id="env", region="ap-guangzhou")
    assert loaded is not None
    assert loaded.api_key == "secret-value"
    assert loaded.key_id == "key-1"

    # Mismatched env/region must not reuse a cached key.
    assert module.load_cached_api_key(cache_path, env_id="other", region="ap-guangzhou") is None

    # A key with little remaining lifetime is treated as expired.
    module.save_cached_api_key(cache_path, env_id="env", region="ap-guangzhou", created=created, expire_in=0)
    assert module.load_cached_api_key(cache_path, env_id="env", region="ap-guangzhou") is None


def test_verify_uploaded_files_parallel_matches_all(monkeypatch, tmp_path: Path) -> None:
    items = [
        _make_uploaded_item(tmp_path, "index.json", payload='{"i":0}'),
        _make_uploaded_item(tmp_path, "stocks/00700/charts/1m.json", payload='{"i":1}'),
        _make_uploaded_item(tmp_path, "stocks/00981/charts/1m.json", payload='{"i":2}'),
        _make_uploaded_item(tmp_path, "stocks/03690/charts/1m.json", payload='{"i":3}'),
    ]
    by_file_id = {item.file_id: item.file.local_path.read_bytes() for item in items}

    def fake_download(session, *, env_id, region, api_key, cloud_path):
        return by_file_id[cloud_path]

    monkeypatch.setattr(module, "download_cloud_bytes", fake_download)

    results = module.verify_uploaded_files(
        module.new_session(),
        env_id="env",
        region="ap-guangzhou",
        api_key="key",
        uploaded_items=items,
        retries=1,
        retry_wait_seconds=0.0,
        concurrency=4,
        sample_ratio=1.0,
    )

    assert len(results) == len(items)
    assert all(result.matched for result in results)
    assert {result.relative_path for result in results} == {item.file.relative_path for item in items}


def test_is_transient_network_error_matches_dns_resolution_failure() -> None:
    error = module.requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='env.ap-shanghai.tcb-api.tencentcloudapi.com', port=443): "
        "Failed to resolve 'env.ap-shanghai.tcb-api.tencentcloudapi.com' "
        "([Errno -3] Temporary failure in name resolution)"
    )
    assert module.is_transient_network_error(error) is True
    assert module.is_transient_network_error(ValueError("bad input")) is False


def test_admin_request_retries_transient_dns_error(monkeypatch) -> None:
    calls = {"count": 0}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"data": {"ok": True}}

    class FakeSession:
        def post(self, *_args, **_kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise module.requests.exceptions.ConnectionError(
                    "Failed to resolve 'env.ap-shanghai.tcb-api.tencentcloudapi.com' "
                    "([Errno -3] Temporary failure in name resolution)"
                )
            return FakeResponse()

    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    result = module.admin_request(
        FakeSession(),
        env_id="env",
        region="ap-shanghai",
        api_key="key",
        action="storage.getUploadMetadata",
        payload={"path": "index.json"},
    )

    assert calls["count"] == 2
    assert result == {"data": {"ok": True}}


def test_admin_request_does_not_retry_permanent_errors(monkeypatch) -> None:
    calls = {"count": 0}

    class FakeSession:
        def post(self, *_args, **_kwargs):
            calls["count"] += 1
            raise module.requests.exceptions.ConnectionError("certificate verify failed")

    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    try:
        module.admin_request(
            FakeSession(),
            env_id="env",
            region="ap-shanghai",
            api_key="key",
            action="storage.getUploadMetadata",
            payload={"path": "index.json"},
        )
    except module.requests.exceptions.ConnectionError:
        pass
    else:  # pragma: no cover - 非瞬态错误必须直接抛出
        raise AssertionError("permanent error should not be retried")

    assert calls["count"] == 1