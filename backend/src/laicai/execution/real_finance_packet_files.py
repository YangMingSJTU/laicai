"""Private engineering review files, never an approval or business export grant.

Only a new leaf under an existing verified private parent may be created.
Failures retain every partial file; no existing directory or ACL is repaired.
"""

import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from laicai.execution import real_finance_packet_contract as contract
from laicai.platform import local_backup_files as private

RECEIPT_CONTRACT = "real-finance-review-files/v1"
MAX_BYTES = 16 * 1024 * 1024
_BLOCKERS = {
    "OPENING_SESSION_EVIDENCE_NOT_ESTABLISHED": "尚未建立实际开盘交易时段依据。",
    "ACTUAL_OPENING_PRICE_AND_AVAILABILITY_NOT_ESTABLISHED": "尚未建立实际开盘价及其可得时点。",
    "CORPORATE_ACTION_ASOF_COVERAGE_NOT_ESTABLISHED": "尚未建立按原时点核验的公司行动完整覆盖。",
    "EXECUTION_RULES_NOT_REVIEWED": "执行规则尚未完成独立审核。",
    "FINANCIAL_USE_REQUIRES_INDEPENDENT_EXACT_PAYLOAD_REVIEW": "金融用途仍须独立核对精确载荷。",
}


class FilesRejected(ValueError):
    def __init__(self):
        self.code = "REAL_FINANCE_PACKET_FILES_UNCONFIRMED"
        super().__init__(self.code)


def _require(value):
    if not value:
        raise FilesRejected()


def _now():
    return datetime.now(UTC)


def _clock(value):
    _require(type(value) is datetime and value.utcoffset() == timedelta(0))
    return value


def _clock_text(value):
    return _clock(value).isoformat(timespec="microseconds")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _md(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("`", "&#96;")
        .replace("|", "&#124;")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def review_bytes(packet, identifier):
    """A short index of original references; do not reproduce row prices here."""
    projection = packet.close_projection
    snapshot, publication = projection.snapshot, packet.source_publication
    calendar_receipt = packet.calendar_receipt
    capture = calendar_receipt.payload
    rows = projection.rows
    lines = [
        "# 金融来源工程待审资料",
        "",
        "此文件仅供私有工程复核。不是金融批准、真实执行依据或业务衍生导出许可。",
        "原行、精确日历收据、SDK解码stdout及原时钟完整保存在 candidate.json；"
        "本摘要不复刻逐行价格。",
        "读取与文件创建时钟另见 receipt.json，不写入候选内容ID。",
        "",
        "## 原始引用",
        "",
        "| 项目 | 原值 |",
        "| --- | --- |",
    ]
    values = (
        ("候选ID", identifier),
        ("品种", projection.subject.id),
        ("固定快照", snapshot.id),
        ("原view context", packet.selection.view_context),
        ("原观察水位", packet.selection.watermark),
        ("原发布ID", publication.id),
        ("发布类型", publication.kind),
        ("原决策日", snapshot.decision_date.isoformat()),
        ("原快照cutoff", snapshot.cutoff.isoformat()),
        ("原发布观察时点", publication.observed_at.isoformat()),
        ("原输入hash", snapshot.input_hash),
        ("原策略版本", packet.source_strategy.id),
        ("原代码hash", packet.source_strategy.code_hash),
        ("原日历ID", projection.calendar.id),
        ("精确日历收据ID", calendar_receipt.id),
        ("收据原日历ID", calendar_receipt.calendar_snapshot_id),
        ("收据原数据库登记时点（不是commit）", calendar_receipt.registered_at.isoformat()),
        ("日历原件证据级别", capture["evidence_level"]),
        ("SDK原请求范围", f"{capture['request_start']} — {capture['request_end']}"),
        ("SDK父进程原请求时点", capture["request_started_at"]),
        ("SDK父进程完整原接收时点", capture["received_at"]),
        ("SDK解码stdout原字节数", capture["stdout_bytes"]),
        ("SDK解码stdout原SHA256", capture["stdout_sha256"]),
        ("原metadata SHA256", capture["metadata_sha256"]),
        ("原成员数", len(rows)),
        ("原首末交易日", f"{rows[0].bar.trading_date} — {rows[-1].bar.trading_date}"),
        ("末行实际交易收盘", rows[-1].session_close_at.isoformat()),
        ("末行来源规则完成", rows[-1].source_completed_at.isoformat()),
        ("末行原接收时点", rows[-1].bar.received_at.isoformat()),
        ("末行候选available_at", rows[-1].available_at.isoformat()),
        ("原成交量单位", rows[-1].bar.volume_unit),
        ("原行情依据hash", rows[-1].bar.source_evidence.evidence_hash),
        ("原日历依据hash", projection.calendar.evidence.evidence_hash),
    )
    lines.extend(f"| {label} | {_md(value)} |" for label, value in values)
    lines.extend(
        [
            "",
            "## 仍未建立的依据",
            "",
            *[f"- {key}：{_BLOCKERS[key]}" for key in packet.blockers],
            "",
            "候选保留原发布类型与封存策略结果，不推定开盘日期／价格、支付或金融后续处理。",
            "实际交易收盘、来源规则完成和实际接收分别保留；候选available_at不授予金融准入。",
            "精确日历收据及SDK解码stdout已装入；它们不是上游网络wire原文。"
            "行情raw response未装入或定位，可得性只保留原行 received_at；"
            "公开文档仅保留引用hash，未重新打开。",
            "原访问、保留与用途限制继续适用；这些文件不改变数据能力、批准注册表或账户许可。",
            "",
        ]
    )
    raw = "\n".join(lines).encode("utf-8")
    _require(0 < len(raw) <= MAX_BYTES)
    return raw


def _write_bytes(path, raw):
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )
    try:
        stream = os.fdopen(descriptor, "wb")
    except BaseException:
        os.close(descriptor)
        raise
    with private._stream(stream):
        identity = private._opened_identity(stream.fileno())
        _require(stream.write(raw) == len(raw))
        stream.flush()
        os.fsync(stream.fileno())
        _require(private._opened_identity(stream.fileno()) == identity)
    _require(private._inspect(path) == identity)
    return identity


def write_review(packet, *, output: Path, read_started_at, read_completed_at):
    """Return only after all new private originals have been reopened and matched."""
    try:
        packet = contract.admit_candidate(packet)
        payload = contract.candidate_bytes(packet)
        identifier = _sha(payload)
        started, completed = _clock(read_started_at), _clock(read_completed_at)
        created = _clock(_now())
        _require(started <= completed <= created)
        _require(isinstance(output, Path) and output != Path(output.anchor))
        private._path(output)
        _require(output.resolve(strict=False) == output.absolute() and not output.exists())
        parent = output.parent
        parent_identity = private._inspect(parent, directory=True, protected=True)
        markdown = review_bytes(packet, identifier)
        root_identity = private._mkdir(output)
        total = 0
        file_identities = {}

        def check_root():
            _require(private._inspect(parent, directory=True, protected=True) == parent_identity)
            _require(private._inspect(output, directory=True, protected=True) == root_identity)

        def reopen(name):
            check_root()
            path = output / name
            identity = file_identities[name]
            _require(private._inspect(path) == identity)
            raw = private._read(path, maximum=MAX_BYTES)
            _require(private._inspect(path) == identity)
            check_root()
            return raw

        def publish(name, raw):
            nonlocal total
            check_root()
            _require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES)
            _require(total + len(raw) <= MAX_BYTES)
            destination = output / name
            _require(not destination.exists())
            file_identities[name] = _write_bytes(destination, raw)
            private._sync(output)
            actual = reopen(name)
            _require(actual == raw and _sha(actual) == _sha(raw))
            total += len(raw)
            check_root()
            return {"file": name, "bytes": len(raw), "sha256": _sha(raw)}

        candidate_record = publish("candidate.json", payload)
        review_record = publish("review.md", markdown)
        verified = _clock(_now())
        _require(created <= verified)
        receipt = {
            "contract": RECEIPT_CONTRACT,
            "status": "candidate_only",
            "candidate_id": identifier,
            "scope": "private_engineering_review_only",
            "financial_use": "not_approved_by_packet",
            "derived_business_export": "not_granted_by_packet",
            "read_clock_origin": "caller_supplied_reader_result",
            "read_started_at": _clock_text(started),
            "read_completed_at": _clock_text(completed),
            "write_started_at": _clock_text(created),
            "files_verified_at": _clock_text(verified),
            "receipt_prepared_at": _clock_text(verified),
            "files": {"candidate": candidate_record, "review": review_record},
        }
        receipt_raw = json.dumps(
            receipt, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")
        receipt_record = publish("receipt.json", receipt_raw)
        _require(
            {p.name for p in output.iterdir()} == {"candidate.json", "review.md", "receipt.json"}
        )
        for record, original in (
            (candidate_record, payload),
            (review_record, markdown),
            (receipt_record, receipt_raw),
        ):
            actual = reopen(record["file"])
            _require(actual == original and len(actual) == record["bytes"])
            _require(_sha(actual) == record["sha256"])
        reopened = contract.decode_candidate(reopen("candidate.json"))
        _require(contract.candidate_bytes(reopened) == payload)
        check_root()
        return {
            "status": "candidate_only",
            "candidate_id": identifier,
            "output": str(output),
            "receipt": receipt_record,
        }
    except FilesRejected:
        raise
    except Exception:
        raise FilesRejected() from None
