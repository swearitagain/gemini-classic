"""Gemini皮肤 安装管理器后端（仅依赖 Python 3.14 标准库，支持隔离模式 -I）。

动作：check / install / repair / height / uninstall / undo
输出：stdout 最后一行固定为单行 JSON（供 Gemini皮肤管理器.exe 解析）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
# Only the release builder emits a write-capable backend, after generating the signed slot table.
DEVELOPMENT_BUILD = True
PRODUCT = "Gemini皮肤"
PACK_ID = "gemini-skin"
PACK_SCHEMA = "GeminiSkin.Pack.v1"
DEFAULT_PACK = ROOT / f"{PRODUCT}.gmpack"
BRIDGE_EXE = ROOT / "Bridge.exe"

# Published skin payloads only. Installer revisions and launcher versions are independent.
# Identity is the signed .ccpack/.gmpack itself, not an outer ZIP or an EXE.
PUBLISHED_PACKS = {
    "0.3.5": "57926037c6e0fa35636996af4ec7e5cf3137a25979b98a79170b371bcbd4f42c",
    "1.0.0": "9bfa82afb6cac9c3c8803b6cdbe6bfe69b7f72b5f590d26f03bfd78c72f9c8a1",
    "1.0.1": "f37ec6d77f5aa8e46e928cb1a2762560afc83be2ecf53cd4f5452dd68008014d",
    "1.0.2": "c9add0a22f057a28eeae279f534e101b4e81cf5fa453641c002207ffbd386102",
    "1.0.3": "3d9f55ebcefec2ae506e27ecf28146a0ce0f3628e613019381bd5434e4590bc3",
    "1.0.4": "cf4ece17860c08b2f17732378d5f78c4b2385220aaa1a1a9874c4f8986461516",
}


def published_pack(version: str, digest: str) -> bool:
    if not isinstance(version, str) or version not in PUBLISHED_PACKS or not isinstance(digest, str):
        return False
    return digest.lower() == PUBLISHED_PACKS[version]


def migration_problem(receipt, version, digest):
    """A repair can use the installed package; only published packages can be upgrade baselines."""
    if not receipt:
        return ""
    old = str(receipt.get("version", ""))
    previous = receipt.get("packSha256")
    if old == version:
        if previous and previous == digest:
            return ""
        return "同一版本的安装包与原安装记录不一致。请使用原包核验，已保留现有文件。"
    if not published_pack(old, previous) or not published_pack(version, digest):
        return "仅支持已发布皮肤版本之间的升级。请使用原安装包管理现有内容。"
    return ""


IMPORT_DLL_BY_RELEASE = {
    "2.8.2-preview-8": "Import8.dll",
    "2.8.2-preview-9": "Import9.dll",
    "2.8.2-preview-11": "Import11.dll",
    "2.8.2-preview-13": "Import11.dll",
}
DISPLAY_VERSION_BY_RELEASE = {
    "2.8.2-preview-8": "2.8.2 beta8",
    "2.8.2-preview-9": "2.8.2 beta9",
    "2.8.2-preview-11": "2.8.2 beta11",
    "2.8.2-preview-13": "2.8.2 beta13",
}

# Older signed packages predate this launcher. Extend only their independently
# versioned tables. A package's explicit entry always takes precedence.
BETA11_RUNTIME = {
    "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll": "77853fe709f0765195eb2cae0042da1dcaedc5423bd6598469cf6f9d384e3a29",
    "Data/Runtime/Native/SponsorPose/NR-PoseRetarget.dll": "becfd97c7cfde76a78905630836aab6d1feddc9b5adcadf3123e933199f2e175",
}
# beta13 replaced only WardrobePanel. The pose runtime still matches beta11.
BETA13_RUNTIME = {
    **BETA11_RUNTIME,
    "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll": "5fe489c782f382a629ff888786ef1144b38dcb0980cdf312c7b63e31fea442ca",
}
LAUNCHER_135 = {
    "NightreignModLauncher.Core.dll": "e61d385056abe876e584420a1b56c64b6d27f3693ad26c5346059590565a9907",
    "NightreignModLauncher.Infrastructure.dll": "77700d1200297efbc2d4cead5ff74a849378764df0e1efb03fdc07795e071258",
    "coreclr.dll": "bbbcaedb369617695280caaa60cda1aba4fa3c5b557532a89d9f4a9174a5b692",
}

# Same SkinService contract, compiled against the earlier assembly.
LAUNCHER_136 = {
    **LAUNCHER_135,
    "NightreignModLauncher.Infrastructure.dll": "8bb0ef3121c8191e3f23b42d3c3bba06f0a57bda1fac8e26fadd42db842a0f23",
}
LAUNCHER_137 = {
    "NightreignModLauncher.Core.dll": "790dd387b11869b354cf693529fe0899e76db7bc369c3f4da2a5dfe6d4e396b1",
    "NightreignModLauncher.Infrastructure.dll": "a22a14717dcdfb567fd0525bc5bb14e31748d6aea2d07f9aed6f3a28a9546126",
    "coreclr.dll": "bbbcaedb369617695280caaa60cda1aba4fa3c5b557532a89d9f4a9174a5b692",
}


def import_support(manifest):
    runtimes = manifest.get("supportedRuntimes")
    launchers = manifest.get("supportedLaunchers")
    if not runtimes or not launchers:
        return runtimes, launchers
    runtimes, launchers = dict(runtimes), dict(launchers)
    if "2.8.2-preview-9" in runtimes and "1.3.4" in launchers:
        runtimes.setdefault("2.8.2-preview-11", BETA11_RUNTIME)
        runtimes.setdefault("2.8.2-preview-13", BETA13_RUNTIME)
        launchers.setdefault("1.3.5", {"importDll": "Import11.dll", "files": LAUNCHER_135})
        launchers.setdefault("1.3.6", {"importDll": "Import11.dll", "files": LAUNCHER_136})
        launchers.setdefault("1.3.7", {"importDll": "Import11.dll", "files": LAUNCHER_137})
    return runtimes, launchers


ACTION_LABEL = {
    "height": "调整身高",
    "install": "安装 / 更新",
    "repair": "修复",
    "uninstall": "卸载",
    "undo": "撤销",
}

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
RUNNING_TARGETS = ("nightreign.exe", "nightreignmodlauncher.exe", "hajimimod.exe")
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class ManagerError(Exception):
    """Expected, user-facing failure."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def parse_semver(ver: str) -> tuple[int, int, int] | None:
    if not isinstance(ver, str):
        return None
    m = SEMVER_RE.fullmatch(ver.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def assert_no_reparse(path: Path) -> None:
    """Reject symlinks and Windows junctions / reparse points along the path."""
    cur = path
    checked = set()
    for p in (cur, *cur.parents):
        if p in checked:
            continue
        checked.add(p)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT):
            raise ManagerError(f"检测到符号链接或目录联接，出于安全已停止：{p}")


def resolve_app_dir(raw: str) -> Path | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().strip('"').strip()
    try:
        p = Path(cleaned).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        p = Path(os.path.abspath(str(p)))
    except OSError:
        return None
    if p.is_file():
        p = p.parent
    for rel in (".", os.path.join("Launcher", "App"), "App"):
        cand = Path(os.path.abspath(str(p / rel)))
        if (cand / "NightreignModLauncher.exe").is_file() and (
            cand / "Data" / "Runtime" / "release-version.json"
        ).is_file():
            return cand
    return None


def state_root_for(app: Path, override: str | None) -> Path:
    if override:
        base = Path(os.path.abspath(override))
    else:
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_app) / f"{PRODUCT}管理器"
    key = sha256_bytes(os.path.normcase(os.path.abspath(str(app))).encode("utf-8"))[:16]
    return base / "targets" / key


def running_game_processes() -> list[str]:
    if os.name != "nt":
        return []
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"
    if not exe.is_file():
        raise ManagerError("无法调用 tasklist.exe 检查进程状态。")
    raw = subprocess.check_output(
        [str(exe), "/fo", "csv", "/nh"],
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    text = raw.decode("mbcs", errors="replace").lower()
    found = []
    for name in RUNNING_TARGETS:
        if f'"{name}"' in text:
            found.append(name)
    return found


def check_nrvoice_bytes(raw: bytes, expected_id: int, expected_label: str) -> dict[str, Any]:
    if len(raw) < 256:
        raise ManagerError("语音包文件过短或已截断。")
    magic, vid, kind, icon_id, count, total_size, _gain, _offset, label_len = struct.unpack_from("<8sIIIIIfII", raw)
    if magic != b"NRVOICE1":
        raise ManagerError("语音包文件头无效（非 NRVOICE1）。")
    if vid != expected_id or kind != 0 or icon_id != expected_id:
        raise ManagerError(f"语音包编号不符：vid={vid}, kind={kind}, icon={icon_id}。")
    if total_size != len(raw) or label_len > 184:
        raise ManagerError("语音包长度校验失败。")
    label = raw[40 : 40 + label_len].decode("utf-8", errors="strict")
    if label != expected_label:
        raise ManagerError(f"语音包名称不符：{label!r} != {expected_label!r}。")
    if hashlib.sha256(raw[:224] + raw[256:]).digest() != raw[224:256]:
        raise ManagerError("语音包头部校验和失败。")
    media_ids = set()
    for i in range(count):
        mid, _flags, offset, size, _n, chk = struct.unpack_from("<6I", raw, 256 + 24 * i)
        if offset + size > len(raw):
            raise ManagerError(f"语音包条目 {i} 越界。")
        chunk = raw[offset : offset + size]
        if chk != int.from_bytes(hashlib.sha256(chunk).digest()[:4], "little"):
            raise ManagerError(f"语音包条目 {i} 校验失败。")
        media_ids.add(mid)
    return {"id": vid, "label": label, "count": count, "mediaIds": media_ids}


def inspect_pack(pack_path: Path, *, allow_development: bool = False) -> tuple[dict[str, Any], str]:
    """Verify .gmpack RSA-3072 signature via Bridge.exe and all payload SHA-256 hashes."""
    if not pack_path.is_file():
        raise ManagerError(f"找不到离线包：{pack_path}")
    assert_no_reparse(pack_path)
    if not BRIDGE_EXE.is_file():
        raise ManagerError(f"缺少签名校验组件：{BRIDGE_EXE.name}，请保留完整管理器目录。")
    assert_no_reparse(BRIDGE_EXE)

    pack_sha = sha256_file(pack_path)
    try:
        z = zipfile.ZipFile(pack_path, "r")
    except zipfile.BadZipFile as exc:
        raise ManagerError("离线包不是有效的 ZIP / .gmpack 文件。") from exc

    with z:
        infos = z.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise ManagerError("离线包含有重复条目，已拒绝。")
        if len(infos) > 9 or sum(i.file_size for i in infos) > 512 * 1024**2:
            raise ManagerError("离线包超出预期的文件数量或体积。")
        for info in infos:
            fn = info.filename
            if fn in {"manifest.json", "manifest.sig"} and info.file_size > 1024*1024:
                raise ManagerError("签名清单体积异常。")
            if fn.startswith("/") or fn.startswith("\\") or ".." in Path(fn).parts:
                raise ManagerError(f"离线包含有非法路径：{fn}")
            if info.flag_bits & 1:
                raise ManagerError(f"离线包含有加密条目：{fn}")
            if (info.external_attr >> 28) == 10:
                raise ManagerError(f"离线包含有符号链接条目：{fn}")

        if "manifest.json" not in names or "manifest.sig" not in names:
            raise ManagerError("离线包缺少 manifest.json 或 manifest.sig，无法验证来源。")

        manifest_bytes = z.read("manifest.json")
        sig_bytes = z.read("manifest.sig")

        with tempfile.TemporaryDirectory(prefix="gm-sig-") as td:
            mp = Path(td) / "manifest.json"
            sp = Path(td) / "manifest.sig"
            mp.write_bytes(manifest_bytes)
            sp.write_bytes(sig_bytes)
            proc = subprocess.run(
                [str(BRIDGE_EXE), "verify", str(mp), str(sp)],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                raise ManagerError("离线包数字签名校验失败，文件可能被篡改或并非本管理器签发。")

        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as exc:
            raise ManagerError("离线包清单 JSON 解析失败。") from exc

        if manifest.get("channel") not in ("development", "release"):
            raise ManagerError("离线包缺少有效的发布类型。")
        if manifest["channel"] == "development" and not allow_development:
            raise ManagerError("这是只读开发包，尚未生成双版本槽位数据。")
        if manifest.get("schema") != PACK_SCHEMA:
            raise ManagerError(f"不支持的离线包格式：{manifest.get('schema')}")
        if manifest.get("product") != PRODUCT or manifest.get("id") != PACK_ID:
            raise ManagerError(f"该离线包不属于 {PRODUCT}。")
        if parse_semver(manifest.get("version", "")) is None:
            raise ManagerError(f"离线包版本号格式异常：{manifest.get('version')}")

        declared = manifest.get("files")
        if not isinstance(declared, dict) or not declared:
            raise ManagerError("离线包缺少载荷索引。")

        expected_members = {"manifest.json", "manifest.sig"} | set(declared.keys())
        actual_members = set(names)
        if actual_members != expected_members:
            extra = sorted(actual_members - expected_members)
            missing = sorted(expected_members - actual_members)
            raise ManagerError(f"离线包文件列表与签名清单不符（多余：{extra}，缺失：{missing}）。")

        for rel, meta in declared.items():
            raw = z.read(rel)
            if len(raw) != meta.get("size") or sha256_bytes(raw) != meta.get("sha256"):
                raise ManagerError(f"离线包内文件哈希不符，文件已损坏：{rel}")

        skin = manifest["skin"]
        pose = manifest["pose"]
        voice = manifest["voice"]
        portrait = manifest["portrait"]

        if declared[skin["zipFile"]]["sha256"] != skin["zipSha256"]:
            raise ManagerError("离线包外观哈希声明不一致。")
        if declared[pose["templateFile"]]["sha256"] != pose["templateSha256"]:
            raise ManagerError("离线包姿态哈希声明不一致。")
        if (skin.get("sourceModel") != 7165 or skin.get("name") != PRODUCT or pose.get("file") != "Gemini_Classic.json"
                or voice.get("id") != 27165 or voice.get("iconName") != "27165.png"):
            raise ManagerError("包内资源标识不属于 Gemini。")
        if voice.get("enabled") and manifest["channel"] == "release":
            name = "27165-1.0.0-full.nrvoice"
            if voice.get("nrvoiceName") != name or voice.get("nrvoiceFile") != "payload/" + name:
                raise ManagerError("角色语音文件名不符合衣柜加载规则，请使用包含 27165-1.0.0-full.nrvoice 的更新包。")
        if voice.get("enabled") and manifest["channel"] == "release":
            name = "27165-1.0.0-full.nrvoice"
            if voice.get("nrvoiceName") != name or voice.get("nrvoiceFile") != "payload/" + name:
                raise ManagerError("角色语音文件名不符合衣柜加载规则，请使用包含 27165-1.0.0-full.nrvoice 的更新包。")
        if voice.get("enabled") and declared[voice["nrvoiceFile"]]["sha256"] != voice["nrvoiceSha256"]:
            raise ManagerError("离线包语音哈希声明不一致。")
        if voice.get("enabled") and declared[voice["iconFile"]]["sha256"] != voice["iconSha256"]:
            raise ManagerError("离线包头像哈希声明不一致。")
        if declared[portrait["file"]]["sha256"] != portrait["sha256"]:
            raise ManagerError("离线包图标哈希声明不一致。")

        if manifest["channel"] == "development" and skin.get("slots"):
            raise ManagerError("开发包不可绑定衣柜位置。")
        if manifest["channel"] == "release" and set(skin.get("slots", {}).keys()) != {str(i) for i in range(30)}:
            raise ManagerError("离线包缺少完整的 30 槽校验表。")

        if voice.get("enabled"):
            check_nrvoice_bytes(z.read(voice["nrvoiceFile"]), int(voice["id"]), voice["label"])

    return manifest, pack_sha


def read_user_skins(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not path.is_file():
        return {"schema": "EldenNR.UserSkins.v1", "skins": []}, []
    assert_no_reparse(path)
    try:
        doc = json.loads(path.read_bytes().decode("utf-8-sig"))
    except Exception as exc:
        raise ManagerError(f"自制皮肤清单损坏，无法解析 user-skins.json：{exc}") from exc
    if doc.get("schema") != "EldenNR.UserSkins.v1":
        raise ManagerError(f"未识别的自制皮肤清单格式：{doc.get('schema')}")
    skins = doc.get("skins", [])
    more = doc.get("more", [])
    if not isinstance(skins, list) or not isinstance(more, list):
        raise ManagerError("user-skins.json 字段结构异常。")
    rows = [*skins, *more]
    seen_slots = set()
    seen_models = set()
    for r in rows:
        slot = r.get("slot")
        model = r.get("model")
        if type(slot) is not int or not (0 <= slot < 30) or model != 7900 + slot:
            raise ManagerError(f"user-skins.json 存在异常槽位记录：slot={slot}, model={model}")
        if slot in seen_slots or model in seen_models:
            raise ManagerError(f"user-skins.json 存在重复槽位：{slot}")
        seen_slots.add(slot)
        seen_models.add(model)
    return doc, rows


def encode_user_skins(rows: list[dict[str, Any]], original: dict[str, Any] | None = None) -> bytes:
    skins = sorted((r for r in rows if r["slot"] < 10), key=lambda x: x["slot"])
    more = sorted((r for r in rows if r["slot"] >= 10), key=lambda x: x["slot"])
    doc = dict(original or {})
    doc.update(schema="EldenNR.UserSkins.v1", skins=skins)
    if more or "more" in doc:
        doc["more"] = more
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def slot_skin_ids(slot: int) -> list[int]:
    return [1720001 + slot + 100 * h for h in range(10)]


def build_pose_bytes(template_bytes: bytes, slot: int) -> bytes:
    obj = json.loads(template_bytes.decode("utf-8-sig"))
    obj["skinIds"] = slot_skin_ids(slot)
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def parse_pose_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        raise ManagerError(f"缺少姿态配置文件：{config_path}")
    assert_no_reparse(config_path)
    raw_text = config_path.read_text("utf-8-sig")
    try:
        cfg = tomllib.loads(raw_text)
    except Exception as exc:
        raise ManagerError(f"config.toml 语法异常：{exc}") from exc
    if cfg.get("schema") != "EldenNR.PoseRetarget.Config.v1":
        raise ManagerError(f"未识别的姿态配置版本：{cfg.get('schema')}")
    if cfg.get("enabled") is not True:
        raise ManagerError("姿态插件当前处于禁用状态（enabled != true）。")
    profiles = cfg.get("profiles")
    if not isinstance(profiles, list):
        raise ManagerError("config.toml 缺少 profiles 列表。")
    return cfg


def update_config_toml_bytes(
    original_bytes: bytes,
    target_file: str,
    new_sha256: str | None,
) -> bytes:
    """Update, append, or remove a single [[profiles]] block while preserving formatting & comments."""
    has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    text = original_bytes.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"

    # Parse blocks by splitting at each [[profiles]] header at line start
    pattern = re.compile(r"(?m)^(?=\[\[profiles\]\]\s*$)")
    starts = [m.start() for m in pattern.finditer(text)]
    if not starts:
        prefix = text
        blocks: list[str] = []
    else:
        prefix = text[: starts[0]]
        blocks = []
        for idx, st in enumerate(starts):
            en = starts[idx + 1] if idx + 1 < len(starts) else len(text)
            blocks.append(text[st:en])

    matched_indices = []
    for idx, blk in enumerate(blocks):
        try:
            parsed = tomllib.loads(blk)
            plist = parsed.get("profiles", [])
            if len(plist) == 1 and str(plist[0].get("file", "")).casefold() == target_file.casefold():
                matched_indices.append(idx)
        except Exception:
            continue

    if len(matched_indices) > 1:
        raise ManagerError(f"config.toml 中存在多条重复的 {target_file} 登记，请先手工核对。")

    if new_sha256 is None:
        # Remove only the [[profiles]] header and its key=value lines, keeping any unrelated comments
        if matched_indices:
            blk = blocks[matched_indices[0]]
            kept_comments = [
                ln for ln in blk.splitlines(keepends=True) if ln.lstrip().startswith("#")
            ]
            if kept_comments:
                blocks[matched_indices[0]] = "".join(kept_comments)
            else:
                blocks.pop(matched_indices[0])
        out_text = prefix + "".join(blocks)
        if out_text and not out_text.endswith(newline):
            out_text += newline
    else:
        if matched_indices:
            idx = matched_indices[0]
            blk = blocks[idx]
            new_blk, count = re.subn(
                r'(?m)^(\s*sha256\s*=\s*")([0-9a-fA-F]{64})(")',
                rf"\g<1>{new_sha256}\g<3>",
                blk,
            )
            if count != 1:
                raise ManagerError(f"无法安全原地更新 config.toml 中 {target_file} 的哈希行。")
            blocks[idx] = new_blk
            out_text = prefix + "".join(blocks)
        else:
            out_text = prefix + "".join(blocks)
            if out_text and not out_text.endswith(newline):
                out_text += newline
            out_text += (
                f"[[profiles]]{newline}"
                f'file = "{target_file}"{newline}'
                f'sha256 = "{new_sha256}"{newline}'
            )

    encoded = out_text.encode("utf-8")
    if has_bom:
        encoded = b"\xef\xbb\xbf" + encoded

    # Sanity parse & compare unrelated profiles
    before_profiles = [
        (p.get("file"), str(p.get("sha256", "")).lower())
        for p in tomllib.loads(text).get("profiles", [])
        if str(p.get("file", "")).casefold() != target_file.casefold()
    ]
    after_doc = tomllib.loads(encoded.decode("utf-8-sig"))
    after_profiles = [
        (p.get("file"), str(p.get("sha256", "")).lower())
        for p in after_doc.get("profiles", [])
        if str(p.get("file", "")).casefold() != target_file.casefold()
    ]
    if before_profiles != after_profiles:
        raise ManagerError("config.toml 更新复核异常：无关条目发生变化，已中止写入。")
    ours_after = [
        p for p in after_doc.get("profiles", []) if str(p.get("file", "")).casefold() == target_file.casefold()
    ]
    if new_sha256 is None:
        if ours_after:
            raise ManagerError("config.toml 移除复核失败。")
    else:
        if len(ours_after) != 1 or str(ours_after[0].get("sha256", "")).lower() != new_sha256.lower():
            raise ManagerError("config.toml 写入复核失败。")
    return encoded


def remove_managed_profile(original: bytes, name: str, data_dir: Path, receipt: dict[str, Any] | None) -> bytes:
    unregistered = update_config_toml_bytes(original, name, None)
    expected = {(receipt or {}).get("registryBase")}
    index = data_dir / "Release/official-files.json"
    if index.is_file():
        try:
            for record in json.loads(index.read_text("utf-8-sig"))["files"]:
                if record.get("path", "").replace(chr(92), "/") == "Data/Runtime/Native/SponsorPose/pose-retarget/config.toml":
                    expected.add(record["sha256"].lower())
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            pass
    if sha256_bytes(unregistered) not in expected:
        for suffix in (b"\r\n", b"\n"):
            if unregistered.endswith(suffix) and sha256_bytes(unregistered[:-len(suffix)]) in expected:
                return unregistered[:-len(suffix)]
    return unregistered


def read_receipt(state_dir: Path) -> dict[str, Any] | None:
    p = state_dir / "receipt.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_bytes().decode("utf-8-sig"))
        if data.get("product") == PRODUCT and data.get("id") == PACK_ID:
            return data
    except Exception:
        return None
    return None


def inspect_undo_state(app: Path, state_dir: Path) -> tuple[bool, str, Path | None, dict[str, Any] | None]:
    ptr = state_dir / "latest-backup.txt"
    if not ptr.is_file():
        return False, "尚未执行变更，暂无可撤销记录", None, None
    bid = ptr.read_text("utf-8").strip()
    if not bid:
        return False, "暂无可撤销记录", None, None
    bdir = state_dir / "backups" / bid
    meta_path = bdir / "meta.json"
    if not meta_path.is_file():
        return False, "上次备份元数据缺失，无法撤销", None, None
    try:
        meta = json.loads(meta_path.read_bytes().decode("utf-8"))
    except Exception:
        return False, "上次备份元数据损坏，无法撤销", None, None
    if meta.get("status") != "committed":
        return False, "上次备份已撤销或未提交", None, None

    data_dir = app / "Data"
    drifted = []
    for entry in meta.get("entries", []):
        scope = entry.get("scope", "data")
        if scope == "state":
            target = state_dir / entry["rel"]
        else:
            target = data_dir / entry["rel"]
        post_sha = entry.get("post_sha256")
        if post_sha is None:
            if target.exists():
                drifted.append(entry["rel"])
        else:
            if not target.is_file() or sha256_file(target) != post_sha:
                drifted.append(entry["rel"])

    if drifted:
        sample = "、".join(drifted[:3]) + (" 等" if len(drifted) > 3 else "")
        return (
            False,
            f"上次变更后以下文件已被其他操作修改（{sample}），已禁用撤销以防覆盖其他模组",
            bdir,
            meta,
        )

    act = ACTION_LABEL.get(meta.get("action", ""), meta.get("action", "操作"))
    ts = meta.get("timestamp", "")
    return True, f"可撤销上次「{act}」（{ts}）", bdir, meta


# WardrobePanel uses 3000 + percent in column 8. A hero can have several base outfits.
# Only whole-outfit selections are eligible. A piece mixed into another set is not an outfit.
HEIGHT_REL = "Runtime/Native/WardrobePanel/WardrobePanel/selections.txt"
UNDERTAKER_HEIGHT = 3099
OUTFIT_COLUMNS = 29


def _wardrobe_rows(raw: bytes | None):
    buf = raw or b""
    if len(buf) > 1024 * 1024 or b"\0" in buf:
        raise ValueError("unexpected size or encoding")
    buf.decode("utf-8-sig")
    bom = b"\xef\xbb\xbf" if buf.startswith(b"\xef\xbb\xbf") else b""
    lines = buf[len(bom):].splitlines(keepends=True)
    rows, flags = {}, {}
    for i, line in enumerate(lines):
        fields = line.split()
        if not fields or fields[0].startswith(b"#"):
            continue
        key = fields[0]
        if key in (b"share_all", b"slot_layout"):
            if key in flags or len(fields) != 2 or fields[1] not in (
                (b"0", b"1") if key == b"share_all" else (b"2",)
            ):
                raise ValueError("unrecognized wardrobe settings")
            flags[key] = (i, int(fields[1]))
        elif key[:1] in b"-+0123456789":
            if len(fields) != OUTFIT_COLUMNS or any(not re.fullmatch(rb"-?[0-9]{1,10}", f) for f in fields):
                raise ValueError("unrecognized outfit layout")
            values = list(map(int, fields))
            hero, base = values[:2]
            # Shared mode has exactly one virtual hero, independent of per-hero base outfits.
            selection = (hero, base if hero != 10 else None)
            if hero not in range(11) or selection in rows:
                raise ValueError("ambiguous outfit")
            rows[selection] = (i, values)
    if not flags and not rows and buf.strip():
        raise ValueError("missing wardrobe headers")
    return bom, lines, flags, rows


def _wearers(rows, shared, model):
    return [(i, v) for (hero, _), (i, v) in rows.items() if (hero == 10) == shared and v[2] == model]


def height_offer(raw: bytes | None, model: int) -> dict:
    try:
        _, _, flags, rows = _wardrobe_rows(raw)
    except ValueError:
        return {"mode": "keep", "text": "未识别当前衣柜记录"}
    mine = _wearers(rows, bool(flags.get(b"share_all", (None, 0))[1]), model)
    if not mine:
        return {"mode": "keep", "text": "穿上 Gemini 后可单独调整身高"}
    if any(v[7] == -1 for _, v in mine):
        return {"mode": "fixed", "text": "跟随英雄的 Gemini 搭配改为 99%"}
    if any(v[7] == UNDERTAKER_HEIGHT for _, v in mine):
        return {"mode": "follow", "text": "99% 的 Gemini 搭配恢复跟随英雄"}
    return {"mode": "manual", "text": "将手调的 Gemini 身高设为 99%"}


def outfit_height(raw: bytes | None, model: int, mode: str) -> bytes | None:
    """Explicit operation only. No preset creation, outfit swap or change to share_all."""
    if mode == "keep":
        return raw
    if not 7900 <= model < 7930 or mode not in {"fixed", "manual", "follow"}:
        raise ManagerError("衣柜槽位或身高操作无效。")
    try:
        bom, lines, flags, rows = _wardrobe_rows(raw)
    except ValueError as exc:
        raise ManagerError("无法确认衣柜记录格式，已保留原搭配。") from exc
    shared = bool(flags.get(b"share_all", (None, 0))[1])
    for idx, values in _wearers(rows, shared, model):
        if mode == "fixed" and values[7] != -1:
            continue
        if mode == "follow" and values[7] != UNDERTAKER_HEIGHT:
            continue
        token = list(re.finditer(rb"\S+", lines[idx]))[7]
        value = b"-1" if mode == "follow" else str(UNDERTAKER_HEIGHT).encode("ascii")
        lines[idx] = lines[idx][:token.start()] + value + lines[idx][token.end():]
    return bom + b"".join(lines) if lines else raw


def _height_snapshot(ctx: dict) -> tuple[dict, bytes | None]:
    disabled = {"mode": "keep", "key": "", "text": "保留现有搭配"}
    if (not ctx.get("ok") or ctx.get("runtimeMode") != "full" or ctx.get("hasConflict")
            or ctx.get("fatalBlock") or ctx.get("running")
            or (ctx.get("manifest") or {}).get("skin", {}).get("optionalHeightPercent") != 99
            or (parse_semver(ctx.get("packageVersion", "")) or ()) < (1, 0, 1)):
        return disabled, None
    slot = ctx.get("slot")
    receipt = ctx.get("receipt") or {}
    if (type(slot) is not int or not 0 <= slot < 30 or ctx.get("status") != "已安装"
            or receipt.get("slot") != slot or receipt.get("model") != 7900 + slot
            or receipt.get("version") != ctx.get("packageVersion")):
        return disabled, None
    path = ctx["app"] / "Data" / HEIGHT_REL
    try:
        assert_no_reparse(path)
        if path.exists() and (not path.is_file() or path.stat().st_size > 1024 * 1024):
            return disabled, None
        raw = path.read_bytes() if path.is_file() else None
    except (OSError, ManagerError):
        return disabled, None
    model = 7900 + slot
    opt = height_offer(raw, model)
    if opt["mode"] == "keep":
        return {**opt, "key": ""}, None
    # Tie confirmation to this package, slot, app and exact wardrobe, including a missing file.
    digest = sha256_bytes(raw) if raw is not None else "absent"
    material = [str(path), model, ctx.get("packSha256"), digest, opt["mode"]]
    opt["key"] = sha256_bytes(json.dumps(material, ensure_ascii=False).encode("utf-8"))
    opt["model"] = model
    return opt, raw


def height_plan(ctx: dict) -> dict:
    return _height_snapshot(ctx)[0]


def height_edit(ctx: dict, mode: str, key: str) -> dict[str, bytes]:
    if mode == "keep":
        return {}
    offer, raw = _height_snapshot(ctx)
    if not key or mode != offer["mode"] or key != offer["key"]:
        raise ManagerError("衣柜或安装状态已变化，请重新检测后再确认身高。")
    changed = outfit_height(raw, offer["model"], mode)
    if changed is None or changed == raw:
        raise ManagerError("搭配没有可写入的身高变化，请重新检测。")
    path = ctx["app"] / "Data" / HEIGHT_REL
    ctx["shared"][path] = sha256_bytes(raw) if raw is not None else None
    return {HEIGHT_REL: changed}


def change_height(ctx: dict, mode: str, key: str) -> dict:
    if (ctx["status"] != "已安装" or ctx["running"] or not ctx["receipt"]
            or mode == "keep" or sha256_file(ctx["packPath"]) != ctx["packSha256"]):
        raise ManagerError("请先完成安装并关闭游戏和启动器，再设置身高。")
    ops = height_edit(ctx, mode, key)
    backup = apply_transaction(ctx["app"], ctx["stateDir"], "height", ops, ctx["receipt"], ctx["shared"])
    return {"ok": True, "message": "已更新衣柜搭配。", "status": "完成",
            "items": [], "logs": [f"身高变更已核验，备份位于 {backup}"]}



# Read only render summary lines. The diagnostic never reads game memory or edits a driver or a mod binary.
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
GPU_ECO = "GpuPreference=1;"


def light_counts(log: str) -> tuple[str, int, int]:
    last = next((x for x in reversed(log.splitlines()) if "SKIN_LIGHT_TOTAL " in x
                 and "lit_draws=" in x and "no_heap=" in x), "")
    counters = dict(re.findall(r"\b(lit_draws|no_heap)=([0-9]{1,18})\b", last))
    lit, missed = int(counters.get("lit_draws", "0")), int(counters.get("no_heap", "0"))
    refused = "SKIN_LIGHT_HEAP_OFF reason=top_in_use " in log
    if lit and not missed:
        return "active", lit, missed
    if not lit and missed and refused:
        return "blocked", lit, missed
    return ("other" if missed else "idle"), lit, missed


def last_render(folder: Path) -> tuple[str, str, int, int]:
    if folder.is_dir():
        assert_no_reparse(folder)
        logs = [f for f in folder.glob("NR-PoseRetarget-*.log") if re.fullmatch(r"NR-PoseRetarget-\d+\.log", f.name)]
        for f in sorted(logs, key=lambda p: p.stat().st_mtime_ns, reverse=True)[:8]:
            try:
                assert_no_reparse(f)
                if f.stat().st_size > 64 * 1024 * 1024:
                    continue
                with f.open("rb") as log:
                    lines = [x[:1024] for x in log if b"SKIN_LIGHT_HEAP_OFF" in x or b"SKIN_LIGHT_TOTAL" in x]
                result = light_counts(b"\n".join(lines).decode("ascii", errors="ignore"))
                if result[0] != "idle":
                    return (f.name, *result)
            except (OSError, ManagerError):
                continue
    return "", "idle", 0, 0


def gpu_devices() -> list[str]:
    """List distinct physical GPUs via Windows. Mirrored outputs and virtual displays are excluded."""
    if os.name != "nt":
        return []
    import ctypes as c
    from ctypes import wintypes as w

    class Display(c.Structure):
        _fields_ = [("cb", w.DWORD), ("name", w.WCHAR*32), ("desc", w.WCHAR*128), ("flags", w.DWORD),
                    ("id", w.WCHAR*128), ("key", w.WCHAR*128)]

    enum = c.WinDLL("user32").EnumDisplayDevicesW
    enum.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(Display), w.DWORD]
    enum.restype = w.BOOL
    devices = {}
    for i in range(64):
        dev = Display()
        dev.cb = c.sizeof(dev)
        if not enum(None, i, c.byref(dev), 0):
            break
        match = re.match(r"PCI\\VEN_(1002|10DE|8086)&DEV_([0-9A-F]{4})", dev.id.upper())
        if match and not (dev.flags & 8):
            devices[match.group(0)] = dev.desc.strip()
    return list(devices.values())


def gpu_option(state: str, count: int, current: str | None, owned: bool) -> str:
    if owned and current == GPU_ECO:
        return "reset"
    if not owned and current is None and state == "blocked" and count >= 2:
        return "low"
    return ""


def owns_gpu_preference(marker: Path, exe: str) -> bool:
    try:
        assert_no_reparse(marker)
        return marker.is_file() and marker.stat().st_size < 4096 and json.loads(marker.read_text("utf8")) == {
            "game": exe, "installed": GPU_ECO, "prior": None
        }
    except (OSError, ValueError, ManagerError):
        return False


def apply_gpu_edit(mode, exe, marker, read, write):
    assert_no_reparse(marker)
    if mode == "reset":
        if not owns_gpu_preference(marker, exe) or read() != GPU_ECO:
            raise ManagerError("当前偏好并非本工具写入，或已在其他地方更改。")
        write(None)
        if read() is not None:
            raise ManagerError("系统未恢复原值，保留恢复记录。")
        marker.unlink()
    elif mode == "low":
        if marker.exists() or read() is not None:
            raise ManagerError("已有显卡偏好或恢复记录，未覆盖。")
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.open("x", encoding="utf8") as f:
            json.dump({"game": exe, "installed": GPU_ECO, "prior": None}, f)
        try:
            if read() is not None:
                raise ManagerError("显卡偏好已改变，操作取消。")
            write(GPU_ECO)
            if read() != GPU_ECO:
                raise ManagerError("Windows 未接受首选显卡，未完成更改。")
        except Exception:
            if read() != GPU_ECO:
                marker.unlink(missing_ok=True)
            raise
    else:
        raise ManagerError("无效的调光操作。")


def _read_gpu_value(exe: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GPU_PREF_KEY) as key:
            data, kind = winreg.QueryValueEx(key, exe)
            return data if kind == winreg.REG_SZ else "unsupported"
    except FileNotFoundError:
        return None


def _set_gpu_value(exe: str, value):
    import winreg
    if running_game_processes():
        raise ManagerError("请关闭游戏和启动器。")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GPU_PREF_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
        try:
            data, kind = winreg.QueryValueEx(key, exe)
        except FileNotFoundError:
            data, kind = None, winreg.REG_SZ
        if kind != winreg.REG_SZ or data != (GPU_ECO if value is None else None):
            raise ManagerError("显卡设置已被其他程序更改，已停止。")
        if value is None:
            winreg.DeleteValue(key, exe)
        else:
            winreg.SetValueEx(key, exe, 0, winreg.REG_SZ, value)


def lighting(ctx: dict, action="diagnose", key="") -> dict:
    app = ctx["app"]
    folder = app / "Data" / "Runtime" / "Native" / "SponsorPose"
    name, state, lit, missed = last_render(folder)
    devices = gpu_devices()
    lines = [
        {"active": "检测到实际调光绘制。", "blocked": "衣柜写入了数值，但渲染器拒绝使用资源堆尾部。",
         "idle": "暂未找到调光绘制记录。", "other": "检测到部分绘制缺少调光资源，原因仍需核实。"}[state]
    ]
    if name:
        lines.append(f"最近有调光记录的进程  {name}\n已调光 {lit:,} 次　缺少资源 {missed:,} 次")
    if devices:
        lines.append("显卡　" + " / ".join(devices))
    if state == "blocked":
        lines.append("同一台电脑上的多套皮肤可能同时受影响。日志标记为 top_in_use，不能据此断言显存不足。")
    if state != "active":
        lines.append("检查方法　进圆桌按 F5，在「调整」里改动亮度，等几秒后正常退出再查。只有支持光照的外观才有滑条。")
    option, token = "", ""
    if ctx.get("gameDir"):
        target = Path(ctx["gameDir"]) / "nightreign.exe"
        assert_no_reparse(target)
        if target.is_absolute() and target.is_file() and target.stat().st_size > 0 and target.drive.endswith(":"):
            exe = os.path.normcase(str(target.resolve()))
            marker = ctx["stateDir"] / "graphics-preference.json"
            current = _read_gpu_value(exe)
            owned = owns_gpu_preference(marker, exe)
            option = gpu_option(state, len(devices), current, owned)
            if option == "low" and (marker.exists() or ctx.get("runtimeMode") != "full" or not ctx.get("ok")):
                option = ""
            if ctx.get("running"):
                option = ""
                lines.append("切换显卡前请完全退出游戏和启动器。")
            elif option == "low":
                lines.append("可以仅为本游戏试用 Windows 节能显卡。切换可能降低帧率，实际选卡由系统决定。重启游戏后验证，可在这里还原。")
            elif option == "reset":
                lines.append("本工具已为该游戏设置节能显卡。还原后由 Windows 重新选择。")
            elif current is not None and state == "blocked":
                lines.append("系统已有该游戏的显卡偏好，本工具不会覆盖。")
            elif state == "blocked" and len(devices) < 2:
                lines.append("未检测到另一块可切换的硬件显卡。单卡环境需要渲染插件适配，不建议换皮肤或重装。")
            if option:
                lines.append("目标　" + exe)
                token = sha256_bytes(json.dumps([exe, option, name, devices, current]).encode())
                if action == option and key and key == token:
                    apply_gpu_edit(action, exe, marker, lambda: _read_gpu_value(exe),
                                   lambda val: _set_gpu_value(exe, val))
                    return {"ok": True, "status": "设置完成",
                            "message": "已还原原有的系统选卡方式。" if option == "reset" else
                            "仅为该游戏设置了节能显卡。请启动游戏试调亮度，再查看诊断。"}
    if action != "diagnose":
        raise ManagerError("诊断结果或系统偏好已变化，请重新检查。")
    return {"ok": True, "status": "衣柜调光", "message": "\n\n".join(lines), "gpuMode": option, "gpuKey": token}



def check_wardrobe_references(menu_dir: Path, model: int | None, voice_id: int) -> tuple[bool, bool]:
    """Return (skin_in_use, voice_in_use) from WardrobePanel selections/voice-selected."""
    skin_used = False
    voice_used = False
    v_tokens = {str(voice_id), str(voice_id + 10)}
    vsel = menu_dir / "voice-selected.txt"
    if vsel.is_file():
        if vsel.read_text("utf-8-sig", errors="replace").strip() in v_tokens:
            voice_used = True
    sel = menu_dir / "selections.txt"
    if sel.is_file():
        for line in sel.read_text("utf-8-sig", errors="replace").splitlines():
            t = line.split()
            if len(t) >= 10 and t[0].isdigit():
                if model is not None and str(model) in t[2:7]:
                    skin_used = True
                if t[9] in v_tokens:
                    voice_used = True
    return skin_used, voice_used


def is_legacy_pose_ours(pose_path: Path, expected_bone_names_sha: str, expected_internal_name: str) -> bool:
    if not pose_path.is_file():
        return False
    try:
        obj = json.loads(pose_path.read_bytes().decode("utf-8-sig"))
    except Exception:
        return False
    if obj.get("schema") != "EldenNR.PoseRetarget.Profile.v1":
        return False
    if str(obj.get("name", "")).casefold() != expected_internal_name.casefold():
        return False
    target = obj.get("target")
    if not isinstance(target, list) or not target:
        return False
    bones_sha = sha256_bytes("\n".join(str(b.get("name", "")) for b in target).encode("utf-8"))
    return bones_sha == expected_bone_names_sha


def scan_voices(
    app_data: Path,
    pack_voice: dict[str, Any],
    receipt: dict[str, Any] | None,
    verified_pack: Path | None = None,
) -> dict[str, Any]:
    """Inspect installed voice & voice icon and detect any conflicts with other packs."""
    if not pack_voice.get("enabled"):
        return {"state": "absent_payload", "managed": False, "detail": "本包只含外观与姿态，保留原有语音。", "clipCount": 0}
    panel_dir = app_data / "Runtime" / "Native" / "WardrobePanel"
    menu_dir = panel_dir / "WardrobePanel"
    icons_dir = menu_dir / "icons"
    user_voices_dir = app_data / "Skins" / "_voices"
    builtin_voices_dir = panel_dir / "voice-packs"

    vid = int(pack_voice["id"])
    v_name = pack_voice["nrvoiceName"]
    i_name = pack_voice["iconName"]
    v_dest = user_voices_dir / v_name
    i_dest = icons_dir / i_name
    expected_v_sha = pack_voice["nrvoiceSha256"]
    expected_i_sha = pack_voice["iconSha256"]
    legacy_v_shas = set(pack_voice.get("legacyVoiceSha256", []))
    legacy_i_shas = set(pack_voice.get("legacyIconSha256", []))
    our_media_ids = set(pack_voice.get("mediaIds", []))

    vp_marker = panel_dir / "VoicePack.v1"
    voice_supported = vp_marker.is_file() and vp_marker.read_text("utf-8-sig", errors="replace").strip() == "NRVOICE1"

    result: dict[str, Any] = {
        "supported": voice_supported,
        "voiceDest": v_dest,
        "iconDest": i_dest,
        "state": "absent",  # absent | ok | legacy | corrupt | conflict | unsupported
        "detail": "",
        "conflicts": [],
        "managed": False,
        "fullCount": 0,
    }
    if not voice_supported:
        result["state"] = "unsupported"
        result["detail"] = "当前衣柜目录缺少 VoicePack.v1（NRVOICE1），不支持独立语音"
        return result

    for d in (user_voices_dir, icons_dir):
        if d.exists():
            assert_no_reparse(d)

    # Check if receipt tracks our voice files or cryptographic match proves ownership
    receipt_v_sha = (receipt or {}).get("voiceFiles", {}).get(v_name)
    receipt_i_sha = (receipt or {}).get("voiceFiles", {}).get(i_name)
    v_exists = v_dest.is_file()
    i_exists = i_dest.is_file()
    v_sha = sha256_file(v_dest) if v_exists else None
    i_sha = sha256_file(i_dest) if i_exists else None

    v_is_ours = False
    i_is_ours = False
    if v_exists:
        assert_no_reparse(v_dest)
        if v_sha == expected_v_sha or v_sha in legacy_v_shas or (receipt_v_sha and v_sha == receipt_v_sha):
            v_is_ours = True
        elif receipt_v_sha and receipt_v_sha == expected_v_sha and receipt.get("voiceInstalled") and verified_pack:
            # A receipt only owns the recorded content. For a damaged audio stream,
            # also recognize the exact signed header, including its content digest.
            with zipfile.ZipFile(verified_pack) as bundle, bundle.open(pack_voice["nrvoiceFile"]) as src, v_dest.open("rb") as dest:
                signed_header = src.read(256)
                v_is_ours = len(signed_header) == 256 and dest.read(256) == signed_header
    if i_exists:
        assert_no_reparse(i_dest)
        if i_sha == expected_i_sha or i_sha in legacy_i_shas or (receipt_i_sha and i_sha == receipt_i_sha):
            i_is_ours = True

    # Scan all other voice files & icons for conflicts
    conflicts: list[str] = []
    full_count = 0
    for folder in (user_voices_dir, builtin_voices_dir):
        if not folder.is_dir():
            continue
        assert_no_reparse(folder)
        for f in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
            if f == v_dest:
                continue
            if re.match(rf"^{vid}[.-]", f.name):
                conflicts.append(f"存在占用编号 {vid} 的其他语音文件：{f.name}")
                continue
            if not f.name.lower().endswith(".nrvoice") or not f.is_file():
                continue
            assert_no_reparse(f)
            try:
                with f.open("rb") as inp:
                    hdr = inp.read(256)
                    if len(hdr) != 256 or hdr[:8] != b"NRVOICE1":
                        continue
                    f_vid, f_kind, f_icon, f_n, f_size = struct.unpack_from("<5I", hdr, 8)
                    lbl_len = struct.unpack_from("<I", hdr, 36)[0]
                    f_lbl = hdr[40 : 40 + min(lbl_len, 184)].decode("utf-8", errors="replace")
                    if f_vid == vid or f_icon == vid:
                        conflicts.append(f"语音或图标编号 {vid} 与 {f.name} 冲突")
                    if f_lbl == pack_voice["label"]:
                        conflicts.append(f"存在同名语音「{f_lbl}」：{f.name}")
                    if f_kind == 0:
                        full_count += 1
                    if f_n <= 4096 and f_size == f.stat().st_size:
                        for _ in range(f_n):
                            ent = inp.read(24)
                            if len(ent) < 24:
                                break
                            mid = struct.unpack_from("<I", ent, 0)[0]
                            if mid in our_media_ids:
                                conflicts.append(f"音频条目编号 {mid} 与 {f.name} 冲突")
                                break
            except OSError:
                continue

    if icons_dir.is_dir():
        for f in icons_dir.glob(f"{vid}.*"):
            if f == i_dest and i_is_ours:
                continue
            conflicts.append(f"语音头像编号 {vid} 已被占用：{f.name}")

    if v_exists and not v_is_ours:
        conflicts.append(f"目标语音文件已存在且来源未知：{v_name}")
    if i_exists and not i_is_ours:
        conflicts.append(f"目标头像文件已存在且来源未知：{i_name}")
    if full_count >= 512 and not v_is_ours:
        conflicts.append("整合包独立语音数量已达 512 上限")

    result["conflicts"] = conflicts
    result["fullCount"] = full_count

    if conflicts:
        result["state"] = "conflict"
        result["detail"] = "；".join(conflicts[:2])
        return result

    if not v_exists and not i_exists:
        if receipt and receipt.get("voiceInstalled"):
            result["state"] = "corrupt"
            result["managed"] = True
            result["detail"] = "受管语音与头像文件已丢失，可修复或补装"
        else:
            result["state"] = "absent"
            result["detail"] = "尚未安装角色语音"
        return result

    if v_exists and i_exists and v_sha == expected_v_sha and i_sha == expected_i_sha:
        result["state"] = "ok"
        result["managed"] = True
        result["detail"] = f"{PRODUCT} · 语音（{pack_voice['clipCount']} 段）与渲染头像 27165.png 校验通过"
        return result

    if (v_exists and v_sha in legacy_v_shas) and (not i_exists or i_sha in legacy_i_shas or i_sha == expected_i_sha):
        result["state"] = "legacy"
        result["managed"] = bool(receipt and receipt.get("voiceInstalled"))
        result["detail"] = f"发现旧版语音，更新后将统一更名为 {PRODUCT} 并更换渲染头像"
        return result

    if (
        receipt
        and receipt.get("voiceInstalled")
        and v_exists
        and i_exists
        and v_sha == receipt_v_sha
        and i_sha == receipt_i_sha
    ):
        # Installed by an older/different version of this manager cleanly
        result["state"] = "outdated"
        result["managed"] = True
        result["detail"] = f"已装语音版本与当前离线包不同，可随更新同步"
        return result

    result["state"] = "corrupt"
    result["managed"] = bool(v_is_ours or i_is_ours)
    missing_bits = []
    if not v_exists:
        missing_bits.append(f"缺少 {v_name}")
    elif v_sha != expected_v_sha:
        missing_bits.append(f"{v_name} 校验不符")
    if not i_exists:
        missing_bits.append(f"缺少 {i_name}")
    elif i_sha != expected_i_sha:
        missing_bits.append(f"{i_name} 校验不符")
    result["detail"] = "，".join(missing_bits) + "，可执行修复"
    return result


def find_unregistered_custom_poses(
    pose_dir: Path,
    pose_cfg: dict[str, Any],
    user_rows: list[dict[str, Any]],
    own_slot: int | None,
    own_pose_file: str,
) -> list[dict[str, Any]]:
    """Detect other installed custom skins whose valid pose JSONs exist on disk but were wiped from config.toml."""
    if not pose_dir.is_dir():
        return []
    other_rows = {r["slot"]: r for r in user_rows if r["slot"] != own_slot}
    if not other_rows:
        return []

    reg_files = {str(p.get("file", "")).casefold() for p in pose_cfg.get("profiles", [])}
    reg_names: set[str] = set()
    reg_ids: set[int] = set()
    for p in pose_cfg.get("profiles", []):
        pf = pose_dir / str(p.get("file", ""))
        if pf.is_file():
            try:
                obj = json.loads(pf.read_bytes().decode("utf-8-sig"))
                reg_names.add(str(obj.get("name", "")).casefold())
                for sid in obj.get("skinIds", []):
                    if type(sid) is int:
                        reg_ids.add(sid)
            except Exception:
                continue

    found: list[dict[str, Any]] = []
    seen_names: set[str] = set(reg_names)
    seen_ids: set[int] = set(reg_ids)

    for f in sorted(pose_dir.glob("*.json"), key=lambda x: x.name.casefold()):
        if f.name.casefold() in reg_files or f.name.casefold() == own_pose_file.casefold():
            continue
        if not re.fullmatch(r'[^\\/:*?"<>\x00-\x1f|\']+\.json', f.name) or f.name.startswith("."):
            continue
        try:
            assert_no_reparse(f)
            raw = f.read_bytes()
            obj = json.loads(raw.decode("utf-8-sig"))
        except Exception:
            continue
        if obj.get("schema") != "EldenNR.PoseRetarget.Profile.v1":
            continue
        pname = str(obj.get("name", "")).strip()
        if not pname or pname.casefold() in seen_names:
            continue
        src = obj.get("source")
        dst = obj.get("target")
        if not isinstance(src, list) or len(src) != 150 or not isinstance(dst, list) or not dst:
            continue
        sm = obj.get("secondaryMotion") or {}
        if sm.get("engine") == "native-physbone-v1":
            nodes = {n.get("bone") for c in sm.get("chains", []) for n in c.get("nodes", [])}
            if len(nodes) > 512:
                continue
        sids = obj.get("skinIds")
        if not isinstance(sids, list) or not sids or not all(type(k) is int and k > 0 for k in sids):
            continue
        if seen_ids.intersection(sids):
            continue
        matched_slots = [s for s in other_rows if set(slot_skin_ids(s)) == set(sids)]
        if len(matched_slots) != 1:
            continue
        mslot = matched_slots[0]
        seen_names.add(pname.casefold())
        seen_ids.update(sids)
        found.append(
            {
                "file": f.name,
                "name": pname,
                "slot": mslot,
                "model": 7900 + mslot,
                "skinName": str(other_rows[mslot].get("name", f"槽位{mslot + 1}")),
                "sha256": sha256_bytes(raw),
            }
        )
    return found


def analyze(
    app: Path,
    pack_path: Path,
    with_voice: bool,
    state_dir: Path,
) -> dict[str, Any]:
    """Run full read-only inspection of pack, game runtime, installed files, pose, voice, and backups."""
    ctx: dict[str, Any] = {
        "app": app,
        "packPath": pack_path,
        "bundled": pack_path.resolve() == DEFAULT_PACK.resolve(),
        "withVoice": with_voice,
        "stateDir": state_dir,
        "logs": [],
        "items": [],
        "manifest": None,
        "packSha256": None,
        "releaseId": None,
        "launcherVersion": None,
        "importDllName": None,
        "runtimeMode": "full",
        "gameVersion": "",
        "gameDir": None,
        "receipt": None,
        "running": [],
        "skinStatus": "absent",
        "slot": None,
        "freeSlot": None,
        "usedSlots": 0,
        "installedVersion": "未安装",
        "packageVersion": "",
        "needsSkinStage": False,
        "needsPoseWrite": False,
        "needsVoiceWrite": False,
        "unregisteredPeers": [],
        "skinCorrupt": False,
        "poseCorrupt": False,
        "voiceInfo": None,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "undoDir": None,
        "undoMeta": None,
        "userSkinsDoc": None,
        "userSkinsRows": [],
        "ourRow": None,
        "isManaged": False,
        "hasConflict": False,
        "fatalBlock": False,
        "status": "需要处理",
        "message": "",
        "ok": True,
    }

    assert_no_reparse(app)
    data_dir = app / "Data"
    assert_no_reparse(data_dir)
    receipt = read_receipt(state_dir)
    ctx["receipt"] = receipt

    # 0. Backup / undo status (always inspect so undo can work even if pack is invalid)
    can_undo, undo_detail, undo_dir, undo_meta = inspect_undo_state(app, state_dir)
    ctx["canUndo"] = can_undo
    ctx["undoDir"] = undo_dir
    ctx["undoMeta"] = undo_meta

    # 1. Process status
    running = running_game_processes()
    ctx["running"] = running

    # 2. Verify .gmpack signature and payload hashes
    try:
        manifest, pack_sha = inspect_pack(pack_path)
        ctx["manifest"] = manifest
        ctx["packSha256"] = pack_sha
        ctx["packageVersion"] = manifest["version"]
        src_desc = "随附包" if ctx["bundled"] else pack_path.name
        ctx["items"].append(
            {
                "name": "更新包校验",
                "state": "通过",
                "detail": f"v{manifest['version']} · RSA-3072 签名与全部载荷哈希通过（{src_desc}）",
            }
        )
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "更新包校验", "state": "无效", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "更新包无效"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo  # Keep OK=true only if user can still undo; else red error
        return ctx

    # 3. Verify game runtime version & Launcher/Runtime DLL hashes independently
    # (Hajimi Launcher can auto-update independently of the modpack)
    rel_file = data_dir / "Runtime" / "release-version.json"
    rel_info = json.loads(rel_file.read_bytes().decode("utf-8-sig"))
    release_id = str(rel_info.get("releaseId", ""))
    ctx["releaseId"] = release_id
    ctx["gameVersion"] = DISPLAY_VERSION_BY_RELEASE.get(release_id, release_id or "未知版本")

    supported_runtimes, supported_launchers = import_support(manifest)
    version_errors = []
    matched_launcher = None
    matched_import_dll = None

    if supported_runtimes and supported_launchers:
        if release_id not in supported_runtimes:
            version_errors.append(f"当前基米整合包版本 {release_id or '未知'} 不在支持列表（已适配 beta8 / beta9 / beta11 / beta13）")
        else:
            for rel_dll, expected_hash in supported_runtimes[release_id].items():
                fp = app / rel_dll
                if not fp.is_file():
                    version_errors.append(f"缺少整合包运行库 {Path(rel_dll).name}")
                else:
                    assert_no_reparse(fp)
                    if sha256_file(fp) != expected_hash:
                        version_errors.append(f"整合包运行库校验不符：{Path(rel_dll).name}")

        # Match launcher assemblies against any verified launcher release (1.3.3 -> Import8, 1.3.4 -> Import9, 1.3.5 -> Import11)
        launcher_missing = []
        launcher_hashes: dict[str, str] = {}
        for dll_name in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll"):
            fp = app / dll_name
            if not fp.is_file():
                launcher_missing.append(dll_name)
            else:
                assert_no_reparse(fp)
                launcher_hashes[dll_name] = sha256_file(fp)
        if launcher_missing:
            version_errors.append(f"缺少启动器核心文件：{', '.join(launcher_missing)}")
        else:
            for lver, lmeta in supported_launchers.items():
                if lmeta.get("files") == launcher_hashes:
                    matched_launcher = lver
                    matched_import_dll = lmeta.get("importDll")
                    break
            if matched_launcher is None:
                version_errors.append("启动器程序集版本不在支持列表（已适配启动器 1.3.3 / 1.3.4 / 1.3.5 / 1.3.6 / 1.3.7）")
            else:
                if matched_import_dll not in IMPORT_DLL_BY_RELEASE.values():
                    raise ManagerError("离线包指定了未知导入模块。")
                import_dll = ROOT / matched_import_dll
                assert_no_reparse(import_dll)
                if not import_dll.is_file():
                    version_errors.append(f"管理器缺少对应导入模块：{import_dll.name}")
    else:
        supported = manifest.get("supportedVersions", {})
        if release_id not in supported or release_id not in IMPORT_DLL_BY_RELEASE:
            version_errors.append(f"当前基米版本 {release_id or '未知'} 不在支持列表（已适配 beta8 / beta9 / beta11 / beta13）")
        else:
            for rel_dll, expected_hash in supported[release_id].items():
                fp = app / rel_dll
                if not fp.is_file():
                    version_errors.append(f"缺少运行库 {rel_dll}")
                else:
                    assert_no_reparse(fp)
                    if sha256_file(fp) != expected_hash:
                        version_errors.append(f"运行库校验不符：{Path(rel_dll).name}")
            matched_import_dll = IMPORT_DLL_BY_RELEASE[release_id]
            import_dll = ROOT / matched_import_dll
            if not import_dll.is_file():
                version_errors.append(f"管理器缺少对应导入模块：{import_dll.name}")

    ctx["launcherVersion"] = matched_launcher
    ctx["importDllName"] = matched_import_dll

    userskins_v2 = data_dir / "Runtime" / "Native" / "WardrobePanel" / "UserSkins.v2"
    if not userskins_v2.is_file():
        version_errors.append("缺少 30 槽衣柜标记 UserSkins.v2")

    # Locate gameDirectory from settings-v1.json
    settings_path = data_dir / "settings-v1.json"
    game_dir = None
    game_dir_err = None
    if settings_path.is_file():
        try:
            gd_raw = json.loads(settings_path.read_bytes().decode("utf-8-sig")).get("gameDirectory", "")
            if gd_raw:
                cand = Path(gd_raw)
                if (cand / "nightreign.exe").is_file() and (cand / "oo2core_9_win64.dll").is_file():
                    game_dir = cand
                else:
                    game_dir_err = f"游戏本体目录缺少 nightreign.exe 或 oo2core_9_win64.dll：{gd_raw}"
            else:
                game_dir_err = "settings-v1.json 未配置 gameDirectory"
        except Exception as exc:
            game_dir_err = f"读取 settings-v1.json 失败：{exc}"
    else:
        game_dir_err = "缺少 settings-v1.json（请先启动一次基米启动器绑定游戏目录）"
    ctx["gameDir"] = game_dir

    if version_errors:
        # Check whether structural schemas are still compatible for cross-version pose/voice repair (e.g. beta10+)
        pose_cfg_path_probe = data_dir / "Runtime" / "Native" / "SponsorPose" / "pose-retarget" / "config.toml"
        schema_compatible = False
        if userskins_v2.is_file() and pose_cfg_path_probe.is_file():
            try:
                parse_pose_config(pose_cfg_path_probe)
                read_user_skins(data_dir / "Skins" / "_user" / "user-skins.json")
                schema_compatible = True
            except ManagerError:
                schema_compatible = False
        if not schema_compatible:
            ctx["fatalBlock"] = True
            ctx["items"].append({"name": "游戏版本", "state": "不支持", "detail": "；".join(version_errors)})
            ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
            ctx["status"] = "版本不支持"
            ctx["message"] = version_errors[0]
            ctx["ok"] = can_undo
            return ctx
        ctx["runtimeMode"] = "compat"
        ctx["items"].append(
            {
                "name": "游戏版本",
                "state": "待检查",
                "detail": (
                    f"基米 {ctx['gameVersion']}（新版本兼容模式：支持检测与修复姿态登记/语音；"
                    "如需重新导入外观部件请等待新版管理器适配）"
                ),
            }
        )
    else:
        ctx["runtimeMode"] = "full"
        l_note = f" / 启动器 {matched_launcher}" if matched_launcher else ""
        gd_note = " · 游戏本体目录已定位" if game_dir else f" · 注意：{game_dir_err}"
        ctx["items"].append(
            {
                "name": "游戏版本",
                "state": "正常" if game_dir else "待检查",
                "detail": f"基米 {ctx['gameVersion']}{l_note} · 核心运行库校验通过 · 支持 30 个自制槽位{gd_note}",
            }
        )

    # 4. Process status row
    if running:
        ctx["items"].append(
            {
                "name": "运行状态",
                "state": "待处理",
                "detail": f"检测到正在运行（{', '.join(running)}），执行变更前请先完全退出游戏和启动器（含托盘）",
            }
        )
    else:
        ctx["items"].append({"name": "运行状态", "state": "正常", "detail": "未检测到游戏或基米启动器运行"})

    # 5. Inspect user-skins.json, parts, LOD, face, materials, pose-retarget
    skin_meta = manifest["skin"]
    pose_meta = manifest["pose"]
    voice_meta = manifest["voice"]
    with_voice = bool(with_voice and voice_meta.get("enabled"))
    ctx["withVoice"] = with_voice

    user_root = data_dir / "Skins" / "_user"
    user_manifest_path = user_root / "user-skins.json"
    pose_dir = data_dir / "Runtime" / "Native" / "SponsorPose" / "pose-retarget"
    config_toml_path = pose_dir / "config.toml"
    pose_json_path = pose_dir / pose_meta["file"]
    menu_dir = data_dir / "Runtime" / "Native" / "WardrobePanel" / "WardrobePanel"

    # Keep a snapshot of the shared wardrobe documents. Abort if a second manager changes
    # either one while Gemini is staging assets, even if the game is not running.
    ctx["shared"] = {
        p: sha256_file(p) if p.is_file() else None
        for p in (user_manifest_path, config_toml_path, pose_json_path, state_dir / "receipt.json")
    }
    try:
        us_doc, rows = read_user_skins(user_manifest_path)
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "高精度外观", "state": "损坏", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "清单异常"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo
        return ctx

    ctx["userSkinsDoc"] = us_doc
    ctx["userSkinsRows"] = rows
    occupied_slots = {r["slot"] for r in rows}
    ctx["usedSlots"] = len(occupied_slots)
    free_slots = [s for s in range(30) if s not in occupied_slots]
    ctx["freeSlot"] = free_slots[0] if free_slots else None

    try:
        pose_cfg = parse_pose_config(config_toml_path)
    except ManagerError as exc:
        ctx["fatalBlock"] = True
        ctx["items"].append({"name": "姿态与物理", "state": "异常", "detail": str(exc)})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "姿态配置异常"
        ctx["message"] = str(exc)
        ctx["ok"] = can_undo
        return ctx

    pose_ours_on_disk = is_legacy_pose_ours(
        pose_json_path, pose_meta["targetBoneNamesSha256"], pose_meta["internalName"]
    )

    # Classify rows in user-skins.json into our rows vs name conflicts
    known_names = {skin_meta["name"].casefold(), *(n.casefold() for n in skin_meta.get("legacyNames", []))}
    our_matches: list[dict[str, Any]] = []
    stranger_conflicts: list[dict[str, Any]] = []
    for r in rows:
        is_print = r.get("print") == skin_meta["print"]
        is_receipt_slot = bool(receipt and r["slot"] == receipt.get("slot") and r.get("source") == skin_meta["sourceModel"])
        if is_print or is_receipt_slot:
            our_matches.append(r)
        elif str(r.get("name", "")).casefold() in known_names:
            stranger_conflicts.append(r)

    if stranger_conflicts:
        ctx["hasConflict"] = True
        desc = "、".join(f"第 {r['slot'] + 1} 格（{r['model']} / {r['name']}）" for r in stranger_conflicts)
        ctx["items"].append(
            {
                "name": "高精度外观",
                "state": "冲突",
                "detail": f"检测到同名但来源不同的皮肤（{desc}），已停止自动覆盖以保护原有外观",
            }
        )
    elif len(our_matches) > 1:
        ctx["hasConflict"] = True
        desc = "、".join(f"第 {r['slot'] + 1} 格（{r['model']} / {r['name']}）" for r in our_matches)
        ctx["items"].append(
            {
                "name": "高精度外观",
                "state": "冲突",
                "detail": f"同时发现多个 {PRODUCT} 条目（{desc}），请先在基米启动器移除多余副本后再管理",
            }
        )

    our_row = our_matches[0] if len(our_matches) == 1 and not ctx["hasConflict"] else None
    ctx["ourRow"] = our_row
    voice_info = scan_voices(data_dir, voice_meta, receipt, pack_path)
    ctx["voiceInfo"] = voice_info
    # If receipt exists but user completely removed skin, parts, face, pose, and voice externally, treat as fresh absent
    if our_row is None and receipt is not None:
        r_slot = receipt.get("slot")
        r_model = 7900 + r_slot if isinstance(r_slot, int) and 0 <= r_slot < 30 else None
        has_any_skin_file = False
        if r_model is not None:
            parts_dir_chk = user_root / "content" / "parts"
            has_any_skin_file = any(
                (parts_dir_chk / fn).exists() for fn in skin_meta["slots"][str(r_slot)]["files"]
            ) or (user_root / "faces" / f"{r_model}.bin").exists()
        if not has_any_skin_file and not pose_json_path.exists() and not voice_info["managed"]:
            receipt = None
            ctx["receipt"] = None
            # Refresh voice ownership after a clean re-extraction.
            voice_info = scan_voices(data_dir, voice_meta, None)
            ctx["voiceInfo"] = voice_info

    active_slot = our_row["slot"] if our_row else (receipt.get("slot") if receipt and receipt.get("slot") not in occupied_slots else None)
    ctx["slot"] = active_slot

    if voice_info["state"] == "conflict" and with_voice:
        ctx["hasConflict"] = True

    if ctx["hasConflict"]:
        # Still display remaining diagnostic rows cleanly
        if voice_info["state"] == "conflict":
            ctx["items"].append({"name": "角色语音与头像", "state": "冲突", "detail": voice_info["detail"]})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "存在冲突"
        ctx["message"] = "检测到同名或编号冲突，未执行任何修改。请查看检测结果排查。"
        ctx["ok"] = True
        return ctx

    problem = migration_problem(receipt, manifest["version"], pack_sha)
    if problem:
        ctx.update(status="不兼容", message=problem, installedVersion=str(receipt.get("version", "")),
                   canInstall=False, canRepair=False, canUninstall=False, fatalBlock=True)
        ctx["items"].append({"name": "安装包与收据", "state": "不兼容", "detail": problem})
        return ctx

    # Check pose config for conflicts against target slot (active_slot or free_slot)
    target_slot_for_check = active_slot if active_slot is not None else ctx["freeSlot"]
    pose_conflict_msg = None
    pose_entries = pose_cfg.get("profiles", [])
    matching_pose_entries = [
        p for p in pose_entries if str(p.get("file", "")).casefold() == pose_meta["file"].casefold()
    ]
    if len(matching_pose_entries) > 1:
        pose_conflict_msg = f"config.toml 中存在多条重复的 {pose_meta['file']} 登记"
    elif pose_json_path.is_file() and not pose_ours_on_disk:
        pose_conflict_msg = f"pose-retarget 目录中已有非本套的同名文件 {pose_meta['file']}"
    elif target_slot_for_check is not None:
        want_ids = set(slot_skin_ids(target_slot_for_check))
        for p in pose_entries:
            fn = str(p.get("file", ""))
            if fn.casefold() == pose_meta["file"].casefold():
                continue
            other_path = pose_dir / fn
            if other_path.is_file():
                try:
                    other_obj = json.loads(other_path.read_bytes().decode("utf-8-sig"))
                    if str(other_obj.get("name", "")).casefold() == pose_meta["internalName"].casefold():
                        pose_conflict_msg = f"其他姿态文件 {fn} 占用了相同内部名称 {pose_meta['internalName']}"
                        break
                    overlap = want_ids.intersection(other_obj.get("skinIds", []))
                    if overlap:
                        pose_conflict_msg = f"目标槽位编号与 {fn} 冲突：{sorted(overlap)[:3]}"
                        break
                except Exception:
                    continue

    if pose_conflict_msg:
        ctx["hasConflict"] = True
        ctx["items"].append({"name": "姿态与物理", "state": "冲突", "detail": pose_conflict_msg})
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["status"] = "存在冲突"
        ctx["message"] = pose_conflict_msg
        ctx["ok"] = True
        return ctx

    # Now evaluate skin / LOD / face / pose / voice in detail!
    if our_row is None and receipt is None:
        # Completely fresh (not installed)
        ctx["skinStatus"] = "absent"
        ctx["installedVersion"] = "未安装"
        if ctx["freeSlot"] is None:
            ctx["items"].append(
                {
                    "name": "高精度外观",
                    "state": "不可用",
                    "detail": "30 个自制槽位已全部占满，请先在基米启动器腾出 1 个空位",
                }
            )
            ctx["items"].append({"name": "远景外观", "state": "未安装", "detail": "待有空闲槽位后安装"})
            ctx["items"].append({"name": "动态表情", "state": "未安装", "detail": "待有空闲槽位后安装"})
            ctx["items"].append({"name": "姿态与物理", "state": "未安装", "detail": "待有空闲槽位后安装"})
        else:
            fs = ctx["freeSlot"]
            ctx["items"].append(
                {
                    "name": "高精度外观",
                    "state": "未安装",
                    "detail": f"当前已占 {ctx['usedSlots']}/30 格，将自动安装到第 {fs + 1} 格（{7900 + fs}）并命名为 {PRODUCT}",
                }
            )
            ctx["items"].append(
                {
                    "name": "远景外观",
                    "state": "未安装",
                    "detail": "包含独立压缩远景件（与近景共用骨架，保留完整几何）",
                }
            )
            ctx["items"].append(
                {"name": "动态表情", "state": "未安装", "detail": "包含 16 组面部形变与自动眨眼"}
            )
            ctx["items"].append(
                {"name": "姿态与物理", "state": "未安装", "detail": "包含 311 根骨骼与 160 根物理骨配置"}
            )
            ctx["needsSkinStage"] = True
            ctx["needsPoseWrite"] = True

        # Voice row
        _append_voice_row(ctx, voice_info, with_voice)
        ctx["items"].append(
            {
                "name": "名称与头像",
                "state": "正常",
                "detail": f"管理器显示「{PRODUCT}」专属头像，衣柜皮肤卡片沿用游戏图标。",
            }
        )
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})

        if ctx["runtimeMode"] != "full":
            ctx["status"] = "版本不支持"
            ctx["message"] = f"当前基米版本（{ctx['gameVersion']}）尚未收录导入模块，暂不支持全新安装，请等待新版管理器适配。"
            ctx["canInstall"] = False
        elif ctx["freeSlot"] is None:
            ctx["status"] = "槽位已满"
            ctx["message"] = "基米 30 个自制槽位已满，请先释放一个槽位再安装。"
            ctx["canInstall"] = False
        elif game_dir is None:
            ctx["status"] = "缺少游戏本体"
            ctx["message"] = game_dir_err or "未找到游戏本体目录，无法执行导入。"
            ctx["canInstall"] = False
        else:
            ctx["status"] = "未安装"
            ctx["message"] = f"环境校验通过，可一键安装「{PRODUCT}」v{manifest['version']} 到第 {ctx['freeSlot'] + 1} 格。"
            ctx["canInstall"] = True
            ctx["needsVoiceWrite"] = with_voice and voice_info["state"] != "ok"
        if voice_info["managed"]:
            ctx["canUninstall"] = True
        return ctx

    # Otherwise: either our_row exists OR receipt exists (possibly skin row got deleted externally -> needs repair!)
    slot = active_slot
    if slot is None:
        # Receipt existed, slot was taken by another skin, and our skin row is gone
        ctx["skinStatus"] = "corrupt"
        ctx["installedVersion"] = receipt.get("version", "已受损") if receipt else "已受损"
        ctx["isManaged"] = True
        ctx["items"].append(
            {
                "name": "高精度外观",
                "state": "缺失",
                "detail": f"原登记槽位已丢失或被占用，请先卸载残留记录或重新安装到空位",
            }
        )
        _append_voice_row(ctx, voice_info, with_voice)
        ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})
        ctx["canUninstall"] = True
        ctx["status"] = "缺失"
        ctx["message"] = "上次安装的皮肤记录已丢失且原槽位被其他皮肤占用。可卸载清理残留或撤销变更。"
        return ctx

    model = 7900 + slot
    expected_slot = skin_meta["slots"][str(slot)]
    expected_files: dict[str, dict[str, Any]] = expected_slot["files"]
    parts_dir = user_root / "content" / "parts"
    faces_dir = user_root / "faces"
    mats_dir = user_root / "materials"

    # Check HQ parts (non _l)
    hq_missing, hq_mismatch = [], []
    lod_missing, lod_mismatch, lod_same_as_hq = [], [], []
    row_files_map = {f["name"]: f for f in (our_row.get("files", []) if our_row else [])}

    for fname, fmeta in expected_files.items():
        fp = parts_dir / fname
        is_lod = "_l." in fname
        if not fp.is_file():
            (lod_missing if is_lod else hq_missing).append(fname)
            continue
        assert_no_reparse(fp)
        disk_sha = sha256_file(fp)
        manifest_entry = row_files_map.get(fname)
        manifest_ok = (
            manifest_entry is not None
            and manifest_entry.get("sha256") == fmeta["sha256"]
            and manifest_entry.get("length") == fmeta["length"]
        )
        if disk_sha != fmeta["sha256"] or not manifest_ok:
            if is_lod:
                hq_peer = parts_dir / fname.replace("_l.", ".")
                if hq_peer.is_file() and disk_sha == sha256_file(hq_peer):
                    lod_same_as_hq.append(fname)
                else:
                    lod_mismatch.append(fname)
            else:
                hq_mismatch.append(fname)

    # Check material
    mat_problems = []
    row_mats = {m.get("key"): m for m in (our_row.get("materials", []) if our_row else [])}
    for m in skin_meta.get("materials", []):
        mp = mats_dir / f"{m['key']}.matbin"
        if not mp.is_file():
            mat_problems.append(f"缺少材质 {m['key']}.matbin")
        else:
            assert_no_reparse(mp)
            if sha256_file(mp) != m["sha256"]:
                mat_problems.append(f"材质 {m['key']}.matbin 校验不符")
        rm = row_mats.get(m["key"])
        if rm is None or rm.get("sha256") != m["sha256"] or rm.get("shader") != m["shader"]:
            mat_problems.append("清单材质登记不符")

    # Check user-skins row metadata (name, glow, partInfo)
    row_meta_issues = []
    name_is_legacy = False
    if our_row is None:
        row_meta_issues.append("user-skins.json 缺少本套条目")
    else:
        if our_row.get("name") != skin_meta["name"]:
            if str(our_row.get("name", "")).casefold() in known_names:
                name_is_legacy = True
                row_meta_issues.append(f"名称为旧名「{our_row.get('name')}」")
            else:
                row_meta_issues.append(f"名称不符「{our_row.get('name')}」")
        if our_row.get("glow") != skin_meta["glow"]:
            row_meta_issues.append("光晕标记不符")
        if our_row.get("partInfo") != skin_meta.get("partInfo"):
            row_meta_issues.append("星饰光晕开关标记不符")

    # Check face.bin
    face_path = faces_dir / f"{model}.bin"
    face_state = "ok"
    face_detail = f"faces/{model}.bin 校验通过（16 组表情 · 10 名英雄编号匹配）"
    if not face_path.is_file():
        face_state = "missing"
        face_detail = f"缺少 faces/{model}.bin（无 16 组动态表情）"
    else:
        assert_no_reparse(face_path)
        raw_face = face_path.read_bytes()
        ids_ok = len(raw_face) >= 184 and list(struct.unpack_from("<10I", raw_face, 144)) == slot_skin_ids(slot)
        if sha256_bytes(raw_face) != expected_slot["faceSha256"] or not ids_ok:
            face_state = "mismatch"
            face_detail = f"faces/{model}.bin 哈希或英雄编号不符"

    # Check pose-retarget/Gemini_Classic.json and config.toml
    with zipfile.ZipFile(pack_path, "r") as z:
        expected_pose_bytes = build_pose_bytes(z.read(pose_meta["templateFile"]), slot)
    expected_pose_sha = sha256_bytes(expected_pose_bytes)

    pose_state = "ok"
    pose_detail = f"姿态配置与 config.toml 哈希通过（10 名英雄 · {model}）"
    pose_exact_match = False
    if not pose_json_path.is_file():
        pose_state = "missing"
        pose_detail = f"缺少姿态配置文件 {pose_meta['file']}"
    else:
        assert_no_reparse(pose_json_path)
        disk_pose_bytes = pose_json_path.read_bytes()
        disk_pose_sha = sha256_bytes(disk_pose_bytes)
        entry_ok = (
            len(matching_pose_entries) == 1
            and str(matching_pose_entries[0].get("sha256", "")).lower() == disk_pose_sha
        )
        try:
            disk_pose_obj = json.loads(disk_pose_bytes.decode("utf-8-sig"))
        except Exception:
            disk_pose_obj = None
        expected_pose_obj = json.loads(expected_pose_bytes.decode("utf-8"))

        if disk_pose_sha == expected_pose_sha and entry_ok:
            pose_state = "ok"
            pose_exact_match = True
        elif disk_pose_obj == expected_pose_obj and entry_ok:
            # Semantic match (e.g. legacy CRLF vs LF) with valid config.toml hash
            pose_state = "ok"
            pose_exact_match = True
            pose_detail = f"姿态配置与 config.toml 哈希一致（10 名英雄 · {model}）"
        elif not entry_ok:
            pose_state = "corrupt"
            pose_detail = (
                "config.toml 未登记本套姿态"
                if not matching_pose_entries
                else "config.toml 登记哈希与磁盘姿态文件不符"
            )
        elif disk_pose_obj and disk_pose_obj.get("skinIds") != slot_skin_ids(slot):
            pose_state = "mismatch"
            pose_detail = f"姿态文件绑定的英雄编号与当前槽位 {model} 不一致"
        else:
            pose_state = "outdated"
            pose_detail = "姿态配置与当前离线包存在版本差异，可随更新同步"

    # Determine version relationship & managed ownership
    all_skin_exact = (
        not hq_missing
        and not hq_mismatch
        and not lod_missing
        and not lod_mismatch
        and not lod_same_as_hq
        and not mat_problems
        and not row_meta_issues
        and face_state == "ok"
    )
    if receipt is None and our_row is not None and not all_skin_exact:
        problem = "无法确认已装外观的正式发布版本，已保留原槽位和现有文件。"
        ctx.update(status="不兼容", message=problem, installedVersion="未知",
                   canInstall=False, canRepair=False, canUninstall=False, fatalBlock=True)
        ctx["items"].append({"name": "安装包与收据", "state": "不兼容", "detail": problem})
        return ctx

    is_managed = receipt is not None or (all_skin_exact and pose_exact_match)
    ctx["isManaged"] = is_managed

    pack_ver_tuple = parse_semver(manifest["version"])
    if receipt is not None:
        inst_ver = str(receipt.get("version", ""))
        inst_ver_tuple = parse_semver(inst_ver)
        ctx["installedVersion"] = inst_ver or "未知"
    elif all_skin_exact and pose_exact_match:
        inst_ver = manifest["version"]
        inst_ver_tuple = pack_ver_tuple
        ctx["installedVersion"] = inst_ver
    else:
        inst_ver = "旧版"
        inst_ver_tuple = None
        ctx["installedVersion"] = "旧版"

    is_upgrade = False
    is_downgrade = False
    if inst_ver_tuple is not None and pack_ver_tuple is not None:
        if inst_ver_tuple < pack_ver_tuple:
            is_upgrade = True
        elif inst_ver_tuple > pack_ver_tuple:
            is_downgrade = True

    # For receipt-tracked same-version installs, distinguish clean vs corrupted
    # With a confirmed earlier release, differences describe an available update.
    # Build HQ row
    if not hq_missing and not hq_mismatch and not mat_problems and not row_meta_issues:
        hq_row_state = "正常"
        hq_row_detail = f"{PRODUCT} · 第 {slot + 1} 格（{model}），4 个近景件与星饰光晕开关校验通过"
    elif is_upgrade and not hq_missing:
        hq_row_state = "待更新"
        reasons = []
        if name_is_legacy:
            reasons.append(f"旧名「{our_row.get('name')}」将统一为「{PRODUCT}」")
        if hq_mismatch:
            reasons.append(f"近景件可升级（{len(hq_mismatch)} 个）")
        if mat_problems:
            reasons.append("材质/开关标记将更新")
        hq_row_detail = f"第 {slot + 1} 格（{model}）：" + ("；".join(reasons) or "将沿用原槽位原地升级")
    elif is_downgrade:
        hq_row_state = "不兼容"
        hq_row_detail = f"已装版本 v{inst_ver} 高于所选包 v{manifest['version']}，不支持降级"
    else:
        hq_row_state = "缺失" if hq_missing and not hq_mismatch else "损坏"
        bits = []
        if hq_missing:
            bits.append(f"缺少 {', '.join(hq_missing[:2])}")
        if hq_mismatch:
            bits.append(f"校验不符 {', '.join(hq_mismatch[:2])}")
        bits.extend(mat_problems[:2])
        bits.extend(row_meta_issues[:2])
        hq_row_detail = f"第 {slot + 1} 格（{model}）：" + "；".join(bits)
        ctx["skinCorrupt"] = True

    # Build LOD row
    if not lod_missing and not lod_mismatch and not lod_same_as_hq:
        lod_row_state = "正常"
        lod_row_detail = "4 个独立远景件哈希通过"
    elif is_upgrade and (lod_same_as_hq or lod_mismatch):
        lod_row_state = "待更新"
        lod_row_detail = (
            "当前仍复用高清件作为远景，更新后替换为独立压缩远景件"
            if lod_same_as_hq
            else "更新包包含新版远景件"
        )
    elif is_downgrade:
        lod_row_state = "差异"
        lod_row_detail = "与较低版本离线包不一致"
    else:
        lod_row_state = "缺失" if lod_missing else "损坏"
        bad = lod_missing or lod_mismatch or lod_same_as_hq
        lod_row_detail = f"远景件异常：{', '.join(bad[:2])}"
        ctx["skinCorrupt"] = True

    # Build Face row
    if face_state == "ok":
        face_row_state = "正常"
        face_row_detail = face_detail
    elif is_upgrade and face_state == "missing":
        face_row_state = "缺失"
        face_row_detail = "当前没有本套面部形变，更新后启用 16 组表情与自动眨眼"
    elif is_upgrade:
        face_row_state = "待更新"
        face_row_detail = "更新后同步新版面部形变文件"
    elif is_downgrade:
        face_row_state = "差异"
        face_row_detail = "与较低版本离线包不一致"
    else:
        face_row_state = "缺失" if face_state == "missing" else "损坏"
        face_row_detail = face_detail
        ctx["skinCorrupt"] = True

    # Build Pose row
    if pose_state == "ok":
        pose_row_state = "正常"
        pose_row_detail = pose_detail
    elif is_upgrade and pose_state in ("outdated", "mismatch"):
        pose_row_state = "待更新"
        pose_row_detail = pose_detail
    elif is_downgrade:
        pose_row_state = "差异"
        pose_row_detail = "与较低版本离线包不一致"
    else:
        pose_row_state = "缺失" if pose_state == "missing" else "损坏"
        pose_row_detail = pose_detail
        ctx["poseCorrupt"] = True

    skin_in_use, voice_in_use = check_wardrobe_references(menu_dir, model, int(voice_meta["id"]))
    if skin_in_use:
        hq_row_detail += "（当前衣柜已穿戴）"

    voice_in_use = voice_in_use and bool(voice_meta.get("enabled"))
    # Detect other installed custom skins whose valid pose JSONs were dropped from config.toml (e.g. after Hajimi update)
    unregistered_peers = find_unregistered_custom_poses(pose_dir, pose_cfg, rows, slot, pose_meta["file"])
    ctx["unregisteredPeers"] = unregistered_peers

    ctx["items"].append({"name": "高精度外观", "state": hq_row_state, "detail": hq_row_detail})
    ctx["items"].append({"name": "远景外观", "state": lod_row_state, "detail": lod_row_detail})
    ctx["items"].append({"name": "动态表情", "state": face_row_state, "detail": face_row_detail})
    ctx["items"].append({"name": "姿态与物理", "state": pose_row_state, "detail": pose_row_detail})
    if unregistered_peers:
        pnames = "、".join(p["skinName"] for p in unregistered_peers[:4]) + (
            f" 等 {len(unregistered_peers)} 套" if len(unregistered_peers) > 4 else ""
        )
        ctx["items"].append(
            {
                "name": "其他自制姿态",
                "state": "缺失",
                "detail": f"检测到另外 {len(unregistered_peers)} 套已装自制皮肤丢失 config.toml 登记（{pnames}），点击「修复」可安全补登并保留备份",
            }
        )
    else:
        ctx["items"].append(
            {
                "name": "其他自制姿态",
                "state": "正常",
                "detail": "未发现其他已装自制皮肤丢失姿态登记",
            }
        )
    _append_voice_row(ctx, voice_info, with_voice, voice_in_use=voice_in_use, is_downgrade=is_downgrade)
    ctx["items"].append(
        {
            "name": "名称与头像",
            "state": "待更新" if name_is_legacy else "正常",
            "detail": (
                f"当前皮肤名称为「{our_row.get('name')}」，更新后将统一为「{PRODUCT}」，沿用当前头像配置。"
                if name_is_legacy
                else f"管理器显示「{PRODUCT}」专属头像，衣柜皮肤卡片沿用游戏图标。"
            ),
        }
    )
    ctx["items"].append({"name": "恢复备份", "state": "就绪" if can_undo else "无", "detail": undo_detail})

    ctx["needsSkinStage"] = not all_skin_exact
    ctx["needsPoseWrite"] = pose_state != "ok"
    ctx["needsVoiceWrite"] = with_voice and voice_info["state"] != "ok"
    voice_corrupt = with_voice and voice_info["state"] == "corrupt"
    voice_needs_install = with_voice and voice_info["state"] in ("absent", "legacy", "outdated")
    prev_rel = str((receipt or {}).get("releaseId", ""))
    hajimi_updated = bool(prev_rel and release_id and prev_rel != release_id)

    # Compute final buttons & status
    ctx["canUninstall"] = is_managed
    if is_downgrade:
        ctx["canInstall"] = False
        ctx["canRepair"] = False
        ctx["status"] = "不兼容"
        ctx["message"] = (
            f"当前已安装 v{inst_ver}，高于所选离线包 v{manifest['version']}，不支持直接降级。"
            "如需回退请点击「撤销上次变更」或先卸载。"
        )
    elif is_upgrade:
        if ctx["needsSkinStage"] and ctx["runtimeMode"] != "full":
            ctx["canInstall"] = False
            ctx["canRepair"] = False
            ctx["status"] = "版本不支持"
            ctx["message"] = f"当前基米 {ctx['gameVersion']} 处于兼容模式，无法重新导入模型。"
        elif ctx["needsSkinStage"] and game_dir is None:
            ctx["canInstall"] = False
            ctx["canRepair"] = False
            ctx["status"] = "缺少游戏本体"
            ctx["message"] = game_dir_err or "未定位到游戏本体目录，无法执行升级导入。"
        else:
            ctx["canInstall"] = True
            ctx["canRepair"] = False
            ctx["status"] = "待更新"
            ctx["message"] = (
                f"发现可用离线更新（v{inst_ver} → v{manifest['version']}），将沿用第 {slot + 1} 格原地升级并保留备份。"
            )
    else:
        # Same version
        any_corrupt = ctx["skinCorrupt"] or ctx["poseCorrupt"] or voice_corrupt or bool(unregistered_peers)
        if any_corrupt:
            if ctx["needsSkinStage"] and ctx["runtimeMode"] != "full":
                ctx["canRepair"] = False
                ctx["status"] = "版本不支持"
                ctx["message"] = f"外观部件受损且当前基米 {ctx['gameVersion']} 尚未收录导入模块，请等待新版管理器适配后再重建外观。"
            elif ctx["needsSkinStage"] and game_dir is None:
                ctx["canRepair"] = False
                ctx["status"] = "缺少游戏本体"
                ctx["message"] = game_dir_err or "未定位到游戏本体目录，无法重建损坏的外观文件。"
            else:
                ctx["canRepair"] = True
                ctx["canInstall"] = False
                ctx["status"] = "需修复"
                if not ctx["skinCorrupt"] and (ctx["poseCorrupt"] or unregistered_peers):
                    upd_prefix = (
                        f"检测到基米已从 {DISPLAY_VERSION_BY_RELEASE.get(prev_rel, prev_rel)} 更新至 {ctx['gameVersion']} 并重置了姿态登记表 config.toml，"
                        if hajimi_updated
                        else "检测到基米更新重置了姿态登记表 config.toml，"
                    )
                    extra_peers = (
                        f"（含另外 {len(unregistered_peers)} 套已装自制皮肤的姿态登记）"
                        if unregistered_peers
                        else ""
                    )
                    ctx["message"] = (
                        f"{upd_prefix}点击「修复」恢复姿态登记{extra_peers}，无需重新导入外观。"
                    )
                else:
                    ctx["message"] = "检测到部分受管文件缺失或校验不符，点击「修复」即可按签名包校验并还原。"
        elif voice_needs_install:
            ctx["canInstall"] = True
            ctx["canRepair"] = False
            ctx["status"] = "待更新"
            ctx["message"] = f"外观与姿态均已完整，可点击「更新 / 补装」同步「{PRODUCT}」角色语音与渲染头像。"
        else:
            ctx["canInstall"] = False
            ctx["canRepair"] = False
            ctx["status"] = "已安装"
            compat_tail = "（新版本兼容模式核验通过）" if ctx["runtimeMode"] != "full" else ""
            ctx["message"] = (
                f"「{PRODUCT}」v{manifest['version']} 已完整安装于第 {slot + 1} 格（{model}），全部受管文件校验通过{compat_tail}。"
                "当前为离线管理模式，如需新版请选择 .gmpack 离线更新包。"
            )

    if is_upgrade:
        candidates = find_unregistered_custom_poses(pose_dir, pose_cfg, rows, None, "")
        plan_registration_repair(ctx, rows, candidates, {slot: (pose_meta["file"], receipt)})
    return ctx


def plan_registration_repair(ctx, rows, candidates, owned):
    """An update pack must never supply a different version's pose or receipt."""
    root = ctx["app"] / "Data"
    user = root / "Skins/_user"
    pose = root / "Runtime/Native/SponsorPose/pose-retarget"
    rows_by_slot = {row["slot"]: row for row in rows}
    checks = {}
    for path in (user / "user-skins.json", pose / "config.toml", ctx["stateDir"] / "receipt.json"):
        assert_no_reparse(path)
        checks[path] = sha256_file(path) if path.is_file() else None
    ready = []
    for entry in candidates:
        slot = entry["slot"]
        row = rows_by_slot[slot]
        extra = {}
        if slot in owned:
            filename, old = owned[slot]
            if (not old or old.get("slot") != slot or old.get("model") != 7900 + slot
                    or entry["file"] != filename or old.get("poseFile", {}).get(filename) != entry["sha256"]
                    or not old.get("skinPrint") or old["skinPrint"] != row.get("print")):
                continue
            recorded = old.get("skinFiles") or {}
            if not recorded or recorded != {r["name"]: r["sha256"] for r in row["files"]}:
                continue
            for name, expected in recorded.items():
                if not re.fullmatch(r"(hd|bd|am|lg)_m_" + str(7900 + slot) + r"(_l)?\.partsbnd\.dcx", name):
                    break
                part = user / "content/parts" / name
                assert_no_reparse(part)
                if not part.is_file() or sha256_file(part) != expected:
                    break
                extra[part] = expected
            if len(extra) != len(recorded):
                continue
        checks.update(extra)
        checks[pose / entry["file"]] = entry["sha256"]
        ready.append(entry)
    ctx["registrationOnly"] = True
    ctx["registrationChecks"] = checks
    ctx["registrationPlan"] = ready
    ctx["canRepair"] = bool(ready)
    if ready:
        if not ctx["canInstall"]:
            ctx["status"] = "需修复"
        ctx["message"] += f" “修复”仅补回 {len(ready)} 套现有姿态登记，保留已装模型、语音和版本。"
    elif not ctx["canInstall"]:
        ctx["message"] += " 没有能安全补登的现有姿态，请使用匹配的安装包。"


def repair_registrations(ctx):
    """Only config.toml may change. No reads of the selected pack's asset payloads."""
    app, state = ctx["app"], ctx["stateDir"]
    checks, entries = ctx["registrationChecks"], ctx["registrationPlan"]
    if not entries or not ctx.get("canRepair"):
        raise ManagerError("没有可安全补登的姿态。")
    if sha256_file(ctx["packPath"]) != ctx["packSha256"]:
        raise ManagerError("离线包在检测后发生变化，请重新检测。")
    for path, digest in checks.items():
        assert_no_reparse(path)
        if (sha256_file(path) if path.is_file() else None) != digest:
            raise ManagerError(f"{path.name} 在检测后发生变化，请重新检测。")
    rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    path = app / "Data" / rel
    raw = path.read_bytes()
    if sha256_bytes(raw) != checks[path]:
        raise ManagerError("姿态登记表已变化，请重新检测。")
    original = tomllib.loads(raw.decode("utf-8-sig")).get("profiles", [])
    for entry in entries:
        raw = update_config_toml_bytes(raw, entry["file"], entry["sha256"])
    final = tomllib.loads(raw.decode("utf-8-sig"))["profiles"]
    if len(final) != len(original) + len(entries) or any(item not in final for item in original):
        raise ManagerError("补登计划与现有登记冲突，请重新检测。")
    if running_game_processes():
        raise ManagerError("请先完全退出游戏和启动器。")
    backup = apply_transaction(app, state, "repair", {rel: raw}, ctx["receipt"], {**checks, **ctx["shared"]})
    msg = f"已补回 {len(entries)} 套现有姿态登记。模型、语音和安装版本保持原样。"
    return {
        "ok": True, "status": "完成", "message": msg, "app": str(app),
        "gameVersion": ctx["gameVersion"], "installedVersion": ctx["installedVersion"],
        "packageVersion": ctx["packageVersion"], "canInstall": ctx["canInstall"],
        "canRepair": False, "canUndo": True, "canUninstall": ctx["canUninstall"],
        "items": [], "logs": [msg, "、".join(e["file"] for e in entries), f"备份保存在 {backup}"],
    }


def _append_voice_row(
    ctx: dict[str, Any],
    voice_info: dict[str, Any],
    with_voice: bool,
    voice_in_use: bool = False,
    is_downgrade: bool = False,
) -> None:
    st = voice_info["state"]
    if st == "absent_payload":
        ctx["items"].append({"name": "角色语音", "state": "未附带", "detail": voice_info["detail"]})
        return
    suffix = "（当前衣柜已选用）" if voice_in_use else ""
    if st == "ok":
        ctx["items"].append({"name": "角色语音与头像", "state": "正常", "detail": voice_info["detail"] + suffix})
    elif st == "legacy":
        if with_voice and not is_downgrade:
            ctx["items"].append({"name": "角色语音与头像", "state": "待更新", "detail": voice_info["detail"] + suffix})
        else:
            ctx["items"].append(
                {
                    "name": "角色语音与头像",
                    "state": "正常",
                    "detail": f"保留现有旧版语音（勾选「同时安装角色语音」可统一更名为 {PRODUCT} 并更换渲染头像）" + suffix,
                }
            )
    elif st == "outdated":
        if with_voice and not is_downgrade:
            ctx["items"].append({"name": "角色语音与头像", "state": "待更新", "detail": voice_info["detail"] + suffix})
        else:
            ctx["items"].append({"name": "角色语音与头像", "state": "正常", "detail": "保留现有语音" + suffix})
    elif st == "absent":
        n_clips = (ctx["manifest"] or {}).get("voice", {}).get("clipCount", 64)
        detail = (
            f"已勾选同时安装角色语音（{n_clips} 段）与渲染头像，安装后在衣柜语音列表手选「{PRODUCT}」"
            if with_voice
            else "未安装（当前未勾选语音安装，可随时勾选补装）"
        )
        ctx["items"].append({"name": "角色语音与头像", "state": "未安装", "detail": detail})
    elif st == "corrupt":
        ctx["items"].append(
            {
                "name": "角色语音与头像",
                "state": "损坏" if with_voice else "缺失",
                "detail": voice_info["detail"] + ("" if with_voice else "（未勾选语音，修复时将跳过）") + suffix,
            }
        )
    elif st == "unsupported":
        ctx["items"].append({"name": "角色语音与头像", "state": "不支持", "detail": voice_info["detail"]})
    else:
        ctx["items"].append({"name": "角色语音与头像", "state": "冲突", "detail": voice_info["detail"]})


def stage_skin_import(
    app: Path,
    import_dll_name: str,
    game_dir: Path,
    pack_path: Path,
    manifest: dict[str, Any],
    target_slot: int,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Run native SkinService.UserImport in an isolated Gemini-stage-* temp dir and verify every hash."""
    if DEVELOPMENT_BUILD or manifest.get("channel") != "release":
        raise ManagerError("开发构建不执行导入。")
    import_dll = ROOT / import_dll_name
    assert_no_reparse(import_dll)
    assert_no_reparse(BRIDGE_EXE)

    skin_meta = manifest["skin"]
    expected_slot = skin_meta["slots"][str(target_slot)]
    model = 7900 + target_slot

    def seed_fixture(s: int) -> dict[str, Any]:
        h = sha256_bytes(str(s).encode("ascii"))
        return {
            "slot": s,
            "model": 7900 + s,
            "name": f"Fixture{s:02d}",
            "source": 7000 + s,
            "hero": -1,
            "print": h[:32],
            "parts": ["bd"],
            "imported": "2026-12-25T06:00:00.0000000+00:00",
            "files": [
                {"name": f"bd_m_{7900 + s}{suf}.partsbnd.dcx", "length": 1024, "sha256": h}
                for suf in ("", "_l")
            ],
            "glow": False,
        }

    with tempfile.TemporaryDirectory(prefix="Gemini-stage-") as td:
        stage_root = Path(td)
        stage_data = stage_root / "Data"
        stage_data.mkdir(parents=True, exist_ok=True)
        (stage_data / ".gm-stage").write_text("stage\n", encoding="ascii")

        for rel in (
            Path("Runtime/Native/WardrobePanel/UserSkins.v2"),
            Path("Runtime/release-version.json"),
        ):
            dst = stage_data / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(app / "Data" / rel, dst)

        if target_slot > 0:
            us_path = stage_data / "Skins" / "_user" / "user-skins.json"
            us_path.parent.mkdir(parents=True, exist_ok=True)
            seed_rows = [seed_fixture(s) for s in range(target_slot)]
            us_path.write_bytes(encode_user_skins(seed_rows))

        tmp_zip = stage_root / "skin.zip"
        with zipfile.ZipFile(pack_path, "r") as z:
            zip_bytes = z.read(skin_meta["zipFile"])
        if sha256_bytes(zip_bytes) != skin_meta["zipSha256"]:
            raise ManagerError("提取的外观包哈希异常。")
        tmp_zip.write_bytes(zip_bytes)

        cmd = [
            str(BRIDGE_EXE),
            str(app),
            str(import_dll),
            str(stage_data),
            str(tmp_zip),
            str(game_dir),
            str(target_slot),
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            encoding="utf-8-sig",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            raise ManagerError(f"原生外观导入校验失败：{err_msg}")

        staged_us_path = stage_data / "Skins" / "_user" / "user-skins.json"
        _, staged_rows = read_user_skins(staged_us_path)
        matches = [r for r in staged_rows if r["slot"] == target_slot]
        if len(matches) != 1:
            raise ManagerError("隔离导入结果缺少目标槽位记录。")
        row = matches[0]
        if (
            row["model"] != model
            or row["name"] != PRODUCT
            or row.get("print") != skin_meta["print"]
            or row.get("glow") != skin_meta["glow"]
            or row.get("partInfo") != skin_meta.get("partInfo")
        ):
            raise ManagerError("隔离导入生成的清单元数据与签名包不符。")

        outputs: dict[str, bytes] = {}
        own = stage_data / "Skins" / "_user"
        for fname, fmeta in expected_slot["files"].items():
            fp = own / "content" / "parts" / fname
            if not fp.is_file():
                raise ManagerError(f"隔离导入缺少部件：{fname}")
            raw = fp.read_bytes()
            if len(raw) != fmeta["length"] or sha256_bytes(raw) != fmeta["sha256"]:
                raise ManagerError(f"隔离导入部件哈希与签名表不符：{fname}")
            outputs[f"Skins/_user/content/parts/{fname}"] = raw

        face_fp = own / "faces" / f"{model}.bin"
        if not face_fp.is_file():
            raise ManagerError(f"隔离导入缺少表情文件 faces/{model}.bin。")
        face_raw = face_fp.read_bytes()
        if sha256_bytes(face_raw) != expected_slot["faceSha256"]:
            raise ManagerError("隔离导入表情文件哈希与签名表不符。")
        if list(struct.unpack_from("<10I", face_raw, 144)) != slot_skin_ids(target_slot):
            raise ManagerError("隔离导入表情英雄编号不符。")
        outputs[f"Skins/_user/faces/{model}.bin"] = face_raw

        for m in skin_meta.get("materials", []):
            mfp = own / "materials" / f"{m['key']}.matbin"
            if not mfp.is_file():
                raise ManagerError(f"隔离导入缺少材质文件：{m['key']}.matbin")
            mraw = mfp.read_bytes()
            if sha256_bytes(mraw) != m["sha256"]:
                raise ManagerError(f"隔离导入材质哈希与签名表不符：{m['key']}.matbin")
            outputs[f"Skins/_user/materials/{m['key']}.matbin"] = mraw

        return outputs, row


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def apply_transaction(
    app: Path,
    state_dir: Path,
    action: str,
    data_ops: dict[str, bytes | None],
    new_receipt: dict[str, Any] | None,
    shared: dict[Path, str | None],
) -> Path:
    """Back up all affected files, apply atomically, verify post-hashes, and commit (or rollback on error)."""
    if DEVELOPMENT_BUILD:
        raise ManagerError("开发构建只读。")
    if running_game_processes():
        raise ManagerError("游戏或启动器在操作过程中启动，已放弃写入。")
    data_dir = app / "Data"
    for path, old in shared.items():
        assert_no_reparse(path)
        if (sha256_file(path) if path.is_file() else None) != old:
            raise ManagerError(f"{path.name} 在检测后发生变化，本次操作已停止，请重新检测。")
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bid = f"{ts}-{action}-{uuid.uuid4().hex[:6]}"
    bdir = state_dir / "backups" / bid
    bfiles = bdir / "files"
    bfiles.mkdir(parents=True, exist_ok=True)

    # Filter out no-op writes where disk already has exact same bytes (or already absent for deletes)
    effective: list[tuple[str, str, Path, bytes | None]] = []
    for rel, new_bytes in sorted(data_ops.items()):
        target = data_dir / rel
        if Path(rel).is_absolute() or ".." in Path(rel).parts or not target.resolve().is_relative_to(data_dir.resolve()):
            raise ManagerError("存在越过数据目录的路径，操作已停止。")
        assert_no_reparse(target)
        if new_bytes is None:
            if target.exists():
                effective.append(("data", rel, target, None))
        else:
            if target.is_file() and sha256_file(target) == sha256_bytes(new_bytes):
                continue
            effective.append(("data", rel, target, new_bytes))

    receipt_path = state_dir / "receipt.json"
    receipt_bytes = (
        (json.dumps(new_receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if new_receipt is not None
        else None
    )
    if (action == "repair" and set(data_ops) == {"Runtime/Native/SponsorPose/pose-retarget/config.toml"}
            and new_receipt == read_receipt(state_dir)):
        # A registration-only transaction must preserve even legacy receipt formatting.
        receipt_bytes = receipt_path.read_bytes() if receipt_path.is_file() else None
    if receipt_bytes is None:
        if receipt_path.exists():
            effective.append(("state", "receipt.json", receipt_path, None))
    else:
        if not receipt_path.is_file() or sha256_file(receipt_path) != sha256_bytes(receipt_bytes):
            effective.append(("state", "receipt.json", receipt_path, receipt_bytes))

    entries: list[dict[str, Any]] = []
    for idx, (scope, rel, target, new_bytes) in enumerate(effective):
        existed = target.is_file()
        pre_sha = None
        backup_rel = None
        if existed:
            raw_old = target.read_bytes()
            pre_sha = sha256_bytes(raw_old)
            backup_rel = f"files/{idx:03d}.bak"
            (bdir / backup_rel).write_bytes(raw_old)
        entries.append(
            {
                "scope": scope,
                "rel": rel,
                "existed": existed,
                "pre_sha256": pre_sha,
                "backup_file": backup_rel,
                "post_sha256": sha256_bytes(new_bytes) if new_bytes is not None else None,
            }
        )

    meta: dict[str, Any] = {
        "schema": "GeminiSkin.Backup.v1",
        "id": bid,
        "action": action,
        "app": str(app),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "in_progress",
        "entries": entries,
    }
    meta_path = bdir / "meta.json"
    atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    applied: list[tuple[dict[str, Any], Path]] = []
    try:
        if running_game_processes():
            raise ManagerError("备份期间游戏或启动器已启动，请退出后重新检测。")
        for path, old in shared.items():
            if file_state(path) != old:
                raise ManagerError(f"备份期间 {path.name} 已变更。请刷新检测。")
        for entry, (_scope, _rel, target, new_bytes) in zip(entries, effective):
            if (sha256_file(target) if target.is_file() else None) != entry["pre_sha256"]:
                raise ManagerError(f"写入期间 {target.name} 被其他程序更改，操作已停止。")
            if new_bytes is None:
                if target.exists():
                    target.unlink()
            else:
                atomic_write_bytes(target, new_bytes)
            applied.append((entry, target))

        # Verify every post-hash on disk
        for entry, (_scope, _rel, target, _new_bytes) in zip(entries, effective):
            want = entry["post_sha256"]
            if want is None:
                if target.exists():
                    raise ManagerError(f"写后复核失败，文件未删除：{entry['rel']}")
            else:
                if not target.is_file() or sha256_file(target) != want:
                    raise ManagerError(f"写后复核失败，哈希不一致：{entry['rel']}")

        # Re-validate critical manifests if touched
        touched_rels = {e["rel"] for e in entries if e["scope"] == "data"}
        if "Skins/_user/user-skins.json" in touched_rels:
            read_user_skins(data_dir / "Skins/_user/user-skins.json")
        if "Runtime/Native/SponsorPose/pose-retarget/config.toml" in touched_rels:
            parse_pose_config(data_dir / "Runtime/Native/SponsorPose/pose-retarget/config.toml")

        meta["status"] = "committed"
        atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        atomic_write_bytes(state_dir / "latest-backup.txt", (bid + "\n").encode("utf-8"))
        return bdir
    except Exception:
        blocked = []
        for entry, target in reversed(applied):
            try:
                if file_state(target) != entry["post_sha256"]:
                    blocked.append(entry["rel"])
                    continue
                restore_verified(target, bdir, entry)
            except (OSError, ManagerError):
                blocked.append(entry["rel"])
        meta["status"] = "rollback_incomplete" if blocked else "rolled_back"
        if blocked:
            meta["preserved"] = blocked
        try:
            atomic_write_bytes(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        except OSError:
            pass
        if blocked:
            raise ManagerError("已停止写入。以下文件发生新变化或仍被占用，未强行还原：" +
                               "、".join(blocked[:4]) + f"。请重新检测，原始文件保留在 {bdir}")
        raise


def file_state(path: Path) -> str | None:
    assert_no_reparse(path)
    if path.exists() and not path.is_file():
        raise ManagerError(f"文件路径被目录占用：{path.name}")
    return sha256_file(path) if path.is_file() else None


def restore_verified(path: Path, directory: Path, entry: dict[str, Any]) -> None:
    if entry["existed"]:
        source = directory / entry["backup_file"]
        if not source.resolve().is_relative_to(directory.resolve()):
            raise ManagerError("备份文件位置异常。")
        assert_no_reparse(source)
        data = source.read_bytes()
        if sha256_bytes(data) != entry["pre_sha256"]:
            raise ManagerError("备份数据校验失败。")
        atomic_write_bytes(path, data)
    elif path.exists():
        path.unlink()
    if file_state(path) != entry["pre_sha256"]:
        raise ManagerError(f"还原后校验失败：{path.name}")


def do_install_or_repair(ctx: dict[str, Any], action: str) -> dict[str, Any]:
    if ctx["running"]:
        raise ManagerError(
            f"检测到游戏或基米启动器正在运行（{', '.join(ctx['running'])}），请先完全退出（含托盘）后再执行。"
        )
    if action == "install" and not ctx["canInstall"]:
        raise ManagerError(ctx["message"] or "当前状态不可执行安装或更新。")
    if action == "repair" and not ctx["canRepair"]:
        raise ManagerError(ctx["message"] or "当前状态无需修复或不可执行修复。")
    if action == "repair" and ctx.get("registrationOnly"):
        return repair_registrations(ctx)

    app: Path = ctx["app"]
    data_dir = app / "Data"
    state_dir: Path = ctx["stateDir"]
    pack_path: Path = ctx["packPath"]
    manifest: dict[str, Any] = ctx["manifest"]
    with_voice: bool = ctx["withVoice"]
    skin_meta = manifest["skin"]
    pose_meta = manifest["pose"]
    voice_meta = manifest["voice"]

    target_slot = ctx["slot"] if ctx["slot"] is not None else ctx["freeSlot"]
    if target_slot is None:
        raise ManagerError("没有可用自制槽位（30 格已满）。")
    model = 7900 + target_slot

    data_ops: dict[str, bytes | None] = {}
    logs: list[str] = []

    # 1. Skin staging if needed
    existing_rows = list(ctx["userSkinsRows"])
    if ctx["needsSkinStage"]:
        if ctx["runtimeMode"] != "full":
            raise ManagerError(f"当前基米 {ctx['gameVersion']} 尚未收录导入模块，无法执行模型重导入。")
        if ctx["gameDir"] is None:
            raise ManagerError("缺少有效的游戏本体目录（nightreign.exe / oo2core_9_win64.dll），无法执行导入。")
        logs.append(f"在隔离目录执行第 {target_slot + 1} 格（{model}）原生导入与哈希核对…")
        staged_files, new_row = stage_skin_import(
            app=app,
            import_dll_name=ctx["importDllName"],
            game_dir=ctx["gameDir"],
            pack_path=pack_path,
            manifest=manifest,
            target_slot=target_slot,
        )
        # Safety check: if existing material file exists with different hash and referenced by other skins, refuse
        other_rows = [r for r in existing_rows if r["slot"] != target_slot]
        for m in skin_meta.get("materials", []):
            rel = f"Skins/_user/materials/{m['key']}.matbin"
            mp = data_dir / rel
            if mp.is_file() and sha256_file(mp) != m["sha256"]:
                used_by_other = any(
                    om.get("key") == m["key"] for r in other_rows for om in r.get("materials", [])
                )
                if used_by_other:
                    raise ManagerError(f"材质 {m['key']}.matbin 已被其他皮肤以不同内容占用，停止写入。")

        data_ops.update(staged_files)
        updated_rows = [*other_rows, new_row]
        data_ops["Skins/_user/user-skins.json"] = encode_user_skins(updated_rows, ctx["userSkinsDoc"])
        logs.append(f"第 {target_slot + 1} 格（{model}）8 个部件、材质与表情文件全部通过签名校验。")
    else:
        logs.append(f"第 {target_slot + 1} 格（{model}）外观与表情文件均已完整，跳过重复写入。")

    # 2. Pose profile + config.toml (including recovering other installed custom skins' wiped config.toml entries!)
    pose_rel = f"Runtime/Native/SponsorPose/pose-retarget/{pose_meta['file']}"
    cfg_rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    with zipfile.ZipFile(pack_path, "r") as z:
        pose_bytes = build_pose_bytes(z.read(pose_meta["templateFile"]), target_slot)
    pose_sha = sha256_bytes(pose_bytes)
    cur_cfg_bytes = (data_dir / cfg_rel).read_bytes()
    base_digest = (ctx.get("receipt") or {}).get("registryBase")
    if not any(str(p.get("file", "")).casefold() == pose_meta["file"].casefold()
                   for p in tomllib.loads(cur_cfg_bytes.decode("utf-8-sig")).get("profiles", [])):
        base_digest = sha256_bytes(cur_cfg_bytes)
    cfg_changed = False
    if ctx["needsPoseWrite"]:
        data_ops[pose_rel] = pose_bytes
        cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, pose_meta["file"], pose_sha)
        cfg_changed = True
        logs.append(f"已准备姿态配置 {pose_meta['file']}（绑定 {model} 全部 10 名英雄）并保留原有其他配置。")
    else:
        pose_sha = sha256_file(data_dir / pose_rel)
        logs.append("Gemini皮肤姿态配置与 config.toml 已一致，保持原样。")

    peers = (ctx.get("unregisteredPeers") or []) if action == "repair" or ctx.get("registrationPlan") else []
    if peers:
        for peer in peers:
            cur_cfg_bytes = update_config_toml_bytes(cur_cfg_bytes, peer["file"], peer["sha256"])
            cfg_changed = True
        logs.append(
            f"已同步补登另外 {len(peers)} 套已装自制皮肤的姿态配置："
            + "、".join(f"{p['skinName']}({p['file']})" for p in peers)
        )
    if cfg_changed:
        data_ops[cfg_rel] = cur_cfg_bytes

    # 3. Voice + icon if requested
    voice_rel = f"Skins/_voices/{voice_meta['nrvoiceName']}"
    icon_rel = f"Runtime/Native/WardrobePanel/WardrobePanel/icons/{voice_meta['iconName']}"
    voice_installed_after = bool(ctx["voiceInfo"]["state"] == "ok")
    voice_files_receipt: dict[str, str] = {}
    if voice_installed_after:
        voice_files_receipt = {
            voice_meta["nrvoiceName"]: voice_meta["nrvoiceSha256"],
            voice_meta["iconName"]: voice_meta["iconSha256"],
        }
    elif ctx["receipt"] and ctx["receipt"].get("voiceInstalled") and not with_voice:
        # Preserve existing voice tracking when checkbox unchecked
        voice_installed_after = True
        voice_files_receipt = dict(ctx["receipt"].get("voiceFiles", {}))

    if ctx["needsVoiceWrite"]:
        if ctx["voiceInfo"]["state"] == "conflict":
            raise ManagerError("检测到语音或图标冲突：" + ctx["voiceInfo"]["detail"])
        if ctx["voiceInfo"]["state"] == "unsupported":
            raise ManagerError(ctx["voiceInfo"]["detail"])
        with zipfile.ZipFile(pack_path, "r") as z:
            v_bytes = z.read(voice_meta["nrvoiceFile"])
            i_bytes = z.read(voice_meta["iconFile"])
        data_ops[voice_rel] = v_bytes
        data_ops[icon_rel] = i_bytes
        voice_installed_after = True
        voice_files_receipt = {
            voice_meta["nrvoiceName"]: sha256_bytes(v_bytes),
            voice_meta["iconName"]: sha256_bytes(i_bytes),
        }
        logs.append(f"已准备角色语音 {voice_meta['nrvoiceName']}（名称：{PRODUCT}）与渲染头像 {voice_meta['iconName']}。")

    # Build receipt
    expected_slot = skin_meta["slots"][str(target_slot)]
    receipt = {
        "schema": "GeminiSkin.Receipt.v1",
        "product": PRODUCT,
        "id": PACK_ID,
        "app": str(app),
        "releaseId": ctx["releaseId"],
        "launcherVersion": ctx["launcherVersion"],
        "version": manifest["version"],
        "variant": manifest.get("variant", "astral-inlay"),
        "packSha256": ctx["packSha256"],
        "slot": target_slot,
        "model": model,
        "skinPrint": skin_meta["print"],
        "skinFiles": {k: v["sha256"] for k, v in expected_slot["files"].items()},
        "faceFile": {f"{model}.bin": expected_slot["faceSha256"]},
        "materialFiles": {f"{m['key']}.matbin": m["sha256"] for m in skin_meta.get("materials", [])},
        "poseFile": {pose_meta["file"]: pose_sha},
        "registryBase": base_digest,
        "voiceInstalled": voice_installed_after,
        "voiceFiles": voice_files_receipt,
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    if sha256_file(pack_path) != ctx["packSha256"]:
        raise ManagerError("选择的离线包在准备过程中发生变化。")
    bdir = apply_transaction(app, state_dir, action, data_ops, receipt, ctx["shared"])
    logs.append(f"变更已提交并通过写后复核，备份保存于：{bdir}")
    msg = (
        f"已完成「{PRODUCT}」v{manifest['version']} 的修复（第 {target_slot + 1} 格 · {model}）。"
        if action == "repair"
        else f"已完成「{PRODUCT}」v{manifest['version']} 的安装 / 更新（第 {target_slot + 1} 格 · {model}）。"
    )
    if peers:
        msg += f"同时已恢复另外 {len(peers)} 套自制皮肤的姿态登记。"
    if ctx["needsVoiceWrite"]:
        msg += f"如需启用角色语音，请进游戏衣柜手选「{PRODUCT}」。"
    return {
        "ok": True,
        "message": msg,
        "app": str(app),
        "gameVersion": ctx["gameVersion"],
        "installedVersion": manifest["version"],
        "packageVersion": manifest["version"],
        "status": "完成",
        "slot": f"第 {target_slot + 1} 格 · {model}",
        "voice": voice_installed_after,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": True,
        "canUndo": True,
        "items": [],
        "logs": logs,
    }


def do_uninstall(ctx: dict[str, Any]) -> dict[str, Any]:
    if ctx["running"]:
        raise ManagerError(
            f"检测到游戏或基米启动器正在运行（{', '.join(ctx['running'])}），请先完全退出（含托盘）后再卸载。"
        )
    if not ctx["canUninstall"]:
        raise ManagerError("当前没有可安全卸载的受管安装记录。")

    app: Path = ctx["app"]
    data_dir = app / "Data"
    state_dir: Path = ctx["stateDir"]
    manifest: dict[str, Any] = ctx["manifest"]
    skin_meta = manifest["skin"]
    pose_meta = manifest["pose"]
    voice_meta = manifest["voice"]

    slot = ctx["slot"]
    model = 7900 + slot if slot is not None else None
    menu_dir = data_dir / "Runtime" / "Native" / "WardrobePanel" / "WardrobePanel"
    skin_used, voice_used = check_wardrobe_references(menu_dir, model, int(voice_meta["id"]))
    voice_used = voice_used and bool(voice_meta.get("enabled"))
    if skin_used or voice_used:
        parts = []
        if skin_used:
            parts.append(f"外观槽位 {model}")
        if voice_used:
            parts.append(f"语音 {voice_meta['id']}")
        raise ManagerError(
            f"衣柜搭配中仍引用着 {' 与 '.join(parts)}。请先在游戏内换回原装和英雄原声、退出游戏后再卸载。"
        )

    data_ops: dict[str, bytes | None] = {}
    logs: list[str] = []

    # 1. Remove skin row & files
    if slot is not None:
        other_rows = [r for r in ctx["userSkinsRows"] if r["slot"] != slot]
        if len(other_rows) != len(ctx["userSkinsRows"]):
            data_ops["Skins/_user/user-skins.json"] = encode_user_skins(other_rows, ctx["userSkinsDoc"])
        expected_slot = skin_meta["slots"][str(slot)]
        for fname in expected_slot["files"]:
            rel = f"Skins/_user/content/parts/{fname}"
            if (data_dir / rel).exists():
                data_ops[rel] = None
        face_rel = f"Skins/_user/faces/{model}.bin"
        if (data_dir / face_rel).exists():
            data_ops[face_rel] = None
        # Only remove material if NO OTHER skin references it
        for m in skin_meta.get("materials", []):
            still_used = any(om.get("key") == m["key"] for r in other_rows for om in r.get("materials", []))
            mat_rel = f"Skins/_user/materials/{m['key']}.matbin"
            if not still_used and (data_dir / mat_rel).exists():
                data_ops[mat_rel] = None
        logs.append(f"已规划移除第 {slot + 1} 格（{model}）的受管部件、表情与未共享材质。")

    # 2. Remove pose profile & config.toml entry (only if ours, or dangling entry from our receipt)
    pose_rel = f"Runtime/Native/SponsorPose/pose-retarget/{pose_meta['file']}"
    cfg_rel = "Runtime/Native/SponsorPose/pose-retarget/config.toml"
    pose_path = data_dir / pose_rel
    orig_cfg = (data_dir / cfg_rel).read_bytes()
    cfg_has_ours = any(
        str(p.get("file", "")).casefold() == pose_meta["file"].casefold()
        for p in parse_pose_config(data_dir / cfg_rel).get("profiles", [])
    )
    if pose_path.is_file() and is_legacy_pose_ours(
        pose_path, pose_meta["targetBoneNamesSha256"], pose_meta["internalName"]
    ):
        data_ops[pose_rel] = None
        if cfg_has_ours:
            data_ops[cfg_rel] = remove_managed_profile(orig_cfg, pose_meta["file"], data_dir, ctx["receipt"])
        logs.append(f"已规划移除姿态配置 {pose_meta['file']} 及对应 config.toml 登记。")
    elif not pose_path.exists() and cfg_has_ours and ctx["receipt"] is not None:
        data_ops[cfg_rel] = remove_managed_profile(orig_cfg, pose_meta["file"], data_dir, ctx["receipt"])
        logs.append(f"已规划清理 config.toml 中残留的 {pose_meta['file']} 登记。")

    # 3. Remove managed voice & icon
    voice_info = ctx["voiceInfo"]
    if voice_info and voice_info["managed"]:
        v_rel = f"Skins/_voices/{voice_meta['nrvoiceName']}"
        i_rel = f"Runtime/Native/WardrobePanel/WardrobePanel/icons/{voice_meta['iconName']}"
        if (data_dir / v_rel).exists():
            data_ops[v_rel] = None
        if (data_dir / i_rel).exists():
            data_ops[i_rel] = None
        logs.append(f"已规划移除受管角色语音与头像图标（{voice_meta['id']}）。")

    bdir = apply_transaction(app, state_dir, "uninstall", data_ops, None, ctx["shared"])
    logs.append(f"卸载完成，完整备份已保存（可点击「撤销上次变更」恢复）：{bdir}")
    return {
        "ok": True,
        "message": f"已移除「{PRODUCT}」的受管文件，保留其他皮肤。",
        "app": str(app),
        "gameVersion": ctx["gameVersion"],
        "installedVersion": "未安装",
        "packageVersion": manifest["version"],
        "status": "已卸载",
        "slot": "",
        "voice": False,
        "canInstall": True,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": True,
        "items": [],
        "logs": logs,
    }


def do_undo(app: Path, state_dir: Path) -> dict[str, Any]:
    if DEVELOPMENT_BUILD:
        raise ManagerError("开发构建只读。")
    data_dir = app / "Data"
    running = running_game_processes()
    if running:
        raise ManagerError(f"请在撤销前退出游戏和启动器（{', '.join(running)}）。")

    can_undo, detail, bdir, meta = inspect_undo_state(app, state_dir)
    if not can_undo or bdir is None or meta is None:
        raise ManagerError(detail or "没有可安全撤销的备份记录。")

    entries = meta.get("entries", [])
    # Verify backup payload integrity first
    for entry in entries:
        if entry["existed"]:
            bf = bdir / entry["backup_file"]
            if not bf.is_file() or sha256_file(bf) != entry["pre_sha256"]:
                raise ManagerError(f"备份文件损坏，已停止撤销：{entry['rel']}")

    if str(app.resolve()).casefold() != str(Path(meta["app"]).resolve()).casefold():
        raise ManagerError("备份属于另一个安装目录。")
    ptr = state_dir / "latest-backup.txt"
    if ptr.read_text("utf8").strip() != bdir.name:
        raise ManagerError("备份记录已变化，请重新检测。")
    # Keep a second snapshot until all restored files and undo metadata pass.
    recovery = Path(tempfile.mkdtemp(prefix="undo-", dir=bdir))
    targets = []
    recovered = []
    preserve = False
    try:
        for idx, entry in enumerate(entries):
            root = state_dir if entry.get("scope") == "state" else data_dir
            target = root / entry["rel"]
            if not target.resolve().is_relative_to(root.resolve()) or ".." in Path(entry["rel"]).parts:
                raise ManagerError("撤销路径超出当前安装目录。")
            current = file_state(target)
            if current != entry["post_sha256"]:
                raise ManagerError(f"文件 {target.name} 已被修改，请重新检查。")
            snapshot = recovery / f"{idx:03}.bak"
            if current is not None:
                shutil.copyfile(target, snapshot)
                if sha256_file(snapshot) != current:
                    raise ManagerError(f"备份时 {target.name} 发生变化。")
            targets.append((entry,target,snapshot))
        if running_game_processes() or ptr.read_text("utf8").strip() != bdir.name:
            raise ManagerError("运行状态或备份已变化，请重新检测。")
        for entry, target, snapshot in targets:
            if file_state(target) != entry["post_sha256"]:
                raise ManagerError(f"撤销期间 {target.name} 被其他程序修改。")
            if entry["existed"]:
                data = (bdir / entry["backup_file"]).read_bytes()
                if sha256_bytes(data) != entry["pre_sha256"]:
                    raise ManagerError("备份已变化。")
                atomic_write_bytes(target, data)
            elif target.exists():
                target.unlink()
            recovered.append((entry, target, snapshot))
        for entry, target, snapshot in recovered:
            if file_state(target) != entry["pre_sha256"]:
                raise ManagerError(f"撤销复核失败：{entry['rel']}")
        if ptr.read_text("utf8").strip() != bdir.name:
            raise ManagerError("操作期间出现新的备份。")
        meta["status"] = "undone"
        meta["undoneAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        atomic_write_bytes(bdir / "meta.json", (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    except Exception:
        for entry, target, snapshot in reversed(recovered):
            try:
                if file_state(target) != entry["pre_sha256"]:
                    preserve = True
                    continue
                restore_verified(target, recovery, {"backup_file":snapshot.name,
                    "existed":entry["post_sha256"] is not None, "pre_sha256":entry["post_sha256"]})
            except (ManagerError, OSError):
                preserve = True
        if preserve:
            raise ManagerError(f"撤销中断，已保留后续修改。继续前请核对备份 {recovery}")
        raise
    finally:
        if not preserve:
            shutil.rmtree(recovery, ignore_errors=True)
    # An undone entry is harmless even if the pointer is momentarily locked.
    try:
        if ptr.is_file() and ptr.read_text("utf8").strip() == bdir.name:
            ptr.unlink()
    except OSError:
        pass

    act = ACTION_LABEL.get(meta.get("action", ""), meta.get("action", "操作"))
    return {
        "ok": True,
        "message": f"已撤销上次「{act}」（{meta.get('timestamp', '')}），所有受影响文件已按原字节恢复。",
        "app": str(app),
        "gameVersion": "",
        "installedVersion": "",
        "packageVersion": "",
        "status": "已撤销",
        "slot": "",
        "voice": False,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "items": [],
        "logs": [f"已从备份 {bdir} 恢复 {len(entries)} 项文件状态。"],
    }


def format_check_report(ctx: dict[str, Any]) -> dict[str, Any]:
    slot_text = ""
    if ctx["slot"] is not None:
        slot_text = f"第 {ctx['slot'] + 1} 格 · {7900 + ctx['slot']}"
    elif ctx["freeSlot"] is not None:
        slot_text = f"可用第 {ctx['freeSlot'] + 1} 格 · {7900 + ctx['freeSlot']}"
    voice_ok = bool(ctx["voiceInfo"] and ctx["voiceInfo"]["state"] == "ok")
    height = height_plan(ctx)
    return {
        "heightMode": height["mode"],
        "heightKey": height["key"],
        "heightText": height["text"],
        "ok": bool(ctx["ok"]),
        "message": ctx["message"],
        "app": str(ctx["app"]),
        "gameVersion": ctx["gameVersion"],
        "installedVersion": ctx["installedVersion"],
        "packageVersion": ctx["packageVersion"],
        "status": ctx["status"],
        "slot": slot_text,
        "voice": voice_ok,
        "writeBlocked": bool(ctx.get("running")),
        "voiceAvailable": bool((ctx.get("manifest") or {}).get("voice", {}).get("enabled")),
        "canInstall": bool(ctx["canInstall"]),
        "canRepair": bool(ctx["canRepair"]),
        "registrationOnly": bool(ctx.get("registrationOnly") and ctx["canRepair"]),
        "canUninstall": bool(ctx["canUninstall"]),
        "canUndo": bool(ctx["canUndo"]),
        "items": ctx["items"],
        "logs": ctx["logs"],
    }


def error_report(message: str, app_str: str = "", logs: list[str] | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "message": message,
        "app": app_str,
        "gameVersion": "",
        "installedVersion": "",
        "packageVersion": "",
        "status": "需要处理",
        "slot": "",
        "voice": False,
        "canInstall": False,
        "canRepair": False,
        "canUninstall": False,
        "canUndo": False,
        "items": [{"name": "检测中断", "state": "错误", "detail": message}],
        "logs": logs or [],
    }


def preview_pack(path: Path) -> dict[str, Any]:
    """Safe before choosing an installation. Do not read or discover any game directory."""
    manifest, digest = inspect_pack(path, allow_development=True)
    stats, skin = manifest["stats"], manifest["skin"]
    voice = manifest["voice"]
    nr = stats["nearBytes"] / 1048576
    fr = stats["farBytes"] / 1048576
    return {
        "ok": True, "app": "", "gameVersion": "仅查看离线包", "installedVersion": "—",
        "packageVersion": manifest["version"], "slot": "", "status": "开发版 · 只读",
        "message": "本版只展示已签名的开发内容。尚未执行双版本导入或游戏验收，所有安装操作均已关闭。",
        "voice": False, "voiceAvailable": False, "canInstall": False, "canRepair": False, "canUndo": False,
        "canUninstall": False,
        "items": [
            {"name": "离线包", "state": "签名通过", "detail": f"Gemini v{manifest['version']}  ·  内容摘要与签名一致"},
            {"name": "外观", "state": "已打包", "detail": f"{stats['triangles']:,} 个三角面  ·  原脸及四处可开关星芯"},
            {"name": "远景", "state": "已打包", "detail": f"近景 {nr:.1f} MiB  ·  远景 {fr:.1f} MiB  ·  部件文件减少 {stats['partsSavingsPercent']}%"},
            {"name": "动态表情", "state": "已打包", "detail": f"{skin['expressionCount']} 个形态  ·  {skin['eventCount']} 类事件"},
            {"name": "姿态与物理", "state": "未绑定", "detail": f"{manifest['pose']['targetBoneCount']} 根骨骼  ·  30 条动态链  ·  {stats['bdMounts']} 个挂点"},
            {"name": "角色语音", "state": "已随附" if voice["enabled"] else "未附带", "detail": f"{voice['clipCount']} 段录音" if voice["enabled"] else "沿用当前英雄语音，不改衣柜设置。"},
            {"name": "衣柜适配", "state": "待验收", "detail": "导入接口覆盖 beta8 和 beta9，两个版本各有 30 个位置待核对。"}
        ],
        "logs": ["离线包 SHA-256  " + digest, "只读构建未扫描游戏目录。"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=f"{PRODUCT} 安装管理器后端")
    ap.add_argument("action", choices=["check", "install", "repair", "height", "uninstall", "undo", "diagnose", "low", "reset"])
    ap.add_argument("--app", required=True)
    ap.add_argument("--voice", default="0", choices=["0", "1"])
    ap.add_argument("--height", default="keep", choices=["keep", "fixed", "manual", "follow"])
    ap.add_argument("--height-key", default="")
    ap.add_argument("--gpu-key", default="")
    ap.add_argument("--pack", default="")
    ap.add_argument("--state-dir", default="")
    args = ap.parse_args(argv)

    try:
        if DEVELOPMENT_BUILD:
            if args.action != "check":
                raise ManagerError("开发构建只允许查看离线包。")
            result = preview_pack(Path(args.pack) if args.pack else DEFAULT_PACK)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        app = resolve_app_dir(args.app)
        if app is None:
            rep = error_report("未找到有效的基米安装目录（需包含 NightreignModLauncher.exe 与 release-version.json）。", args.app)
            print(json.dumps(rep, ensure_ascii=False))
            return 1

        state_dir = state_root_for(app, args.state_dir or None)
        if args.action == "undo":
            rep = do_undo(app, state_dir)
            print(json.dumps(rep, ensure_ascii=False))
            return 0 if rep["ok"] else 1

        pack_path = Path(args.pack) if args.pack else DEFAULT_PACK
        with_voice = args.voice == "1"
        ctx = analyze(
            app=app,
            pack_path=pack_path,
            with_voice=with_voice,
            state_dir=state_dir,
        )
        if args.action == "check":
            rep = format_check_report(ctx)
        elif args.action in ("diagnose", "low", "reset"):
            rep = lighting(ctx, args.action, args.gpu_key)
        elif args.action == "height":
            rep = change_height(ctx, args.height, args.height_key)
        elif args.action in ("install", "repair"):
            rep = do_install_or_repair(ctx, args.action)
        elif args.action == "uninstall":
            rep = do_uninstall(ctx)
        else:
            raise ManagerError(f"未知操作：{args.action}")

        print(json.dumps(rep, ensure_ascii=False))
        return 0 if rep["ok"] else 1
    except ManagerError as exc:
        rep = error_report(str(exc), args.app)
        print(json.dumps(rep, ensure_ascii=False))
        return 1
    except Exception as exc:
        rep = error_report(f"运行异常：{exc}", args.app, logs=[repr(exc)])
        print(json.dumps(rep, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
