from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from upload_miniapp_publish_bundle import (
    CloudBaseUploadError,
    CreatedApiKey,
    build_manifest,
    create_temporary_api_key,
    delete_temporary_api_key,
    get_upload_metadata,
    iter_local_files,
    load_previous_manifest,
    new_session,
    plan_uploads,
    upload_bytes,
    write_manifest,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = ROOT / "data" / "cache" / "kline"
DEFAULT_TARGET_DIR = ROOT / "data" / "cache" / "kline"
DEFAULT_MANIFEST_PATH = ROOT / "build" / "stock-kline-cache" / "cloudbase-upload-manifest.json"
DEFAULT_POINTER_PATH = ROOT / "build" / "stock-kline-cache" / "manifest-pointer.json"
DEFAULT_CLOUD_PREFIX = "stock-kline-cache/latest"


class CloudBaseSyncError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_snapshot_manifest(source_dir: Path) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(source_dir).as_posix()
        files.append(
            {
                "path": rel_path,
                "sha256": sha256_file(path),
                "size": path.stat().st_size,
            }
        )
    return {
        "version": 1,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_dir": source_dir.name,
        "file_count": len(files),
        "files": files,
    }


def create_snapshot_archive(source_dir: Path, archive_path: Path) -> dict[str, Any]:
    if not source_dir.exists():
        raise CloudBaseSyncError(f"source dir does not exist: {source_dir}")
    if not source_dir.is_dir():
        raise CloudBaseSyncError(f"source dir is not a directory: {source_dir}")

    manifest = build_snapshot_manifest(source_dir)
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    with tarfile.open(archive_path, "w:gz") as tar_handle:
        for path in sorted(source_dir.rglob("*")):
            if not path.is_file():
                continue
            relative_path = path.relative_to(source_dir).as_posix()
            tar_handle.add(path, arcname=relative_path)

        manifest_info = tarfile.TarInfo("manifest.json")
        manifest_info.size = len(payload)
        tar_handle.addfile(manifest_info, io.BytesIO(payload))

    return manifest


def restore_snapshot_archive(archive_path: Path, target_dir: Path) -> dict[str, Any]:
    if not archive_path.exists():
        raise CloudBaseSyncError(f"snapshot archive not found: {archive_path}")

    target_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as tar_handle:
        tar_handle.extractall(target_dir)

    manifest_path = target_dir / "manifest.json"
    if not manifest_path.exists():
        return {"version": 1, "file_count": 0, "files": []}

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return payload
    raise CloudBaseSyncError(f"Invalid snapshot manifest: {manifest_path}")


def write_local_manifest(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backup/restore local K-line cache to/from CloudBase storage."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup_parser = subparsers.add_parser("backup", help="Upload local kline cache to CloudBase storage")
    add_common_args(backup_parser)
    backup_parser.add_argument("--source-dir", default=str(DEFAULT_SOURCE_DIR), help="Local cache directory to upload")
    backup_parser.add_argument(
        "--pointer-path",
        default=str(DEFAULT_POINTER_PATH),
        help="Local path to write manifest pointer metadata",
    )
    backup_parser.add_argument(
        "--merge-cloud",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "上传前先把云端快照与本地缓存按 ts 取并集合并（默认开）。"
            "关掉后容器会用自己可能不完整的本地仓库整包覆盖云端，"
            "导致刚补的历史（如新加入持仓的标的）被抹掉。"
        ),
    )
    backup_parser.add_argument(
        "--upload-expanded-files",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Upload expanded CSV files under the cloud prefix in addition to snapshot.tar.gz",
    )
    backup_parser.add_argument("--force-upload", action="store_true", help="Upload all files and ignore manifest diff")
    backup_parser.add_argument("--dry-run", action="store_true", help="Only build upload plan and manifest")

    restore_parser = subparsers.add_parser("restore", help="Restore local kline cache from CloudBase storage")
    add_common_args(restore_parser)
    restore_parser.add_argument("--target-dir", default=str(DEFAULT_TARGET_DIR), help="Local cache directory to restore")
    restore_parser.add_argument(
        "--pointer-path",
        default=str(DEFAULT_POINTER_PATH),
        help="Local pointer metadata path used to locate cloud manifest",
    )
    restore_parser.add_argument(
        "--manifest-file-id",
        default=None,
        help="Explicit cloud file id for _manifest.json (cloud://...)",
    )
    restore_parser.add_argument(
        "--fetch-manifest",
        action="store_true",
        help="Fetch cloud manifest first even if local manifest exists",
    )
    restore_parser.add_argument(
        "--clean-target",
        action="store_true",
        help="Delete target directory before restore",
    )
    restore_parser.add_argument(
        "--use-cli-download",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use CloudBase CLI `tcb storage download --dir` for restore (recommended)",
    )
    restore_parser.add_argument("--dry-run", action="store_true", help="Only print restore plan")

    check_parser = subparsers.add_parser("check", help="Run preflight checks for backup/restore")
    add_common_args(check_parser)
    check_parser.add_argument("--source-dir", default=str(DEFAULT_SOURCE_DIR), help="Local source cache directory")
    check_parser.add_argument("--target-dir", default=str(DEFAULT_TARGET_DIR), help="Local target cache directory")
    check_parser.add_argument("--pointer-path", default=str(DEFAULT_POINTER_PATH), help="Local pointer metadata path")
    check_parser.add_argument(
        "--allow-not-logged-in",
        action="store_true",
        help="Do not fail the command when CloudBase CLI login is missing",
    )
    check_parser.add_argument("--json", action="store_true", help="Print check results as JSON")

    return parser.parse_args()


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cloud-prefix",
        default=DEFAULT_CLOUD_PREFIX,
        help="Cloud storage prefix used for backup/restore",
    )
    parser.add_argument(
        "--manifest-path",
        default=str(DEFAULT_MANIFEST_PATH),
        help="Local manifest path",
    )
    parser.add_argument(
        "--env-id",
        default=os.environ.get("CLOUDBASE_ENV_ID") or os.environ.get("TCB_ENV_ID"),
        help="CloudBase environment ID",
    )
    parser.add_argument(
        "--region",
        default=os.environ.get("CLOUDBASE_REGION") or os.environ.get("TCB_REGION") or "ap-guangzhou",
        help="CloudBase region",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("CLOUDBASE_APIKEY"),
        help="CloudBase admin API key",
    )
    parser.add_argument(
        "--api-key-name",
        default="stock-kline-cache-sync",
        help="Temporary API key name when created automatically",
    )
    parser.add_argument(
        "--api-key-expire-in",
        type=int,
        default=7200,
        help="Temporary API key lifetime in seconds",
    )
    parser.add_argument(
        "--delete-created-api-key",
        action="store_true",
        help="Delete temporary API key after command finishes",
    )


def ensure_env_id(env_id: str | None, *, dry_run: bool) -> None:
    if not env_id and not dry_run:
        raise CloudBaseSyncError("Missing --env-id or CLOUDBASE_ENV_ID/TCB_ENV_ID.")


def build_admin_url(env_id: str, region: str) -> str:
    return f"https://{env_id}.{region}.tcb-api.tencentcloudapi.com/admin?env={env_id}"


def admin_headers(api_key: str, region: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "chanlun-stock-kline-sync/0.1",
        "X-SDK-Version": "chanlun-stock-kline-sync/0.1",
        "X-TCB-Region": region,
        "X-TCB-Source": "stock-kline-cache-sync,local",
    }


def admin_request(
    session: requests.Session,
    *,
    env_id: str,
    region: str,
    api_key: str,
    action: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    body = {"action": action, "envName": env_id, **payload}
    response = session.post(
        build_admin_url(env_id, region),
        headers=admin_headers(api_key, region),
        json=body,
        timeout=30,
    )
    response.raise_for_status()
    parsed = response.json()
    if parsed.get("code"):
        raise CloudBaseSyncError(f"{parsed.get('code')}: {parsed.get('message')}")
    return parsed


def resolve_cloud_file_id(
    session: requests.Session,
    *,
    env_id: str,
    region: str,
    api_key: str,
    cloud_path: str,
) -> str:
    """把相对存储路径解析成 CloudBase file ID。

    admin API 的下载接口只接受 `cloud://<env>.<bucket>/<path>` 形式的 fileId，
    直接传 `stock-kline-cache/latest/_manifest.json` 会返回 STORAGE_FILE_NONEXIST。
    """
    normalized = str(cloud_path or "").strip()
    if not normalized:
        raise CloudBaseSyncError("Missing cloud path for download URL lookup.")
    if normalized.startswith("cloud://"):
        return normalized

    try:
        metadata = get_upload_metadata(
            session,
            env_id=env_id,
            region=region,
            api_key=api_key,
            cloud_path=normalized,
        )
    except CloudBaseUploadError as exc:
        raise CloudBaseSyncError(f"Cannot resolve cloud file id for {normalized}: {exc}") from exc

    file_id = str(metadata.get("fileId") or "").strip()
    if not file_id:
        raise CloudBaseSyncError(f"No cloud file id returned for {normalized}.")
    return file_id


def get_download_url(
    session: requests.Session,
    *,
    env_id: str,
    region: str,
    api_key: str,
    cloud_path: str,
) -> str:
    cloud_path = resolve_cloud_file_id(
        session,
        env_id=env_id,
        region=region,
        api_key=api_key,
        cloud_path=cloud_path,
    )
    payload_candidates: list[dict[str, Any]] = [
        {"file_list": [cloud_path]},
        {"fileList": [cloud_path]},
        {"fileid_list": [cloud_path]},
        {"fileIdList": [cloud_path]},
        {"file_list": [{"fileid": cloud_path}]},
        {"fileList": [{"fileid": cloud_path}]},
        {"fileList": [{"fileId": cloud_path}]},
        {"fileList": [{"fileID": cloud_path}]},
        {"fileid_list": [{"fileid": cloud_path}]},
        {"fileIdList": [{"fileID": cloud_path}]},
    ]
    actions = [
        "storage.batchGetDownloadUrl",
        "storage.batchGetTempFileURL",
        "storage.getTempFileURL",
    ]

    response: dict[str, Any] | None = None
    last_error: Exception | None = None
    for action in actions:
        for payload in payload_candidates:
            try:
                response = admin_request(
                    session,
                    env_id=env_id,
                    region=region,
                    api_key=api_key,
                    action=action,
                    payload=payload,
                )
                break
            except CloudBaseSyncError as exc:
                last_error = exc
                continue
        if response is not None:
            break

    if response is None:
        if last_error is not None:
            raise CloudBaseSyncError(str(last_error))
        raise CloudBaseSyncError(f"Cannot request download metadata for {cloud_path}")

    data = response.get("data")

    items: list[Any] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("download_list", "downloadList", "fileList", "DownloadList", "list"):
            candidate = data.get(key)
            if isinstance(candidate, list):
                items = candidate
                break
    if not items:
        raise CloudBaseSyncError(f"No download metadata returned for {cloud_path}.")

    first = items[0]
    if isinstance(first, str) and first.strip():
        return first
    if isinstance(first, dict):
        for key in (
            "tempFileURL",
            "tempFileUrl",
            "download_url",
            "downloadUrl",
            "url",
            "fileUrl",
        ):
            value = first.get(key)
            if isinstance(value, str) and value.strip():
                return value
    raise CloudBaseSyncError(f"Cannot parse download URL for {cloud_path}: {first}")


def ensure_api_key(args: argparse.Namespace) -> tuple[str, CreatedApiKey | None]:
    if args.api_key:
        return str(args.api_key), None
    created = create_temporary_api_key(
        env_id=args.env_id,
        region=args.region,
        key_name=args.api_key_name,
        expire_in=args.api_key_expire_in,
    )
    print(f"created_api_key={created.key_id}")
    return created.api_key, created


def find_tcb_command() -> str:
    for candidate in ("tcb.cmd", "tcb", "cloudbase"):
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise CloudBaseSyncError("CloudBase CLI not found. Install @cloudbase/cli first.")


def find_tcb_command_optional() -> str | None:
    try:
        return find_tcb_command()
    except CloudBaseSyncError:
        return None


def ensure_tcb_logged_in(tcb_command: str, *, region: str, env_id: str) -> None:
    probe_command = [
        tcb_command,
        "--region",
        region,
        "--env-id",
        env_id,
        "env",
        "list",
        "--json",
    ]
    completed = subprocess.run(
        probe_command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode == 0:
        return

    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    lowered = output.lower()
    if "no valid identity information" in lowered or "login" in lowered:
        raise CloudBaseSyncError(
            "CloudBase CLI is not logged in. Run `tcb login` first, then retry restore. "
            "In restricted PowerShell environments, use the explicit command path: `tcb.cmd login`."
        )

    trimmed = output.strip()
    detail = trimmed if trimmed else f"exit code {completed.returncode}"
    raise CloudBaseSyncError(f"CloudBase CLI preflight failed: {detail}")


def restore_with_cli(args: argparse.Namespace, target_dir: Path, *, tcb_command: str | None = None) -> int:
    if not args.env_id:
        raise CloudBaseSyncError("Missing --env-id or CLOUDBASE_ENV_ID/TCB_ENV_ID.")

    tcb_command = tcb_command or find_tcb_command()
    ensure_tcb_logged_in(tcb_command, region=str(args.region), env_id=str(args.env_id))

    if args.clean_target and target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    cloud_dir = args.cloud_prefix.strip("/") + "/"
    temp_dir = target_dir.parent / f".{target_dir.name}-restore-preview"
    temp_dir.mkdir(parents=True, exist_ok=True)
    command = [
        tcb_command,
        "--env-id",
        str(args.env_id),
        "--region",
        str(args.region),
        "storage",
        "download",
        cloud_dir,
        str(temp_dir),
        "--dir",
    ]
    print("restore_command=" + " ".join(command))
    if args.dry_run:
        return 0

    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        raise CloudBaseSyncError(f"CloudBase CLI restore failed with exit code {completed.returncode}")

    archive_candidates = sorted(temp_dir.rglob("*.tar.gz"))
    if not archive_candidates:
        raise CloudBaseSyncError(f"CloudBase CLI restore did not yield a snapshot archive under {temp_dir}")
    restore_snapshot_archive(archive_candidates[0], target_dir)
    return 0


def _check_result(name: str, ok: bool, detail: str, *, level: str = "required") -> dict[str, str | bool]:
    return {
        "name": name,
        "ok": ok,
        "level": level,
        "detail": detail,
    }


def command_check(args: argparse.Namespace) -> int:
    results: list[dict[str, str | bool]] = []

    source_dir = Path(args.source_dir).resolve()
    target_dir = Path(args.target_dir).resolve()
    pointer_path = Path(args.pointer_path).resolve()
    manifest_path = Path(args.manifest_path).resolve()

    env_id = str(args.env_id or "").strip()
    region = str(args.region or "").strip()
    api_key = str(args.api_key or "").strip()

    results.append(
        _check_result(
            "env_id",
            bool(env_id),
            "CLOUDBASE_ENV_ID/TCB_ENV_ID is set" if env_id else "Missing --env-id and CLOUDBASE_ENV_ID/TCB_ENV_ID",
        )
    )
    results.append(
        _check_result(
            "region",
            bool(region),
            f"region={region}" if region else "Missing --region and CLOUDBASE_REGION/TCB_REGION",
        )
    )

    source_exists = source_dir.exists()
    source_count = 0
    if source_exists:
        source_count = sum(1 for p in source_dir.rglob("*") if p.is_file())
    results.append(
        _check_result(
            "source_dir",
            source_exists,
            f"exists: {source_dir} (files={source_count})" if source_exists else f"missing: {source_dir}",
        )
    )
    results.append(
        _check_result(
            "target_dir_parent",
            target_dir.parent.exists(),
            f"parent exists: {target_dir.parent}" if target_dir.parent.exists() else f"parent missing: {target_dir.parent}",
        )
    )

    results.append(
        _check_result(
            "api_key_or_temp_credentials",
            bool(api_key) or bool(os.environ.get("TENCENT_SECRET_ID") and os.environ.get("TENCENT_SECRET_KEY")),
            "using CLOUDBASE_APIKEY or TENCENT_SECRET_ID/TENCENT_SECRET_KEY"
            if (api_key or (os.environ.get("TENCENT_SECRET_ID") and os.environ.get("TENCENT_SECRET_KEY")))
            else "Missing CLOUDBASE_APIKEY and missing TENCENT_SECRET_ID/TENCENT_SECRET_KEY",
            level="optional",
        )
    )

    results.append(
        _check_result(
            "pointer_file",
            pointer_path.exists(),
            f"found: {pointer_path}" if pointer_path.exists() else f"not found: {pointer_path}",
            level="optional",
        )
    )
    results.append(
        _check_result(
            "manifest_file",
            manifest_path.exists(),
            f"found: {manifest_path}" if manifest_path.exists() else f"not found: {manifest_path}",
            level="optional",
        )
    )

    tcb_command = ""
    try:
        tcb_command = find_tcb_command()
        results.append(_check_result("tcb_cli", True, f"found: {tcb_command}"))
    except CloudBaseSyncError as exc:
        results.append(_check_result("tcb_cli", False, str(exc)))

    logged_in_ok = False
    if tcb_command and env_id and region:
        try:
            ensure_tcb_logged_in(tcb_command, region=region, env_id=env_id)
            logged_in_ok = True
            results.append(_check_result("tcb_login", True, "CloudBase CLI login is valid"))
        except CloudBaseSyncError as exc:
            results.append(_check_result("tcb_login", False, str(exc)))
    elif not tcb_command:
        results.append(_check_result("tcb_login", False, "Skipped because CloudBase CLI is missing"))
    else:
        results.append(_check_result("tcb_login", False, "Skipped because env_id/region is missing"))

    if tcb_command and env_id and logged_in_ok:
        cloud_probe = [
            tcb_command,
            "--env-id",
            env_id,
            "--region",
            region,
            "storage",
            "list",
            args.cloud_prefix.strip("/") + "/",
            "--json",
        ]
        completed = subprocess.run(
            cloud_probe,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if completed.returncode == 0:
            results.append(
                _check_result(
                    "cloud_prefix_access",
                    True,
                    f"readable: {args.cloud_prefix}",
                )
            )
        else:
            detail = (completed.stdout or "") + "\n" + (completed.stderr or "")
            results.append(
                _check_result(
                    "cloud_prefix_access",
                    False,
                    detail.strip() or f"Failed to list {args.cloud_prefix}",
                )
            )
    else:
        results.append(
            _check_result(
                "cloud_prefix_access",
                False,
                "Skipped because CLI login/env is not ready",
            )
        )

    if args.json:
        print(json.dumps({"results": results}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            status = "PASS" if item["ok"] else "FAIL"
            print(f"[{status}] {item['name']} ({item['level']}) - {item['detail']}")

    required_failures = [item for item in results if item["level"] == "required" and not item["ok"]]
    if args.allow_not_logged_in:
        required_failures = [item for item in required_failures if item["name"] != "tcb_login"]
    return 1 if required_failures else 0


def upload_manifest_file(
    session: requests.Session,
    *,
    env_id: str,
    region: str,
    api_key: str,
    cloud_prefix: str,
    manifest_path: Path,
) -> tuple[str, str]:
    cloud_path = f"{cloud_prefix.strip('/')}/_manifest.json"
    metadata = get_upload_metadata(
        session,
        env_id=env_id,
        region=region,
        api_key=api_key,
        cloud_path=cloud_path,
    )
    upload_bytes(session, cloud_path=cloud_path, local_path=manifest_path, metadata=metadata)
    file_id = str(metadata.get("fileId") or "")
    print(f"uploaded_manifest={cloud_path}")
    if file_id:
        print(f"manifest_file_id={file_id}")
    return cloud_path, file_id


def write_pointer(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


KLINE_COLUMNS = ("ts", "open", "high", "low", "close", "volume")


def read_kline_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [
            {key: str(row.get(key) or "").strip() for key in KLINE_COLUMNS}
            for row in csv.DictReader(handle)
            if str(row.get("ts") or "").strip()
        ]


def _file_last_ts(rows: list[dict[str, str]]) -> str:
    return rows[-1]["ts"] if rows else ""


def merge_kline_tree(cloud_dir: Path, local_dir: Path, merged_dir: Path) -> dict[str, int]:
    """把云端快照与本地缓存按 `ts` 取**并集**合并。

    规则：
    - 只有一侧有的文件 → 直接取该侧（新标的的历史来自云端或本地皆可补齐）；
    - 两侧都有且是 CSV → 并集；同一 `ts` 冲突时以「`last_ts` 更新 / 行数更多」的一侧为准
      （那一侧通常是刚抓过数的权威副本）；
    - 非 CSV（`manifest.json` / `.scheduler` 等）→ 优先本地。

    背景（2026-11-14）：容器备份用它**不完整**的本地仓库整包覆盖云端，把刚补进云端的
    600584 历史抹掉（1m 从 4200 根变成几百根）。合并后再上传才能保证「谁都不会丢数据」。
    """

    merged_dir.mkdir(parents=True, exist_ok=True)
    cloud_files = {path.relative_to(cloud_dir).as_posix(): path for path in cloud_dir.rglob("*") if path.is_file()}
    local_files = {path.relative_to(local_dir).as_posix(): path for path in local_dir.rglob("*") if path.is_file()}

    stats = {"files": 0, "from_local_only": 0, "from_cloud_only": 0, "merged_csv": 0, "copied_other": 0}
    for relative in sorted(set(cloud_files) | set(local_files)):
        target = merged_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        cloud_path = cloud_files.get(relative)
        local_path = local_files.get(relative)
        if cloud_path is None:
            shutil.copy2(local_path, target)
            stats["from_local_only"] += 1
            stats["files"] += 1
            continue
        if local_path is None:
            shutil.copy2(cloud_path, target)
            stats["from_cloud_only"] += 1
            stats["files"] += 1
            continue
        if target.suffix.lower() != ".csv":
            shutil.copy2(local_path, target)
            stats["copied_other"] += 1
            stats["files"] += 1
            continue

        cloud_rows = read_kline_rows(cloud_path)
        local_rows = read_kline_rows(local_path)
        cloud_rank = (_file_last_ts(cloud_rows), len(cloud_rows))
        local_rank = (_file_last_ts(local_rows), len(local_rows))
        winner, loser = (cloud_rows, local_rows) if cloud_rank >= local_rank else (local_rows, cloud_rows)
        merged: dict[str, dict[str, str]] = {row["ts"]: row for row in loser}
        merged.update({row["ts"]: row for row in winner})
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(KLINE_COLUMNS))
            writer.writeheader()
            for ts in sorted(merged):
                writer.writerow({key: merged[ts].get(key, "") for key in KLINE_COLUMNS})
        stats["merged_csv"] += 1
        stats["files"] += 1
    return stats


def merge_with_cloud_snapshot(
    args: argparse.Namespace,
    source_dir: Path,
    *,
    work_dir: Path,
) -> tuple[Path, dict[str, int]]:
    """下载云端快照到临时目录，并与 `source_dir` 合并；返回合并后的目录与统计。

    必须强制从云端重新拉取（`fetch_manifest=True`）：`command_restore` 在
    `fetch_manifest=False` 且 `manifest_path.parent/snapshot.tar.gz` 已存在时会复用
    本地旧归档。容器里该归档来自启动期恢复；若复用它做合并，定时备份就会拿启动时的
    旧快照覆盖掉云端后续补进来的新标的（2026-12-25：600276/601899/002311 历史被抹掉）。
    """

    if work_dir.exists():
        shutil.rmtree(work_dir)
    cloud_dir = work_dir / "cloud"
    merged_dir = work_dir / "merged"
    restore_args = argparse.Namespace(**vars(args))
    restore_args.target_dir = str(cloud_dir)
    restore_args.clean_target = True
    restore_args.use_cli_download = False
    restore_args.fetch_manifest = True
    restore_args.manifest_file_id = None
    restore_args.dry_run = False
    command_restore(restore_args)
    stats = merge_kline_tree(cloud_dir, source_dir, merged_dir)
    return merged_dir, stats


def command_backup(args: argparse.Namespace) -> int:
    ensure_env_id(args.env_id, dry_run=args.dry_run)
    source_dir = Path(args.source_dir).resolve()
    if not source_dir.exists():
        raise CloudBaseSyncError(f"source dir does not exist: {source_dir}")
    if not source_dir.is_dir():
        raise CloudBaseSyncError(f"source dir is not a directory: {source_dir}")

    manifest_path = Path(args.manifest_path).resolve()
    pointer_path = Path(args.pointer_path).resolve()

    original_source_dir = source_dir
    merge_work_dir = manifest_path.parent / "_merge"
    if bool(getattr(args, "merge_cloud", True)) and not args.dry_run:
        try:
            source_dir, merge_stats = merge_with_cloud_snapshot(
                args,
                original_source_dir,
                work_dir=merge_work_dir,
            )
            print(
                "merge_cloud="
                + " ".join(f"{key}={value}" for key, value in merge_stats.items())
            )
            print(f"merged_source={source_dir}")
        except Exception as exc:  # noqa: BLE001 - 合并失败退化为普通备份，但明确告警
            print(
                f"merge_cloud_warning={type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            source_dir = original_source_dir

    snapshot_files = [path for path in source_dir.rglob("*") if path.is_file()]
    if not snapshot_files:
        raise CloudBaseSyncError(f"No files found under {source_dir}")

    archive_path = manifest_path.parent / "snapshot.tar.gz"
    print(f"source={source_dir}")
    print(f"files={len(snapshot_files)}")
    print(f"cloud_prefix={args.cloud_prefix}")

    snapshot_manifest = create_snapshot_archive(source_dir, archive_path)
    archive_cloud_path = f"{args.cloud_prefix.strip('/')}/snapshot.tar.gz"

    files = iter_local_files(source_dir, args.cloud_prefix) if args.upload_expanded_files else []
    previous_manifest = load_previous_manifest(manifest_path)
    upload_plan: list[Any] = []
    skipped_uploads: list[dict[str, Any]] = []
    if args.upload_expanded_files:
        upload_plan, skipped_uploads = plan_uploads(
            files,
            previous_manifest,
            env_id=args.env_id,
            region=args.region,
            cloud_prefix=args.cloud_prefix,
            force_upload=args.force_upload,
        )
        print(f"expanded_files={len(files)}")
        print(f"expanded_uploading={len(upload_plan)}")
        print(f"expanded_skipped={len(skipped_uploads)}")
        if args.force_upload:
            print("force_upload=true; previous manifest diff skipping is disabled")
    else:
        print("expanded_upload=false")

    if args.dry_run:
        uploads = list(skipped_uploads)
        uploads.extend(
            {
                "relative_path": item.relative_path,
                "cloud_path": item.cloud_path,
                "file_id": None,
                "size": item.size,
                "sha256": item.sha256,
                "status": "planned",
            }
            for item in upload_plan
        )
        manifest_payload = build_manifest(
            env_id=args.env_id or "",
            region=args.region,
            source_dir=source_dir,
            cloud_prefix=args.cloud_prefix,
            uploads=uploads,
        )
        manifest_payload["snapshot"] = {
            "archive_cloud_path": archive_cloud_path,
            "archive_path": str(archive_path),
            "archive_size": archive_path.stat().st_size,
            "archive_sha256": sha256_file(archive_path),
            "file_count": snapshot_manifest["file_count"],
            "files": snapshot_manifest["files"],
        }
        write_manifest(manifest_path, manifest_payload)
        print(f"manifest={manifest_path}")
        print(f"dry_run_archive={archive_path}")
        return 0

    api_key, created_api_key = ensure_api_key(args)
    session = new_session()
    try:
        cloud_path = archive_cloud_path
        metadata = get_upload_metadata(
            session,
            env_id=args.env_id,
            region=args.region,
            api_key=api_key,
            cloud_path=cloud_path,
        )
        upload_bytes(session, cloud_path=cloud_path, local_path=archive_path, metadata=metadata)
        print(f"uploaded_snapshot={cloud_path}")

        uploads: list[dict[str, Any]] = list(skipped_uploads)
        for item in upload_plan:
            item_metadata = get_upload_metadata(
                session,
                env_id=args.env_id,
                region=args.region,
                api_key=api_key,
                cloud_path=item.cloud_path,
            )
            upload_bytes(session, cloud_path=item.cloud_path, local_path=item.local_path, metadata=item_metadata)
            uploads.append(
                {
                    "relative_path": item.relative_path,
                    "cloud_path": item.cloud_path,
                    "file_id": item_metadata.get("fileId"),
                    "size": item.size,
                    "sha256": item.sha256,
                    "status": "uploaded",
                }
            )
            print(f"uploaded {item.relative_path} -> {item_metadata.get('fileId')}")

        manifest_payload = build_manifest(
            env_id=args.env_id or "",
            region=args.region,
            source_dir=source_dir,
            cloud_prefix=args.cloud_prefix,
            uploads=uploads,
        )
        manifest_payload["snapshot"] = {
            "archive_cloud_path": archive_cloud_path,
            "archive_path": str(archive_path),
            "archive_size": archive_path.stat().st_size,
            "archive_sha256": sha256_file(archive_path),
            "file_count": snapshot_manifest["file_count"],
            "files": snapshot_manifest["files"],
            "file_id": metadata.get("fileId"),
        }
        write_manifest(manifest_path, manifest_payload)
        print(f"manifest={manifest_path}")

        _, manifest_file_id = upload_manifest_file(
            session,
            env_id=args.env_id,
            region=args.region,
            api_key=api_key,
            cloud_prefix=args.cloud_prefix,
            manifest_path=manifest_path,
        )

        pointer_payload = {
            "env_id": args.env_id,
            "region": args.region,
            "cloud_prefix": args.cloud_prefix,
            "snapshot_cloud_path": cloud_path,
            "snapshot_file_id": metadata.get("fileId"),
            "manifest_file_id": manifest_file_id,
            "manifest_path": str(manifest_path),
        }
        write_pointer(pointer_path, pointer_payload)
        print(f"pointer={pointer_path}")
    finally:
        session.close()
        if created_api_key and args.delete_created_api_key:
            delete_temporary_api_key(env_id=args.env_id, region=args.region, key_id=created_api_key.key_id)
            print(f"deleted_api_key={created_api_key.key_id}")
    return 0


def download_file(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, timeout=120, stream=True) as response:
        response.raise_for_status()
        with destination.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if chunk:
                    handle.write(chunk)


def fetch_manifest_from_cloud(
    *,
    session: requests.Session,
    env_id: str,
    region: str,
    api_key: str,
    cloud_prefix: str,
    manifest_file_id: str | None,
    manifest_path: Path,
) -> None:
    cloud_manifest = (manifest_file_id or "").strip() or f"{cloud_prefix.strip('/')}/_manifest.json"
    url = get_download_url(
        session,
        env_id=env_id,
        region=region,
        api_key=api_key,
        cloud_path=cloud_manifest,
    )
    download_file(url, manifest_path)
    print(f"downloaded_manifest={manifest_path}")


def read_pointer(pointer_path: Path) -> dict[str, Any] | None:
    if not pointer_path.exists():
        return None
    try:
        payload = json.loads(pointer_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def read_manifest(manifest_path: Path) -> dict[str, Any]:
    if not manifest_path.exists():
        raise CloudBaseSyncError(f"manifest not found: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CloudBaseSyncError(f"Invalid manifest file: {manifest_path}") from exc
    if not isinstance(payload, dict):
        raise CloudBaseSyncError(f"Invalid manifest payload: {manifest_path}")
    files = payload.get("files")
    if not isinstance(files, list):
        raise CloudBaseSyncError(f"Manifest has no files list: {manifest_path}")
    return payload


def resolve_snapshot_locator(
    *,
    pointer: dict[str, Any] | None,
    manifest_payload: dict[str, Any] | None,
    cloud_prefix: str,
    explicit_snapshot_file_id: str | None = None,
) -> tuple[str | None, str]:
    snapshot_file_id = None
    snapshot_cloud_path = None

    if explicit_snapshot_file_id:
        snapshot_file_id = str(explicit_snapshot_file_id).strip() or None

    if pointer:
        pointer_snapshot_file_id = str(pointer.get("snapshot_file_id") or "").strip() or None
        if snapshot_file_id is None:
            snapshot_file_id = pointer_snapshot_file_id
        snapshot_cloud_path = str(pointer.get("snapshot_cloud_path") or "").strip() or None

    if manifest_payload:
        snapshot = manifest_payload.get("snapshot") or {}
        if snapshot_file_id is None:
            snapshot_file_id = str(snapshot.get("file_id") or "").strip() or None
        if snapshot_cloud_path is None:
            snapshot_cloud_path = str(snapshot.get("archive_cloud_path") or "").strip() or None

    if not snapshot_cloud_path:
        snapshot_cloud_path = f"{cloud_prefix.strip('/')}/snapshot.tar.gz"

    return snapshot_file_id, snapshot_cloud_path


def command_restore(args: argparse.Namespace) -> int:
    ensure_env_id(args.env_id, dry_run=args.dry_run)
    target_dir = Path(args.target_dir).resolve()
    manifest_path = Path(args.manifest_path).resolve()
    pointer_path = Path(args.pointer_path).resolve()
    pointer = read_pointer(pointer_path)

    if args.use_cli_download:
        tcb_command = find_tcb_command_optional()
        if tcb_command is not None:
            return restore_with_cli(args, target_dir, tcb_command=tcb_command)
        # 容器镜像里没有 Node / @cloudbase/cli，这里降级到 admin API 下载，
        # 否则启动期和 EOD 调度会直接失败。
        print(
            "WARNING: CloudBase CLI not found; falling back to CloudBase admin API download "
            "(requires CLOUDBASE_APIKEY or TENCENT_SECRET_ID/TENCENT_SECRET_KEY).",
            file=sys.stderr,
        )

    if args.clean_target and target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    archive_path = manifest_path.parent / "snapshot.tar.gz"
    manifest_payload: dict[str, Any] | None = None
    explicit_snapshot_file_id = (args.manifest_file_id or "").strip() or None
    if explicit_snapshot_file_id and not explicit_snapshot_file_id.startswith("cloud://"):
        explicit_snapshot_file_id = None
    snapshot_file_id, snapshot_cloud_path = resolve_snapshot_locator(
        pointer=pointer,
        manifest_payload=None,
        cloud_prefix=args.cloud_prefix,
        explicit_snapshot_file_id=explicit_snapshot_file_id,
    )

    print(f"target_dir={target_dir}")
    if snapshot_file_id:
        print(f"snapshot_file_id={snapshot_file_id}")
    print(f"snapshot_cloud_path={snapshot_cloud_path}")

    if args.dry_run:
        return 0

    api_key: str | None = None
    created_api_key: CreatedApiKey | None = None
    session: requests.Session | None = None
    try:
        if args.fetch_manifest:
            api_key, created_api_key = ensure_api_key(args)
            session = new_session()
            fetch_manifest_from_cloud(
                session=session,
                env_id=args.env_id,
                region=args.region,
                api_key=api_key,
                cloud_prefix=args.cloud_prefix,
                manifest_file_id=args.manifest_file_id,
                manifest_path=manifest_path,
            )
            manifest_payload = read_manifest(manifest_path)
            snapshot_file_id, snapshot_cloud_path = resolve_snapshot_locator(
                pointer=pointer,
                manifest_payload=manifest_payload,
                cloud_prefix=args.cloud_prefix,
                explicit_snapshot_file_id=explicit_snapshot_file_id,
            )
            if snapshot_file_id:
                print(f"resolved_snapshot_file_id={snapshot_file_id}")
            print(f"resolved_snapshot_cloud_path={snapshot_cloud_path}")

        if args.fetch_manifest or not archive_path.exists():
            if session is None:
                api_key, created_api_key = ensure_api_key(args)
                session = new_session()

            locator = snapshot_file_id or snapshot_cloud_path
            try:
                url = get_download_url(
                    session,
                    env_id=args.env_id,
                    region=args.region,
                    api_key=api_key,
                    cloud_path=locator,
                )
            except CloudBaseSyncError:
                if not manifest_payload:
                    fetch_manifest_from_cloud(
                        session=session,
                        env_id=args.env_id,
                        region=args.region,
                        api_key=api_key,
                        cloud_prefix=args.cloud_prefix,
                        manifest_file_id=args.manifest_file_id,
                        manifest_path=manifest_path,
                    )
                    manifest_payload = read_manifest(manifest_path)
                    snapshot_file_id, snapshot_cloud_path = resolve_snapshot_locator(
                        pointer=pointer,
                        manifest_payload=manifest_payload,
                        cloud_prefix=args.cloud_prefix,
                    )
                    if snapshot_file_id:
                        locator = snapshot_file_id
                    else:
                        locator = snapshot_cloud_path
                    print(f"retry_snapshot_locator={locator}")
                    url = get_download_url(
                        session,
                        env_id=args.env_id,
                        region=args.region,
                        api_key=api_key,
                        cloud_path=locator,
                    )
                else:
                    raise
            download_file(url, archive_path)
            print(f"downloaded_snapshot={archive_path}")

        manifest = restore_snapshot_archive(archive_path, target_dir)
        files = [item for item in manifest.get("files", []) if isinstance(item, dict)]
        print(f"manifest={manifest_path}")
        print(f"restore_files={len(files)}")
        print(f"restored_snapshot={archive_path}")
        return 0
    finally:
        if session is not None:
            session.close()
        if created_api_key and args.delete_created_api_key:
            delete_temporary_api_key(env_id=args.env_id, region=args.region, key_id=created_api_key.key_id)
            print(f"deleted_api_key={created_api_key.key_id}")


def main() -> int:
    args = parse_args()
    if args.command == "backup":
        return command_backup(args)
    if args.command == "restore":
        return command_restore(args)
    if args.command == "check":
        return command_check(args)
    raise CloudBaseSyncError(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (CloudBaseSyncError, CloudBaseUploadError, requests.RequestException) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
