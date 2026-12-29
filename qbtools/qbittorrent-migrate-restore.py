#!/usr/bin/env python3
"""把 4.6.7 上已下载完成的种子迁回 5.3.0（默认全站全盘符，仅留 star-space 等不支持 5.3.0 客户端的站），
并通过 skip-hash 恢复 J 盘其他站的同种跨站辅种。

典型场景（J 盘数据丢失恢复 + 4.6.7 只作特殊客户端专用下载器）：
  1. 4.6.7 上除 star-space（星空，tracker star-space.net 限制客户端版本）等不支持 5.3.0 的站以外，
     所有已 100% 完成下载的种子（无论 J/K/Z 盘）都迁回 5.3.0 做种；--exclude-tracker 命中的种子留在 4.6.7。
  2. 迁移使用目标端 seedMode / skip_checking 秒做种（不重算哈希），且先核验磁盘文件真实存在、大小一致。
  3. 对恢复回 J 盘（--cross-anchor-prefix 默认 J:）的锚点内容，找出原 J 盘其他站点的副本种子，要求：
     - 相对路径（含根目录）与文件字节大小和已下载数据 100% 一致；
     - 磁盘上对应文件真实存在且大小匹配；
     - 当前没有在 5.3.0 正常做种，且 .torrent 的 announce 不命中 --exclude-tracker（不会把星空也搬到 5.3.0）；
     然后用各自的 .torrent（优先取 5.3.0 当前导出以保留最新 announce 地址，否则用离线导出备份）
     加 seedMode=true / skip_checking=true 恢复到 5.3.0，直接共用同一份数据跨站辅种。

安全设计：
  - 默认 dry-run 预演，只有显式传 --execute 才真正改动客户端。
  - 迁移单批种子时：先 pause 4.6.7 源种子（触发 tracker stopped 事件），再加入 5.3.0 并确认进入做种态；
    若目标端加入失败，自动 resume 回 4.6.7 继续做种，绝不两头同时在线汇报。
  - 4.6.7 上迁移成功的种子默认只保持暂停、不删除（数据保留）。传 --remove-from-source 才会在确认 5.3.0 做种成功后从 4.6.7 移除（deleteFiles=false）。
  - 目标端 5.3.0 状态查询一律按 hashes 分片（每片 50 个），绝不拉全量 /torrents/info（4 万种子约 89MB）。
  - 跨站辅种按批次小步添加（默认每批 20 个、批间间隔 3 秒），避免瞬间数千条 announce 打爆 tracker 限流。

用法示例：
  # 1) 预演（只读，输出可迁移清单、留在 4.6.7 的 star-space 种子和预计跨站辅种数）
  python qbtools/qbittorrent-migrate-restore.py

  # 2) 正式执行：迁移所有非 star-space 的已完成种子 + 恢复同种跨站辅种（源端迁移成功的保持暂停）
  python qbtools/qbittorrent-migrate-restore.py --execute

  # 3) 正式执行并清空 4.6.7 上已迁走的种子（deleteFiles=false 不删数据，4.6.7 只剩 star-space 和未下完的）
  python qbtools/qbittorrent-migrate-restore.py --execute --remove-from-source

  # 4) 只补跨站辅种（主种子此前已迁好并在 5.3.0 做种）
  python qbtools/qbittorrent-migrate-restore.py --execute --skip-main-migrate

  # 5) J 盘迁移时按类型分目录（Movies、TV、Anime、Godforbid、Games）
  python qbtools/qbittorrent-migrate-restore.py --execute --organize-j
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from qb_auth import QBClient  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INI_53 = Path(r"C:\CommonTools\qBittorrent_5.3.0_portable\Profile\qBittorrent\config\qBittorrent.ini")

SEEDING_STATES = ("uploading", "stalledUP", "queuedUP", "forcedUP")
DONE_STATES = SEEDING_STATES + ("stoppedUP", "pausedUP")
BAD_STATES = ("missingFiles", "error", "metaDL", "forcedMetaDL")
SOURCE_COMPLETE_STATES = DONE_STATES + ("checkingResumeData", "checkingDL")

QUERY_SHARD_SIZE = 50
MIN_POLL_ROUNDS = 3
DEFAULT_PLAN = REPO_ROOT / "pt_claim" / "logs" / "_dl_plan.json"
DEFAULT_J_META = REPO_ROOT / "pt_claim" / "logs" / "_jdrive_torrents.json"
DEFAULT_TORRENT_DIR = REPO_ROOT / "pt_claim" / "logs" / "_j_torrent_export"
DEFAULT_REPORT = REPO_ROOT / "outputs" / "migrate_restore_report.json"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------------------
# J 盘内容分类（保种价值清单与迁移脚本共用同一套规则，保证目录一致）
# ---------------------------------------------------------------------------

J_CATEGORY_DIRS = {
    "movies": "J:\\Movies",
    "tv": "J:\\TV",
    "anime": "J:\\Anime",
    "godforbid": "J:\\Godforbid",
    "games": "J:\\Games",
    "unsorted": "J:\\Unsorted",
}

ANIME_KEYWORDS = re.compile(
    r"(?:Ani-Raws|LoliHouse|Lilith-Raws|NC-Raws|喵萌|极影|诸神|幻樱|雪飘|VCB-Studio.*(?:BD|OVA)|"
    r"\[(?:GB|BIG5|简繁|简日|繁日)[^\]]*\])",
    re.IGNORECASE,
)
TV_STRONG = re.compile(
    r"(?:\bS\d{1,2}(?:\s*[-~]\s*S?\d{1,2})?\b|\bE\d{2}(?:\s*[-~]\s*E?\d{2})?\b|Season\s*\d+|第[0-9一二三四五六七八九十百]+[季集])",
    re.IGNORECASE,
)
VIDEO_EXT = re.compile(r"\.(?:mkv|mp4|ts|avi)$", re.IGNORECASE)
RELEASE_HINT = re.compile(r"(?:BluRay|WEB-?DL|WEBRip|DVDRip|BDRip|REMUX|2160p|1080p|4K|HDTV)", re.IGNORECASE)


def classify_category_key(save_path: str, name: str, files: list) -> str:
    """返回分类 key（J_CATEGORY_DIRS 的键）。files 为 [(相对路径, 大小)] 或 qB files API 项。"""
    sp = str(save_path or "").replace("/", "\\").lower()
    # 原有独立目录优先尊重原归属，避免把 Godforbid/Games 误判成普通电影
    if sp.startswith("j:\\godforbid"):
        return "godforbid"
    if sp.startswith("j:\\games"):
        return "games"

    norm_files = []
    for f in files or []:
        if isinstance(f, dict):
            rel, sz = str(f.get("name") or ""), int(f.get("size") or 0)
        else:
            rel, sz = str(f[0]), int(f[1])
        norm_files.append((rel.replace("\\", "/"), sz))

    name_s = str(name or "")
    anime = bool(ANIME_KEYWORDS.search(name_s))
    # 排除 sample 片段；BDMV/STREAM 下的 m2ts 是蓝光原盘目录，不算剧集多文件
    main_vids = [
        rel for rel, _ in norm_files
        if VIDEO_EXT.search(rel)
        and "sample" not in rel.lower()
        and "bdmv/stream" not in rel.lower()
        and ".m2ts" not in rel.lower()
    ]
    is_tv_by_files = len(main_vids) >= 4 or (len(main_vids) >= 2 and bool(TV_STRONG.search(name_s)))
    is_tv_by_name = bool(TV_STRONG.search(name_s)) and len(main_vids) >= 1

    has_bdmv = any("bdmv/" in ("/" + rel.lower()) for rel, _ in norm_files)

    if anime:
        return "anime"
    if is_tv_by_files or is_tv_by_name:
        return "tv"
    if has_bdmv:
        # 蓝光原盘文件夹（BDMV/STREAM）：名称带 Sxx/Season 等特征才归剧集，否则归电影
        return "tv" if TV_STRONG.search(name_s) else "movies"
    if norm_files and (main_vids or RELEASE_HINT.search(name_s)):
        return "movies"
    return "unsorted"


def planned_j_location(source_save_path: str, orig_save_path: str, name: str, files) -> str:
    """--organize-j 下计算目标 save_path：仅处理 J 盘源种子，非 J 盘原样返回。

    orig_save_path 来自原 J 盘元数据快照（优先），用于识别原本在 J:\\Godforbid、J:\\Games 的条目。
    files 为 [(相对路径, 大小)] 或 qB files API 项。
    """
    cur_sp = str(source_save_path or "")
    orig_sp = str(orig_save_path or "") or cur_sp
    if not cur_sp.upper().startswith("J:") and not orig_sp.upper().startswith("J:"):
        return cur_sp
    return J_CATEGORY_DIRS[classify_category_key(orig_sp, name, files)]


# ---------------------------------------------------------------------------
# bencode / .torrent 解析（纯函数，便于单测）
# ---------------------------------------------------------------------------

def bdecode(buf: bytes):
    """解码 bencode，返回 Python 对象；字典键保持 bytes。"""
    def _parse(pos):
        if pos >= len(buf):
            raise ValueError("bencode 意外结束")
        c = buf[pos:pos + 1]
        if c == b"i":
            end = buf.index(b"e", pos)
            return int(buf[pos + 1:end]), end + 1
        if c == b"l":
            pos += 1
            items = []
            while buf[pos:pos + 1] != b"e":
                val, pos = _parse(pos)
                items.append(val)
            return items, pos + 1
        if c == b"d":
            pos += 1
            out = {}
            while buf[pos:pos + 1] != b"e":
                k, pos = _parse(pos)
                v, pos = _parse(pos)
                out[k] = v
            return out, pos + 1
        end = buf.index(b":", pos)
        length = int(buf[pos:end])
        start = end + 1
        return buf[start:start + length], start + length

    obj, end_pos = _parse(0)
    if end_pos != len(buf):
        # qB export 的 .torrent 可能带尾部空白？标准 bencode 不应有，宽容但要求剩余全是空白
        if buf[end_pos:].strip():
            raise ValueError("bencode 存在多余尾部数据")
    return obj


def bencode(obj) -> bytes:
    """编码 bencode，dict 键按字节序排序（用于由 info 字典重算 infohash）。"""
    if isinstance(obj, int):
        return b"i" + str(obj).encode("ascii") + b"e"
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return str(len(raw)).encode("ascii") + b":" + raw
    if isinstance(obj, (bytes, bytearray)):
        return str(len(obj)).encode("ascii") + b":" + bytes(obj)
    if isinstance(obj, list):
        return b"l" + b"".join(bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        norm = {}
        for k, v in obj.items():
            key = k.encode("utf-8") if isinstance(k, str) else bytes(k)
            norm[key] = v
        parts = []
        for key in sorted(norm):
            parts.append(bencode(key) + bencode(norm[key]))
        return b"d" + b"".join(parts) + b"e"
    raise TypeError(f"不支持的 bencode 类型: {type(obj)}")


def torrent_info_hash_and_info(torrent_bytes: bytes) -> tuple[str, dict]:
    doc = bdecode(torrent_bytes)
    if not isinstance(doc, dict) or b"info" not in doc:
        raise ValueError("不是有效的 .torrent（缺少 info 字段）")
    info = doc[b"info"]
    ih = hashlib.sha1(bencode(info)).hexdigest()
    return ih, info


def _decode_text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _is_pad_file(entry: dict) -> bool:
    attr = entry.get(b"attr", b"")
    if isinstance(attr, bytes) and b"p" in attr:
        return True
    paths = entry.get(b"path.utf-8") or entry.get(b"path") or []
    return any((p if isinstance(p, bytes) else str(p).encode("utf-8")).startswith(b".pad") for p in paths)


def torrent_announce_urls(torrent_bytes: bytes) -> list[str]:
    """提取 .torrent 中的 announce 与 announce-list 所有 tracker URL。"""
    doc = bdecode(torrent_bytes)
    urls: list[str] = []
    ann = doc.get(b"announce") if isinstance(doc, dict) else None
    if isinstance(ann, bytes) and ann:
        urls.append(_decode_text(ann))
    if isinstance(doc, dict):
        for tier in doc.get(b"announce-list") or []:
            if isinstance(tier, list):
                urls.extend(_decode_text(u) for u in tier if isinstance(u, bytes) and u)
            elif isinstance(tier, bytes) and tier:
                urls.append(_decode_text(tier))
    return urls


def tracker_excluded(urls, patterns) -> bool:
    """判断 tracker URL 列表是否命中排除关键词（大小写不敏感的子串匹配）。"""
    pats = [p.strip().lower() for p in (patterns or []) if p and p.strip()]
    if not pats:
        return False
    hay = " ".join(str(u).lower() for u in urls)
    return any(p in hay for p in pats)


def torrent_qb_file_map(info: dict) -> dict[str, int]:
    """按 qB 默认 Original 布局，计算 .torrent 在 save_path 下的 {posix相对路径: 字节大小}。"""
    root_raw = info.get(b"name.utf-8") or info.get(b"name") or b""
    root = _decode_text(root_raw).replace("\\", "/").strip("/")
    out: dict[str, int] = {}
    if b"files" in info:
        for entry in info[b"files"]:
            if _is_pad_file(entry):
                continue
            parts_raw = entry.get(b"path.utf-8") or entry.get(b"path") or []
            rel = "/".join(_decode_text(p).replace("\\", "/").strip("/") for p in parts_raw)
            rel_path = f"{root}/{rel}" if root else rel
            out[rel_path] = int(entry[b"length"])
    else:
        out[root] = int(info[b"length"])
    return out


def qb_files_map(files_json: list) -> dict[str, int]:
    """把 /api/v2/torrents/files 返回值转成 {相对 save_path 的 posix 路径: size}。"""
    return {str(f["name"]).replace("\\", "/"): int(f["size"]) for f in files_json}


def _safe_full_path(save_path: str, rel_posix: str) -> str | None:
    """拼接 save_path 与种子相对路径，防目录穿越；返回规范化绝对路径。"""
    rel = rel_posix.replace("\\", "/")
    parts = [p for p in rel.split("/") if p and p != "."]
    if not parts or any(p == ".." or ":" in p for p in parts):
        return None
    base = os.path.normpath(os.path.abspath(save_path))
    full = os.path.normpath(os.path.join(base, *parts))
    try:
        if os.path.commonpath([base, full]) != base:
            return None
    except ValueError:
        return None
    return full


def verify_files_on_disk(save_path: str, file_map: dict[str, int],
                         stat_cache: dict | None = None) -> tuple[bool, list[str]]:
    """核对 save_path 下每个文件都存在且大小一致，返回 (是否全通过, 问题示例列表)。"""
    problems: list[str] = []
    for rel, size in file_map.items():
        full = _safe_full_path(save_path, rel)
        if not full:
            problems.append(f"非法路径 {rel[:60]}")
            continue
        key = (full, int(size))
        if stat_cache is not None and key in stat_cache:
            ok = stat_cache[key]
        else:
            try:
                ok = os.path.getsize(full) == int(size)
            except OSError:
                ok = False
            if stat_cache is not None:
                stat_cache[key] = ok
        if not ok:
            problems.append(f"缺失或大小不符: {rel[:60]}")
        if len(problems) >= 5:
            break
    return (not problems), problems


# ---------------------------------------------------------------------------
# qB WebAPI 辅助（分片查询、删除收敛、跳过校验重加）
# ---------------------------------------------------------------------------

def chunked(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def is_ok(resp) -> bool:
    return 200 <= resp.status_code < 300


def query_states(client: QBClient, hashes, shard_size: int = QUERY_SHARD_SIZE,
                 retries: int = 3) -> dict[str, dict]:
    """按 hashes 分片精确查询，绝不拉全量 info。返回 {hash: torrent_info}。"""
    hashes = [h.lower() for h in hashes]
    states: dict[str, dict] = {}
    for shard in chunked(hashes, shard_size):
        last_err = None
        for attempt in range(retries):
            try:
                r = client.get("/api/v2/torrents/info", params={"hashes": "|".join(shard)})
                if not is_ok(r):
                    raise RuntimeError(f"HTTP {r.status_code} {r.text[:120]}")
                for t in r.json():
                    states[t["hash"].lower()] = t
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                if attempt < retries - 1:
                    time.sleep(1.0 * (attempt + 1))
        if last_err is not None:
            raise RuntimeError(f"状态查询失败（重试 {retries} 次）: {last_err}")
    return states


def wait_hashes_absent(client: QBClient, hashes, timeout: float = 60) -> set[str]:
    """等待 libtorrent 真正移除种子；返回仍残留的 hash 集合。"""
    pending = set(h.lower() for h in hashes)
    deadline = time.time() + timeout
    rounds = 0
    while pending:
        states = query_states(client, sorted(pending))
        pending = pending & set(states)
        rounds += 1
        if not pending or (rounds >= MIN_POLL_ROUNDS and time.time() >= deadline):
            break
        time.sleep(1.0)
    return pending


def parse_add_reply(resp) -> tuple[bool, str]:
    body = resp.text.strip()
    if resp.status_code == 409:
        return False, "HTTP 409（同 hash 可能尚未删完）"
    if not is_ok(resp):
        return False, f"HTTP {resp.status_code} {body[:120]}"
    if not body.startswith("{"):
        if body.startswith("Err"):
            return False, f"服务端拒绝: {body[:120]}"
        return True, "ok"
    try:
        data = json.loads(body)
    except ValueError:
        return True, "ok"
    added = data.get("success_count", 0)
    pending = data.get("pending_count", 0)
    if not added and not pending:
        return False, f"未添加（failure_count={data.get('failure_count', 0)}）"
    return True, f"success={added} pending={pending}"


def normalize_tags(raw) -> str:
    if isinstance(raw, list):
        parts = [str(x).strip() for x in raw if str(x).strip()]
    else:
        parts = [p.strip() for p in str(raw or "").split(",") if p.strip()]
    return ",".join(parts)


def read_ini_token(ini_path: Path) -> str:
    if not ini_path or not Path(ini_path).exists():
        return ""
    m = re.search(r"^APIKey=(qbt_\S+)", Path(ini_path).read_text(encoding="utf-8", errors="ignore"), re.M)
    return m.group(1) if m else ""


def export_torrent_bytes(client: QBClient, hash_hex: str, torrent_dir: Path | None = None) -> bytes:
    """优先从指定 qB 实例 export .torrent（保留最新 tracker 地址）；失败回退本地导出目录。"""
    try:
        r = client.get("/api/v2/torrents/export", params={"hash": hash_hex})
        if is_ok(r) and r.content[:1] == b"d":
            ih, _ = torrent_info_hash_and_info(r.content)
            if ih == hash_hex.lower():
                return r.content
    except Exception:
        pass
    if torrent_dir:
        fp = Path(torrent_dir) / f"{hash_hex.lower()}.torrent"
        if fp.exists():
            raw = fp.read_bytes()
            ih, _ = torrent_info_hash_and_info(raw)
            if ih == hash_hex.lower():
                return raw
    raise RuntimeError(f"无法取得匹配 hash={hash_hex[:12]} 的 .torrent 文件")


def add_seed_mode_torrent(client: QBClient, torrent_bytes: bytes, save_path: str,
                          tags: str = "", category: str = "",
                          valid_categories: set | None = None,
                          extra_tag: str = "") -> tuple[bool, str]:
    params = {
        "savepath": save_path,
        "seedMode": "true",
        "skip_checking": "true",
        "contentLayout": "Original",
        "paused": "false",
        "stopped": "false",
        "autoTMM": "false",
    }
    tag_list = [t for t in normalize_tags(tags).split(",") if t]
    if extra_tag and extra_tag not in tag_list:
        tag_list.append(extra_tag)
    if tag_list:
        params["tags"] = ",".join(tag_list)
    if category and (valid_categories is None or category in valid_categories):
        params["category"] = category
    files = {"torrents": ("seed.torrent", torrent_bytes, "application/x-bittorrent")}
    r = client.post("/api/v2/torrents/add", data=params, files=files)
    return parse_add_reply(r)


def source_pause(client: QBClient, hashes) -> None:
    hashes_str = "|".join(h.lower() for h in hashes)
    if not hashes_str:
        return
    r = client.post("/api/v2/torrents/pause", data={"hashes": hashes_str})
    if r.status_code == 404:
        client.post("/api/v2/torrents/stop", data={"hashes": hashes_str})


def source_resume(client: QBClient, hashes) -> None:
    hashes_str = "|".join(h.lower() for h in hashes)
    if not hashes_str:
        return
    r = client.post("/api/v2/torrents/resume", data={"hashes": hashes_str})
    if r.status_code == 404:
        client.post("/api/v2/torrents/start", data={"hashes": hashes_str})


def is_source_paused(info: dict) -> bool:
    st = info.get("state", "")
    return st.startswith("paused") or st.startswith("stopped") or info.get("upspeed", 1) == 0


def verify_target_seeding(client: QBClient, hashes, timeout: float = 180) -> dict[str, tuple[bool, str]]:
    """整批共享时间窗口轮询目标端种子状态，直到进入做种态且进度 100%。"""
    pending = set(h.lower() for h in hashes)
    verdicts: dict[str, tuple[bool, str]] = {}
    last_state: dict[str, str] = {}
    deadline = time.time() + timeout
    rounds = 0
    while pending:
        try:
            states = query_states(client, sorted(pending))
        except Exception as exc:
            print(f"  [警告] 目标状态查询异常（继续等待）: {exc}")
            time.sleep(2.0)
            continue
        for h in list(pending):
            t = states.get(h)
            if not t:
                continue
            st = t.get("state", "")
            last_state[h] = st
            if st in BAD_STATES:
                verdicts[h] = (False, f"目标状态异常 {st}")
                pending.discard(h)
            elif st in DONE_STATES and (t.get("progress", 0) >= 1.0 or t.get("amount_left", 1) == 0):
                verdicts[h] = (True, st)
                pending.discard(h)
        rounds += 1
        if not pending or (rounds >= MIN_POLL_ROUNDS and time.time() >= deadline):
            break
        time.sleep(2.0)
    for h in pending:
        verdicts[h] = (False, f"超时未进入做种态（最后状态 {last_state.get(h, '未出现')}）")
    return verdicts


# ---------------------------------------------------------------------------
# 业务规划：挑选待迁种子与跨站辅种匹配
# ---------------------------------------------------------------------------

def collect_source_candidates(source_client: QBClient, plan_hashes: set[str],
                              extra_hashes: set[str], drive_prefix: str) -> tuple[list[dict], list[str]]:
    """返回 (源端候选种子列表, 计划内但不在源端的 hash 列表)。默认 drive_prefix 为空即全选源端种子。"""
    # 源端 4.6.7 种子量很小（百级），全量 info 开销极低；目标端 5.3.0 绝不全量拉。
    all_src = source_client.get("/api/v2/torrents/info").json()
    prefix = drive_prefix.strip().upper()

    selected = {}
    for t in all_src:
        h = t["hash"].lower()
        in_plan = h in plan_hashes or h in extra_hashes
        on_drive = (not prefix) or str(t.get("save_path") or "").upper().startswith(prefix)
        if in_plan or on_drive:
            selected[h] = t
    missing = sorted((plan_hashes | extra_hashes) - set(selected))
    return sorted(selected.values(), key=lambda t: t["hash"]), missing


def split_source_by_progress(source_torrents: list[dict], exclude_trackers=()) -> tuple[list[dict], list[dict], list[dict]]:
    """分成 (待迁移已完成, 未完成/异常, 因 tracker 排除而保留在源端的) 三组。"""
    ready, incomplete, excluded_keep = [], [], []
    for t in source_torrents:
        if tracker_excluded([t.get("tracker") or ""], exclude_trackers):
            excluded_keep.append(t)
            continue
        st = t.get("state", "")
        is_done = (t.get("progress", 0) >= 1.0 or t.get("amount_left", 1) == 0) and st not in ("missingFiles", "error", "checkingDL")
        (ready if is_done else incomplete).append(t)
    return ready, incomplete, excluded_keep


def build_j_signature_index(j_meta: list[dict]) -> dict[tuple, list[dict]]:
    """按内层文件签名（去掉根目录后的 {相对路径: size} 排序元组）索引原 J 盘种子。"""
    index: dict[tuple, list[dict]] = defaultdict(list)
    for x in j_meta:
        files = x.get("files") or []
        if not files:
            continue
        sig = tuple(sorted((str(f[0]).replace("\\", "/").lstrip("./"), int(f[1])) for f in files))
        index[sig].append(x)
    return index


def inner_map_of(anchor_map: dict[str, int]) -> dict[str, int]:
    """把含根目录的相对路径映射转成去根目录的内层映射（单文件/多文件通用）。"""
    keys = list(anchor_map)
    if keys and all("/" in k for k in keys):
        root = keys[0].split("/")[0]
        if all(k.startswith(root + "/") for k in keys):
            return {k[len(root) + 1:]: v for k, v in anchor_map.items()}
    return dict(anchor_map)


def match_anchor_siblings(anchor_hash: str, anchor_map: dict[str, int], save_path: str,
                          sig_index: dict[tuple, list[dict]], protected_hashes: set[str],
                          torrent_bytes_loader, stat_cache: dict,
                          exclude_trackers=(), disk_check_path: str | None = None) -> tuple[list[dict], dict]:
    """为一个已核验落盘的锚点种子匹配可安全 skip-hash 的同内容跨站副本。

    只接受 `sibling_qb_map == anchor_map`（含根目录的全路径+大小完全一致），
    且 announce 不命中 exclude_trackers（如 star-space），磁盘 stat 全部通过。
    """
    inner = inner_map_of(anchor_map)
    sig = tuple(sorted(inner.items()))
    candidates = sig_index.get(sig, [])
    matched = []
    stats = {"candidates_same_inner": len(candidates), "layout_mismatch": 0,
             "disk_mismatch": 0, "protected_skip": 0, "tracker_excluded": 0}
    seen = set()
    for c in candidates:
        ch = c["hash"].lower()
        if ch in seen:
            continue
        seen.add(ch)
        if ch == anchor_hash.lower() or ch in protected_hashes:
            stats["protected_skip"] += 1
            continue
        if tracker_excluded(c.get("tracker_hosts") or [], exclude_trackers):
            stats["tracker_excluded"] += 1
            continue
        try:
            raw = torrent_bytes_loader(ch)
            if tracker_excluded(torrent_announce_urls(raw), exclude_trackers):
                stats["tracker_excluded"] += 1
                continue
            ih, info = torrent_info_hash_and_info(raw)
            if ih != ch:
                stats["layout_mismatch"] += 1
                continue
            sib_map = torrent_qb_file_map(info)
        except Exception:
            stats["layout_mismatch"] += 1
            continue
        if sib_map != anchor_map:
            stats["layout_mismatch"] += 1
            continue
        ok_disk, _ = verify_files_on_disk(disk_check_path or save_path, sib_map, stat_cache)
        if not ok_disk:
            stats["disk_mismatch"] += 1
            continue
        matched.append({
            "hash": ch,
            "name": c.get("name") or info.get(b"name", b"").decode("utf-8", errors="replace"),
            "tags": normalize_tags(c.get("tags")),
            "save_path": save_path,
            "file_map": sib_map,
        })
    return matched, stats


def is_healthy_seeding(info: dict) -> bool:
    """是否已在客户端正常做种（100% 进度且处于做种相关状态）。"""
    if not info or info.get("state") not in DONE_STATES:
        return False
    return info.get("progress", 0) >= 1.0 or info.get("amount_left", 1) == 0


# ---------------------------------------------------------------------------
# 执行：主种子迁移 & 跨站辅种恢复
# ---------------------------------------------------------------------------

def _has_existing_targets(save_path: str, file_map: dict[str, int]) -> bool:
    return any(full and os.path.exists(full) for full in (_safe_full_path(save_path, rel) for rel in file_map))


def set_location_and_wait(client: QBClient, h: str, target_dir: str, amap: dict[str, int],
                          timeout: float = 180, stat_cache: dict | None = None) -> tuple[bool, str]:
    """调用 setLocation 让 qB 移动文件到 target_dir，确认状态稳定且磁盘文件大小匹配。"""
    try:
        r = client.post("/api/v2/torrents/setLocation", data={"hashes": h.lower(), "location": target_dir})
        if not is_ok(r):
            return False, f"setLocation HTTP {r.status_code}"
    except Exception as exc:
        return False, f"setLocation 异常: {exc}"

    target_norm = target_dir.replace("/", "\\").rstrip("\\").lower()
    deadline = time.time() + timeout
    last_info: dict = {}
    while time.time() < deadline:
        cur = query_states(client, [h]).get(h.lower())
        if cur:
            last_info = cur
            sp_norm = str(cur.get("save_path") or "").replace("/", "\\").rstrip("\\").lower()
            st = cur.get("state", "")
            if sp_norm == target_norm and st != "moving" and not st.startswith("checking") and cur.get("progress", 0) >= 1.0:
                ok_disk, _ = verify_files_on_disk(target_dir, amap, stat_cache if stat_cache is not None else {})
                if ok_disk:
                    return True, target_dir
        time.sleep(2.0)
    return False, f"移动超时或落盘核验未过（最后状态 {last_info.get('state', '未知')}，路径 {last_info.get('save_path', '')}）"


def migrate_one_batch(ready_items: list[dict], source_client: QBClient, target_client: QBClient,
                      torrent_dir: Path | None, valid_categories: set,
                      extra_tag: str, remove_from_source: bool,
                      verify_timeout: float, organize_j: bool = False,
                      orig_save_map: dict[str, str] | None = None,
                      moved_roots: set[str] | None = None) -> dict:
    """迁移一批主种子。返回 {migrated: {h: info}, failed: {h: reason}, skipped: {h: reason}}。"""
    hashes = [t["hash"].lower() for t in ready_items]
    src_fresh = query_states(source_client, hashes)
    target_cur = query_states(target_client, hashes)

    todo, already_ok, skipped = [], [], {}
    for t in ready_items:
        h = t["hash"].lower()
        cur = src_fresh.get(h)
        if not cur:
            skipped[h] = "源端种子已消失"
            continue
        if cur.get("progress", 0) < 1.0 and cur.get("amount_left", 1) != 0:
            skipped[h] = f"源端尚未完成（progress={cur.get('progress', 0):.3f}）"
            continue
        tt = target_cur.get(h)
        if tt and tt.get("state") in DONE_STATES and (tt.get("progress", 0) >= 1.0 or tt.get("amount_left", 1) == 0):
            already_ok.append(h)
        else:
            todo.append(t)

    # 若目标端已健康做种，但源端还在跑：先暂停源端避免双端同时汇报
    if already_ok:
        source_pause(source_client, already_ok)

    migrated: dict[str, dict] = {}
    failed: dict[str, str] = {}
    if todo:
        todo_hashes = [t["hash"].lower() for t in todo]
        # 1) 先导出源端 .torrent（内存缓存），再暂停源端
        torrent_payloads: dict[str, bytes] = {}
        for t in todo:
            h = t["hash"].lower()
            try:
                torrent_payloads[h] = export_torrent_bytes(source_client, h, torrent_dir)
            except Exception as exc:
                skipped[h] = f"导出 .torrent 失败: {exc}"
        todo = [t for t in todo if t["hash"].lower() in torrent_payloads]
        todo_hashes = [t["hash"].lower() for t in todo]

        if todo_hashes:
            source_pause(source_client, todo_hashes)
            # 等待源端确实停止上传/汇报
            pause_deadline = time.time() + 30
            while time.time() < pause_deadline:
                cur = query_states(source_client, todo_hashes)
                if all(is_source_paused(v) for v in cur.values() if v):
                    break
                time.sleep(1.0)

            # 1.5) --organize-j：对源端在 J 盘的已完成种子先归位到分类目录，并核验磁盘文件
            if organize_j and todo:
                move_cache: dict = {}
                moved_roots = moved_roots if moved_roots is not None else set()
                still_todo = []
                for t in todo:
                    h = t["hash"].lower()
                    src_sp = str(t.get("save_path") or "")
                    orig_sp = (orig_save_map or {}).get(h, "")
                    try:
                        _, info = torrent_info_hash_and_info(torrent_payloads[h])
                        fmap = torrent_qb_file_map(info)
                    except Exception as exc:
                        failed[h] = f"解析 .torrent 文件表失败，未移动: {exc}"
                        source_resume(source_client, [h])
                        continue
                    new_sp = planned_j_location(src_sp, orig_sp, t.get("name") or "", list(fmap.items()))
                    if new_sp.replace("\\", "/").rstrip("/").lower() != src_sp.replace("\\", "/").rstrip("/").lower():
                        # 防同名根目录相互覆盖：与已规划目录冲突，或磁盘上已有同名但大小不符的文件时不搬动
                        root_key = (new_sp.lower(), (next(iter(fmap)).split("/")[0] if fmap else h))
                        conflict = root_key in moved_roots
                        if not conflict:
                            probe_disk: dict = {}
                            pre_ok, _ = verify_files_on_disk(new_sp, fmap, probe_disk)
                            conflict = (not pre_ok) and _has_existing_targets(new_sp, fmap)
                        if conflict:
                            failed[h] = f"目标目录 {new_sp} 存在同名根目录冲突，已留源端暂停保护"
                            source_resume(source_client, [h])
                            continue
                        ok_mv, mv_msg = set_location_and_wait(source_client, h, new_sp, fmap, timeout=verify_timeout, stat_cache=move_cache)
                        if not ok_mv:
                            failed[h] = f"归位到 {new_sp} 失败: {mv_msg}"
                            source_resume(source_client, [h])
                            continue
                        moved_roots.add(root_key)
                    t["save_path"] = new_sp
                    still_todo.append(t)
                todo = still_todo
                todo_hashes = [t["hash"].lower() for t in todo]

            # 2) 目标端若残留同名 hash（如旧的 missingFiles），先 deleteFiles=false 删除并等收敛
            existing_on_target = [h for h in todo_hashes if h in target_cur]
            if existing_on_target:
                r_del = target_client.post("/api/v2/torrents/delete",
                                           data={"hashes": "|".join(existing_on_target), "deleteFiles": "false"})
                if is_ok(r_del):
                    leftover = wait_hashes_absent(target_client, existing_on_target, timeout=60)
                    if leftover:
                        for h in leftover:
                            failed[h] = "目标端旧种子删除超时未收敛"
                        todo = [t for t in todo if t["hash"].lower() not in leftover]

            # 3) 逐个加 seedMode 到目标端
            for t in todo:
                h = t["hash"].lower()
                ok, msg = add_seed_mode_torrent(
                    target_client, torrent_payloads[h], t["save_path"],
                    tags=t.get("tags"), category=t.get("category") or "",
                    valid_categories=valid_categories, extra_tag=extra_tag,
                )
                if not ok:
                    failed[h] = f"目标端 add 被拒: {msg}"
                time.sleep(0.2)

            # 4) 统一等待进入做种态
            added_hashes = [t["hash"].lower() for t in todo if t["hash"].lower() not in failed]
            verdicts = verify_target_seeding(target_client, added_hashes, timeout=verify_timeout) if added_hashes else {}
            for h, (ok, msg) in verdicts.items():
                if ok:
                    migrated[h] = query_states(target_client, [h]).get(h, {"hash": h})
                else:
                    failed[h] = msg

            # 5) 失败回滚：恢复 4.6.7 继续做种
            rollback = list(failed)
            if rollback:
                source_resume(source_client, rollback)
                print(f"  [回滚] {len(rollback)} 个迁移失败种子已恢复在 4.6.7 继续运行")

            # 6) 成功后是否从源端移除（不删数据）
            if remove_from_source and migrated:
                done_hashes = list(migrated)
                r_rm = source_client.post("/api/v2/torrents/delete",
                                          data={"hashes": "|".join(done_hashes), "deleteFiles": "false"})
                if is_ok(r_rm):
                    wait_hashes_absent(source_client, done_hashes, timeout=60)

    for h in already_ok:
        migrated[h] = query_states(target_client, [h]).get(h, {"hash": h, "save_path": next(t["save_path"] for t in ready_items if t["hash"].lower() == h)})

    return {"migrated": migrated, "failed": failed, "skipped": skipped}


def restore_cross_seeds(anchor_maps: dict[str, tuple[str, dict[str, int]]],
                        protected_hashes: set[str], sig_index: dict[tuple, list[dict]],
                        target_client: QBClient, torrent_dir: Path | None,
                        valid_categories: set, extra_tag: str,
                        cross_batch_size: int, batch_delay: float,
                        verify_timeout: float, max_cross_seed: int = 0,
                        exclude_trackers=()) -> dict:
    """规划并分批执行跨站辅种 skip-hash 恢复。"""
    stat_cache: dict = {}

    def load_bytes_for_plan(ch: str) -> bytes:
        # 规划阶段优先读本地已导出的 .torrent（快且不打扰 5.3.0）；没有再问 5.3.0 要
        fp = Path(torrent_dir) / f"{ch}.torrent" if torrent_dir else None
        if fp and fp.exists():
            return fp.read_bytes()
        return export_torrent_bytes(target_client, ch, None)

    claimed: set[str] = set()
    planned: list[dict] = []
    total_match_stats = defaultdict(int)

    # 为稳定顺序按锚点 hash 排序
    for ah in sorted(anchor_maps):
        save_path, amap = anchor_maps[ah]
        matched, st = match_anchor_siblings(
            ah, amap, save_path, sig_index,
            protected_hashes | claimed, load_bytes_for_plan, stat_cache,
            exclude_trackers=exclude_trackers,
        )
        for k, v in st.items():
            total_match_stats[k] += v
        for item in matched:
            ch = item["hash"]
            if ch in claimed:
                continue
            claimed.add(ch)
            planned.append(item)

    if max_cross_seed > 0:
        planned = planned[:max_cross_seed]

    summary = {
        "planned": len(planned),
        "restored": 0,
        "already_seeding_skipped": 0,
        "failed": {},
        "match_stats": dict(total_match_stats),
    }
    if not planned:
        return summary

    for batch in chunked(planned, max(1, cross_batch_size)):
        hashes = [x["hash"] for x in batch]
        try:
            cur_states = query_states(target_client, hashes)
        except Exception as exc:
            for h in hashes:
                summary["failed"][h] = f"查询状态失败: {exc}"
            continue

        to_do = []
        for item in batch:
            h = item["hash"]
            cur = cur_states.get(h)
            if cur and cur.get("state") in DONE_STATES and (cur.get("progress", 0) >= 1.0 or cur.get("amount_left", 1) == 0):
                summary["already_seeding_skipped"] += 1
                continue
            # 执行前再核对一次磁盘文件大小（防止外部变动后被 skip-hash 误判完成）
            ok_disk, problems = verify_files_on_disk(item["save_path"], item["file_map"], stat_cache)
            if not ok_disk:
                summary["failed"][h] = f"磁盘文件校验未通过: {'; '.join(problems[:2])}"
                continue
            to_do.append((item, cur))

        batch_hashes = [it["hash"] for it, _ in to_do]
        # 先从目标端导出仍存在的 .torrent（保留最新 tracker/passkey），不存在则用本地备份
        payloads: dict[str, bytes] = {}
        for item, cur in to_do:
            h = item["hash"]
            try:
                if cur is not None:
                    payloads[h] = export_torrent_bytes(target_client, h, torrent_dir)
                else:
                    fp = Path(torrent_dir) / f"{h}.torrent" if torrent_dir else None
                    payloads[h] = fp.read_bytes() if fp and fp.exists() else export_torrent_bytes(target_client, h, None)
            except Exception as exc:
                summary["failed"][h] = f"获取 .torrent 失败: {exc}"

        batch_hashes = [h for h in batch_hashes if h in payloads]
        if batch_hashes:
            # 目标端残留（missingFiles 等）先删除（不删数据），等待收敛后重加
            existing = [h for h in batch_hashes if h in cur_states]
            if existing:
                r_del = target_client.post("/api/v2/torrents/delete",
                                           data={"hashes": "|".join(existing), "deleteFiles": "false"})
                if is_ok(r_del):
                    leftover = wait_hashes_absent(target_client, existing, timeout=60)
                    for h in leftover:
                        summary["failed"][h] = "目标端旧种子删除超时未收敛"
                    batch_hashes = [h for h in batch_hashes if h not in leftover]

            to_verify = []
            for item in batch:
                h = item["hash"]
                if h not in batch_hashes:
                    continue
                cur = cur_states.get(h) or {}
                ok, msg = add_seed_mode_torrent(
                    target_client, payloads[h], item["save_path"],
                    tags=cur.get("tags") or item["tags"],
                    category=cur.get("category") or "",
                    valid_categories=valid_categories, extra_tag=extra_tag,
                )
                if not ok:
                    summary["failed"][h] = f"add 被拒: {msg}"
                else:
                    to_verify.append(h)
                time.sleep(0.15)

            verdicts = verify_target_seeding(target_client, to_verify, timeout=verify_timeout) if to_verify else {}
            for h, (ok, msg) in verdicts.items():
                if ok:
                    summary["restored"] += 1
                else:
                    summary["failed"][h] = msg

        print(f"  [辅种进度] 累计已恢复 {summary['restored']} / 计划 {summary['planned']}（本批失败累计 {len(summary['failed'])}）", flush=True)
        if batch_delay > 0:
            time.sleep(batch_delay)

    return summary


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="4.6.7 已下载种子迁回 5.3.0 + 同种跨站辅种 skip-hash 恢复")
    p.add_argument("--source-host", default="http://127.0.0.1:9092", help="源 qB（4.6.7）WebUI 地址")
    p.add_argument("--source-username", default="admin", help="源 qB 用户名")
    p.add_argument("--source-password", default=os.environ.get("QB_SOURCE_PASSWORD", "adminadmin"), help="源 qB 密码")
    p.add_argument("--target-host", default="http://192.168.10.111:9091", help="目标 qB（5.3.0）WebUI 地址")
    p.add_argument("--target-token", default=os.environ.get("QB_TARGET_TOKEN") or None, help="目标 qB API token（qbt_ 前缀）")
    p.add_argument("--target-ini", type=Path, default=DEFAULT_INI_53, help="目标 qB ini 路径（未给 token 时读取其中 APIKey）")
    p.add_argument("--target-username", default="admin", help="目标 qB 用户名（token 不可用时回退）")
    p.add_argument("--target-password", default=None, help="目标 qB 密码")

    p.add_argument("--plan-file", type=Path, action="append", default=None,
                   help="下载计划 JSON（含 orig_hash 字段），可重复指定；默认自动读取 pt_claim/logs/_dl_plan.json（若存在）")
    p.add_argument("--include-hashes", default="", help="额外强制纳入迁移范围的 hash，逗号分隔")
    p.add_argument("--drive-prefix", default="", help="限定主迁移的源端 save_path 盘符前缀（默认空=不限盘符，迁移源端全部已完成种子）")
    p.add_argument("--exclude-tracker", default="star-space",
                   help="逗号分隔的 tracker 关键词；命中的种子保留在源端不迁移，跨站辅种也跳过这些站的种子（默认 star-space 星空）")
    p.add_argument("--cross-anchor-prefix", default="J:",
                   help="跨站辅种锚点的 save_path 前缀，默认 J:（只用恢复回 J 盘的锚点做跨站辅种；设空允许所有已核验锚点）")
    p.add_argument("--j-meta", type=Path, default=DEFAULT_J_META, help="原 J 盘种子元数据 JSON（_jdrive_torrents.json）")
    p.add_argument("--torrent-dir", type=Path, default=DEFAULT_TORRENT_DIR, help="原 J 盘导出的 .torrent 目录")

    p.add_argument("--execute", action="store_true", help="真正执行迁移与辅种恢复（不加则只预演）")
    p.add_argument("--remove-from-source", action="store_true", help="主种子确认在目标端做种后，从源端移除（deleteFiles=false，保留数据）；默认只保持暂停")
    p.add_argument("--no-cross-seed", action="store_true", help="只迁移主种子，不做跨站辅种恢复")
    p.add_argument("--organize-j", action="store_true",
                   help="迁移前先把 J 盘源种子用 setLocation 归位到 J:\\Movies、J:\\TV、J:\\Anime、J:\\Godforbid、J:\\Games（非 J 盘不动），跨站辅种自动跟随锚点目录")
    p.add_argument("--skip-main-migrate", action="store_true", help="跳过主种子迁移，只做跨站辅种恢复（配合目标端已在做种的锚点）")
    p.add_argument("--extra-tag", default="", help="给恢复的种子额外追加的标签（默认留空，仅保留原标签）")
    p.add_argument("--batch-size", type=int, default=10, help="主种子每批迁移个数，默认 10")
    p.add_argument("--cross-batch-size", type=int, default=20, help="跨站辅种每批恢复个数，默认 20")
    p.add_argument("--batch-delay", type=float, default=3.0, help="跨站辅种批次间隔秒数（防 announce 洪峰），默认 3")
    p.add_argument("--verify-timeout", type=float, default=180, help="每批目标端做种态收敛超时秒数，默认 180")
    p.add_argument("--max-cross-seed", type=int, default=0, help="最多恢复多少个跨站辅种（0=不限）")
    p.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="执行报告 JSON 输出路径")
    return p


def connect_clients(args) -> tuple[QBClient, QBClient]:
    shost, suser, spwd = args.source_host, args.source_username, args.source_password
    thost, tuser, tpwd = args.target_host, args.target_username, args.target_password
    source_client = QBClient.build(shost, username=suser, password=spwd)
    tok = args.target_token or read_ini_token(args.target_ini)
    if tok:
        target_client = QBClient.build(thost, token=tok)
    else:
        target_client = QBClient.build(thost, username=tuser, password=tpwd)
    return source_client, target_client


def load_plan_hashes(plan_files: list[Path] | None) -> tuple[set[str], set[str]]:
    """返回 (计划内全部 orig_hash 集合, 文件里记录的 all_hashes 兄弟集合仅供参考保护)。"""
    default_plans = [p for p in (DEFAULT_PLAN, REPO_ROOT / "pt_claim" / "logs" / "_dl_plan_baozi.json",
                                 REPO_ROOT / "pt_claim" / "logs" / "_dl_plan_midnight.json") if p.exists()]
    files = plan_files or default_plans
    hashes, sibling_group = set(), set()
    for fp in files:
        if not fp or not fp.exists():
            continue
        data = json.loads(fp.read_text(encoding="utf-8"))
        for item in data:
            if item.get("orig_hash"):
                hashes.add(item["orig_hash"].lower())
            for h in item.get("all_hashes") or []:
                sibling_group.add(str(h).lower())
    return hashes, sibling_group


def main() -> int:
    args = build_arg_parser().parse_args()
    source_client, target_client = connect_clients(args)
    ver_src = source_client.get("/api/v2/app/version").text.strip()
    ver_dst = target_client.get("/api/v2/app/version").text.strip()
    print(f"源 qB: {args.source_host} ({ver_src})   目标 qB: {args.target_host} ({ver_dst})")
    print(f"模式: {'EXECUTE 正式执行' if args.execute else 'DRY-RUN 预演（加 --execute 才执行）'}")

    plan_hashes, _ = load_plan_hashes(args.plan_file)
    extra_hashes = {x.strip().lower() for x in args.include_hashes.split(",") if x.strip()}
    exclude_patterns = [p.strip() for p in args.exclude_tracker.split(",") if p.strip()]
    source_torrents, missing_from_src = collect_source_candidates(source_client, plan_hashes, extra_hashes, args.drive_prefix)
    ready, incomplete, excluded_keep = split_source_by_progress(source_torrents, exclude_patterns)
    print(f"源端待处理集合: 共 {len(source_torrents)} 个，已完成可迁移 {len(ready)} 个，仍在下载/异常 {len(incomplete)} 个")
    if excluded_keep:
        ex_done = sum(1 for t in excluded_keep if t.get("progress", 0) >= 1.0)
        print(f"  按 --exclude-tracker={exclude_patterns} 保留在源端不迁移: {len(excluded_keep)} 个（其中已完成做种 {ex_done} 个）")
    if missing_from_src:
        print(f"  提示：{len(missing_from_src)} 个计划内 hash 当前不在 4.6.7 上（可能已迁走或未加入）")

    target_cats_raw = target_client.get("/api/v2/torrents/categories").json()
    valid_categories = set(target_cats_raw.keys()) if isinstance(target_cats_raw, dict) else set()

    j_meta = json.loads(args.j_meta.read_text(encoding="utf-8")) if args.j_meta and args.j_meta.exists() else []
    orig_save_map = {str(x["hash"]).lower(): str(x.get("save_path") or "") for x in j_meta if x.get("hash")}

    # 1) 迁移主种子
    migrated_count = 0
    failed_main: dict[str, str] = {}
    planned_sp_map: dict[str, str] = {}
    if args.organize_j and ready:
        cat_stat: dict[str, int] = {}
        for t in ready:
            h = t["hash"].lower()
            try:
                fs = source_client.get("/api/v2/torrents/files", params={"hash": h}).json()
                fmap = qb_files_map(fs)
            except Exception:
                fmap = {}
            nsp = (planned_j_location(t.get("save_path") or "", orig_save_map.get(h, ""),
                                      t.get("name") or "", list(fmap.items())) if fmap else (t.get("save_path") or ""))
            planned_sp_map[h] = nsp
            cat_stat[nsp] = cat_stat.get(nsp, 0) + 1
        print(f"--organize-j 分类落点预览（仅当前源端已完成项）: {dict(sorted(cat_stat.items()))}")
    if not args.skip_main_migrate:
        hashes_ready = [t["hash"].lower() for t in ready]
        tgt_states = query_states(target_client, hashes_ready) if hashes_ready else {}
        already_on_tgt = sum(1 for h in hashes_ready if is_healthy_seeding(tgt_states.get(h, {})))
        print(f"待迁移 {len(ready)} 个中，目标端已有健康做种 {already_on_tgt} 个，需执行迁移 {len(ready) - already_on_tgt} 个")
        if args.execute:
            moved_roots: set = set()
            for idx, batch in enumerate(chunked(ready, max(1, args.batch_size)), 1):
                print(f"[主种子迁移] 第 {idx} 批（{len(batch)} 个）...", flush=True)
                res = migrate_one_batch(
                    batch, source_client, target_client, args.torrent_dir,
                    valid_categories, args.extra_tag, args.remove_from_source, args.verify_timeout,
                    organize_j=args.organize_j, orig_save_map=orig_save_map, moved_roots=moved_roots,
                )
                migrated_count += len(res["migrated"])
                failed_main.update(res["failed"])
                print(f"  本批结果: 成功/已就位 {len(res['migrated'])}，失败回滚 {len(res['failed'])}，跳过 {len(res['skipped'])}", flush=True)

    # 2) 确定跨站辅种锚点（已在做种 + 文件映射可读 + 磁盘文件大小核验通过）
    anchor_maps: dict[str, tuple[str, dict[str, int]]] = {}
    if not args.no_cross_seed:
        stat_cache: dict = {}
        disk_reject = 0
        prefix_up = args.cross_anchor_prefix.upper() if args.cross_anchor_prefix else ""

        if args.execute or args.skip_main_migrate:
            # 正式执行（或单独补辅种）：只认 5.3.0 目标端当前确实健康做种的种子，files 也从目标端取
            cand_hashes = sorted(plan_hashes | extra_hashes | {t["hash"].lower() for t in source_torrents})
            tgt_states_all = query_states(target_client, cand_hashes) if cand_hashes else {}
            for ah, tinfo in tgt_states_all.items():
                if not is_healthy_seeding(tinfo):
                    continue
                if tracker_excluded([tinfo.get("tracker") or ""], exclude_patterns):
                    continue
                sp = tinfo.get("save_path") or ""
                if prefix_up and not sp.upper().startswith(prefix_up):
                    continue
                try:
                    fs = target_client.get("/api/v2/torrents/files", params={"hash": ah})
                    fs.raise_for_status()
                    amap = qb_files_map(fs.json())
                except Exception:
                    disk_reject += 1
                    continue
                ok_disk, _ = verify_files_on_disk(sp, amap, stat_cache)
                if not ok_disk:
                    disk_reject += 1
                    continue
                anchor_maps[ah] = (sp, amap)
        else:
            # 纯预演：把「即将被迁移的源端已完成项」模拟成未来锚点估算辅种数
            for t in ready:
                ah = t["hash"].lower()
                sp = planned_sp_map.get(ah) or (t.get("save_path") or "")
                if prefix_up and not sp.upper().startswith(prefix_up):
                    continue
                try:
                    fs = source_client.get("/api/v2/torrents/files", params={"hash": ah})
                    fs.raise_for_status()
                    amap = qb_files_map(fs.json())
                except Exception:
                    disk_reject += 1
                    continue
                ok_disk, _ = verify_files_on_disk(t.get("save_path") or sp, amap, stat_cache)
                if not ok_disk:
                    disk_reject += 1
                    continue
                anchor_maps[ah] = (sp, amap)
        if disk_reject:
            print(f"  [注意] {disk_reject} 个候选锚点因文件读取或磁盘大小核验未通过，不用于跨站辅种")

        sig_index = build_j_signature_index(j_meta)
        print(f"原 J 盘元数据: {len(j_meta)} 个种子，签名桶 {len(sig_index)} 个；当前可用锚点 {len(anchor_maps)} 个")

        # 保护名单：计划内 orig_hash、当前所有锚点，以及源端仍在下载/未完成的种子（防止同一 infohash 正在 4.6.7 下载却被提前 skip-hash 到 5.3.0 造成双端汇报）
        protected = set(plan_hashes) | set(extra_hashes) | set(anchor_maps) | {t["hash"].lower() for t in incomplete}

        if args.execute:
            print("[跨站辅种] 开始分批恢复同种辅种...", flush=True)
            cross_summary = restore_cross_seeds(
                anchor_maps, protected, sig_index, target_client, args.torrent_dir,
                valid_categories, args.extra_tag, args.cross_batch_size, args.batch_delay,
                args.verify_timeout, args.max_cross_seed, exclude_trackers=exclude_patterns,
            )
            print(f"[跨站辅种] 计划 {cross_summary.get('planned')} 个，已恢复 {cross_summary.get('restored')} 个，"
                  f"本就在做种跳过 {cross_summary.get('already_seeding_skipped', 0)} 个，失败 {len(cross_summary.get('failed', {}))} 个")
        else:
            real_sp_map = {t["hash"].lower(): (t.get("save_path") or "") for t in ready}
            cross_summary = restore_cross_seeds_dry_run(
                anchor_maps, protected, sig_index, target_client, args.torrent_dir, args.max_cross_seed,
                exclude_trackers=exclude_patterns, disk_root_overrides=real_sp_map,
            )
            print(f"[跨站辅种预演] 匹配到同布局兄弟 {cross_summary.get('planned')} 个，其中需恢复 {cross_summary.get('need_restore')} 个、"
                  f"目标端已在做种跳过 {cross_summary.get('already_seeding_skipped', 0)} 个")
        print(f"  匹配统计: {cross_summary.get('match_stats', {})}")
    else:
        cross_summary = {"skipped": True}

    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "execute": bool(args.execute),
        "ready_count": len(ready),
        "incomplete_count": len(incomplete),
        "excluded_keep_on_source_count": len(excluded_keep),
        "missing_from_source": missing_from_src,
        "migrated_count": migrated_count,
        "failed_main": failed_main,
        "cross_seed": {k: v for k, v in cross_summary.items() if k != "failed"},
        "cross_seed_failed": cross_summary.get("failed", {}),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告已写入: {args.report}")
    return 0


def restore_cross_seeds_dry_run(anchor_maps, protected, sig_index, target_client, torrent_dir, max_cross_seed,
                                exclude_trackers=(), disk_root_overrides=None) -> dict:
    """预演跨站辅种计划（不改动目标端任何状态）。"""
    stat_cache: dict = {}

    def loader(ch: str) -> bytes:
        fp = Path(torrent_dir) / f"{ch}.torrent" if torrent_dir else None
        if fp and fp.exists():
            return fp.read_bytes()
        return export_torrent_bytes(target_client, ch, None)

    claimed, planned = set(), []
    total_match_stats = defaultdict(int)
    for ah in sorted(anchor_maps):
        sp, amap = anchor_maps[ah]
        matched, st = match_anchor_siblings(
            ah, amap, sp, sig_index, protected | claimed, loader, stat_cache, exclude_trackers=exclude_trackers,
            disk_check_path=(disk_root_overrides or {}).get(ah, sp),
        )
        for k, v in st.items():
            total_match_stats[k] += v
        for item in matched:
            if item["hash"] not in claimed:
                claimed.add(item["hash"])
                planned.append(item)
    if max_cross_seed > 0:
        planned = planned[:max_cross_seed]
    cur = query_states(target_client, [p["hash"] for p in planned]) if planned else {}
    already = sum(1 for p in planned if p["hash"] in cur and cur[p["hash"]].get("state") in DONE_STATES and cur[p["hash"]].get("progress", 0) >= 1.0)
    need_restore = [p for p in planned if p["hash"] not in cur or not (cur[p["hash"]].get("state") in DONE_STATES and cur[p["hash"]].get("progress", 0) >= 1.0)]
    return {
        "planned": len(planned),
        "need_restore": len(need_restore),
        "already_seeding_skipped": already,
        "failed": {},
        "match_stats": dict(total_match_stats),
    }


if __name__ == "__main__":
    raise SystemExit(main())
