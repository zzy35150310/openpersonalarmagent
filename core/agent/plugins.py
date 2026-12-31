"""OPA 插件包解析与导入（不执行任何插件代码）。

支持从链接下载的几类插件包：
- OPA 插件包：根目录 `plugin.json`（name/version/description/instructions/skills）+ `SKILL.md`
- DSH（DeepSeek Harness）插件包：`package.json` 带 `dsh` 字段，导入其中 `skills/**/SKILL.md` 声明式技能；
  原生 JS（index.js / client.js / cordis.patch.yml 里的工具、面板等）依赖 DSH 运行时，OPA 明确不执行并给出提示。
- 纯 Skills 包：任意包含 `SKILL.md`（带 frontmatter）的压缩包，或单个 SKILL.md 链接。
- 导出：生成 DSH / Claude 通用的 `skills/<id>/SKILL.md` 结构压缩包，DSH 技能加载类插件可直接读取。
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.agent.skills import MAX_SKILL_BYTES, SKILL_ID, dump_skill_markdown, parse_frontmatter


MAX_ARCHIVE_BYTES = 30 * 1024 * 1024
MAX_EXTRACTED_BYTES = 25 * 1024 * 1024
MAX_FILES = 400
MAX_SINGLE_FILE_BYTES = 2 * 1024 * 1024
MAX_INSTRUCTIONS_BYTES = 16 * 1024
ALLOWED_SUFFIXES = {
    ".md", ".markdown", ".txt", ".json", ".yml", ".yaml", ".toml",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".css", ".html", ".svg",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".py", ".sh",
}
GITHUB_RE = re.compile(r"^https?://github\.com/([^/\s]+)/([^/\s#?]+)(?:/.*)?$")
NPM_RE = re.compile(r"^https?://(?:www\.)?npmjs\.com/package/((?:@[^/]+/)?[^/?#]+)")


class PluginError(ValueError):
    """插件包无法识别或不符合安全限制。"""


def slugify(value: str, fallback: str = "plugin") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug or fallback)[:48]


def normalize_plugin_url(raw: str) -> str:
    """把用户贴的链接整理成可直接下载的 URL（支持 GitHub 仓库、npm 包、直链）。"""
    value = raw.strip()
    if not value:
        raise PluginError("请粘贴插件链接")
    if len(value) > 2000:
        raise PluginError("链接过长")
    if value.startswith("github:"):
        repo = value[len("github:"):].strip().strip("/")
        if not re.fullmatch(r"[^/\s]+/[^/\s]+", repo):
            raise PluginError("GitHub 链接格式应为 github:用户名/仓库名")
        return f"https://github.com/{repo}/archive/HEAD.zip"
    if value.startswith("npm:"):
        return _npm_tarball_url(value[len("npm:"):].strip())
    match = GITHUB_RE.match(value)
    if match:
        owner, repo = match.group(1), match.group(2)
        if repo.endswith(".git"):
            repo = repo[:-4]
        return f"https://github.com/{owner}/{repo}/archive/HEAD.zip"
    match = NPM_RE.match(value)
    if match:
        return _npm_tarball_url(match.group(1))
    if not value.startswith(("https://", "http://")):
        if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
            return f"https://github.com/{value}/archive/HEAD.zip"
        raise PluginError("只支持 http(s) 链接、GitHub 仓库链接、github:用户/仓库 或 npm:包名")
    return value


def _npm_tarball_url(package: str) -> str:
    package = package.strip().strip("/")
    if not package or "/" in package and not package.startswith("@"):
        raise PluginError("npm 包名格式应为 name 或 @scope/name")
    encoded = package.replace("/", "%2F")
    return f"https://registry.npmjs.org/{encoded}/latest"


async def resolve_download_url(url: str) -> str:
    """npm 页面链接先解析成 tarball 直链。"""
    if "registry.npmjs.org/" in url and url.endswith("/latest"):
        import httpx

        async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
            response = await client.get(url, headers={"Accept": "application/json"})
            if response.status_code != 200:
                raise PluginError(f"查询 npm 包信息失败（HTTP {response.status_code}）")
            data = response.json()
            tarball = (data.get("dist") or {}).get("tarball")
            if not isinstance(tarball, str) or not tarball.startswith(("https://", "http://")):
                raise PluginError("npm 包没有提供可下载的 tarball")
            return tarball
    return url


async def download_plugin(url: str) -> tuple[bytes, str, str]:
    """下载插件源，返回 (内容字节, 最终链接, Content-Type)。"""
    import httpx

    normalized = normalize_plugin_url(url)
    download_url = await resolve_download_url(normalized)
    headers = {"User-Agent": "OPA-Plugin-Installer/1.0"}
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=40) as client:
            async with client.stream("GET", download_url, headers=headers) as response:
                if response.status_code >= 400:
                    raise PluginError(f"下载插件失败（HTTP {response.status_code}），请检查链接是否正确或仓库是否公开")
                content_type = response.headers.get("content-type", "")
                length = response.headers.get("content-length")
                if length and length.isdigit() and int(length) > MAX_ARCHIVE_BYTES:
                    raise PluginError("插件包超过 30 MB 上限")
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES:
                        raise PluginError("插件包超过 30 MB 上限")
                    chunks.append(chunk)
                return b"".join(chunks), str(response.url), content_type
    except httpx.HTTPError as exc:
        raise PluginError(f"下载插件失败：{type(exc).__name__}") from exc


@dataclass
class ParsedSkill:
    id_hint: str
    name: str
    description: str
    instructions: str
    required_permissions: list[str] = field(default_factory=list)


@dataclass
class ParsedPlugin:
    format: str
    name: str
    version: str
    description: str
    author: str
    homepage: str
    skills: list[ParsedSkill]
    instructions: str
    unsupported: list[str]
    warnings: list[str]


def _safe_member_path(name: str) -> Path | None:
    cleaned = name.replace("\\", "/")
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise PluginError("插件包包含绝对路径，已拒绝")
    parts = [part for part in cleaned.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise PluginError("插件包包含越界路径（..），已拒绝")
    if any(part == "__MACOSX" for part in parts):
        return None
    if not parts:
        return None
    return Path(*parts)


def extract_archive(data: bytes, dest: Path) -> None:
    """把 zip / tar 解包到 dest；拒绝符号链接、越界路径与超限体积，只保留允许的文本类文件。"""
    dest.mkdir(parents=True, exist_ok=True)
    file_count = 0
    total = 0

    def write_member(relative: Path, raw: bytes, executable: bool = False) -> None:
        nonlocal file_count, total
        if relative.suffix.lower() not in ALLOWED_SUFFIXES:
            return
        if len(raw) > MAX_SINGLE_FILE_BYTES:
            raise PluginError(f"插件包中的文件过大：{relative}")
        file_count += 1
        total += len(raw)
        if file_count > MAX_FILES:
            raise PluginError(f"插件包文件数量超过 {MAX_FILES} 个上限")
        if total > MAX_EXTRACTED_BYTES:
            raise PluginError("插件包解压后超过 25 MB 上限")
        target = (dest / relative).resolve()
        if dest.resolve() not in target.parents:
            raise PluginError("插件包路径越出临时目录，已拒绝")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)

    stream = io.BytesIO(data)
    if zipfile.is_zipfile(stream):
        with zipfile.ZipFile(stream) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise PluginError("插件包包含符号链接，已拒绝")
                relative = _safe_member_path(info.filename)
                if relative is None:
                    continue
                if info.file_size > MAX_SINGLE_FILE_BYTES:
                    raise PluginError(f"插件包中的文件过大：{relative}")
                write_member(relative, archive.read(info))
        return
    stream.seek(0)
    try:
        archive = tarfile.open(fileobj=stream, mode="r:*")
    except tarfile.TarError:
        archive = None
    if archive is not None:
        with archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                if member.issym() or member.islnk():
                    raise PluginError("插件包包含符号链接，已拒绝")
                if not member.isfile():
                    continue
                relative = _safe_member_path(member.name)
                if relative is None:
                    continue
                if member.size > MAX_SINGLE_FILE_BYTES:
                    raise PluginError(f"插件包中的文件过大：{relative}")
                extracted = archive.extractfile(member)
                write_member(relative, extracted.read() if extracted else b"")
        return
    raise PluginError("无法识别的插件包：只支持 zip / tar.gz 压缩包，或单个 SKILL.md 链接")


def _skill_from_markdown_file(path: Path, fallback_description: str = "") -> ParsedSkill | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    meta, instructions = parse_frontmatter(raw)
    if not instructions:
        return None
    dir_name = path.parent.name if path.name.lower() == "skill.md" else path.stem
    name_value = meta.get("name") if isinstance(meta.get("name"), str) and str(meta.get("name", "")).strip() else dir_name
    id_hint = str(name_value).strip()
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        description = fallback_description or f"来自 {path.name} 的技能"
    permissions_value = meta.get("required_permissions") or meta.get("permissions")
    permissions: list[str] = []
    if isinstance(permissions_value, list):
        permissions = [str(item).strip() for item in permissions_value if str(item).strip()]
    elif isinstance(permissions_value, str) and permissions_value.strip():
        permissions = [item.strip() for item in permissions_value.split(",") if item.strip()]
    if len(instructions.encode("utf-8")) > MAX_SKILL_BYTES:
        instructions = instructions[: MAX_SKILL_BYTES // 2]
    return ParsedSkill(id_hint=id_hint, name=str(name_value).strip(), description=str(description).strip(), instructions=instructions.strip(), required_permissions=permissions)


def _find_root_files(base: Path, filename: str) -> list[Path]:
    """最多向下找 2 层，兼容 GitHub zip 的 repo-main/ 顶层目录。"""
    results: list[Path] = []
    for depth in range(0, 3):
        pattern = "/".join(["*"] * depth + [filename]) if depth else filename
        for path in sorted(base.glob(pattern)):
            if path.is_file() and not path.is_symlink():
                results.append(path)
    # 更深层的 DSH 插件 skills/**/SKILL.md 另外单独扫描
    return results


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def inspect_package(base: Path, source_name: str = "") -> ParsedPlugin:
    """检查解包后的插件目录，提取声明式技能/指令；不执行任何代码。"""
    parsed_skills: list[ParsedSkill] = []
    seen_dirs: set[Path] = set()
    warnings: list[str] = []
    unsupported: list[str] = []
    # 1) 所有 skills/**/SKILL.md 与 **/SKILL.md
    for skill_md in sorted(base.rglob("SKILL.md")):
        if not skill_md.is_file() or skill_md.is_symlink():
            continue
        if "node_modules" in skill_md.parts:
            continue
        skill = _skill_from_markdown_file(skill_md)
        if skill is None:
            warnings.append(f"跳过缺少正文的 {skill_md.relative_to(base)}")
            continue
        parsed_skills.append(skill)
        seen_dirs.add(skill_md.parent.resolve())

    plugin_json: dict[str, Any] | None = None
    package_json: dict[str, Any] | None = None
    for path in _find_root_files(base, "plugin.json"):
        plugin_json = _read_json(path)
        if plugin_json is not None:
            break
    for path in _find_root_files(base, "package.json"):
        candidate = _read_json(path)
        if candidate is not None and (candidate.get("dsh") is not None or candidate.get("name")):
            package_json = candidate
            if candidate.get("dsh") is not None:
                break

    is_dsh = bool(package_json and isinstance(package_json.get("dsh"), dict))
    instructions = ""
    # 旧版 OPA 技能目录（skill.json + SKILL.md）里的 skill.json 元数据
    for manifest_path in sorted(base.rglob("skill.json")):
        if "node_modules" in manifest_path.parts or manifest_path.is_symlink():
            continue
        manifest = _read_json(manifest_path)
        if not manifest:
            continue
        skill_md = manifest_path.parent / "SKILL.md"
        if not skill_md.is_file():
            continue
        skill_id = str(manifest.get("id") or manifest_path.parent.name)
        for skill in parsed_skills:
            if skill.id_hint in {skill_id, manifest_path.parent.name, str(manifest.get("name", ""))}:
                skill.id_hint = skill_id
                skill.name = str(manifest.get("name") or skill.name)
                skill.description = str(manifest.get("description") or skill.description)
                perms = manifest.get("required_permissions")
                if isinstance(perms, list):
                    skill.required_permissions = [str(item) for item in perms if str(item).strip()]
                break

    if plugin_json is not None:
        fmt = "opa"
        name = str(plugin_json.get("name") or plugin_json.get("id") or (base.name if base.name else "OPA 插件"))
        version = str(plugin_json.get("version") or "1.0.0")
        description = str(plugin_json.get("description") or "")
        author = str(plugin_json.get("author") or "")
        homepage = str(plugin_json.get("homepage") or "")
        inline = plugin_json.get("instructions")
        if isinstance(inline, str):
            instructions = inline.strip()[:MAX_INSTRUCTIONS_BYTES]
        elif isinstance(inline, str) is False and inline is not None:
            warnings.append("plugin.json 的 instructions 字段必须是字符串，已忽略")
        if not instructions:
            for path in _find_root_files(base, "INSTRUCTIONS.md"):
                try:
                    text = path.read_text(encoding="utf-8").strip()
                except (OSError, UnicodeError):
                    continue
                if text:
                    instructions = text[:MAX_INSTRUCTIONS_BYTES]
                    break
    elif is_dsh:
        fmt = "dsh"
        assert package_json is not None
        dsh_meta = package_json.get("dsh") or {}
        name = str(package_json.get("name") or "DSH 插件")
        version = str(package_json.get("version") or "0.0.0")
        author_value = package_json.get("author")
        if isinstance(author_value, dict):
            author = str(author_value.get("name") or "")
        else:
            author = str(author_value or "")
        description = str(package_json.get("description") or "")
        homepage = str(package_json.get("homepage") or "")
        native_parts: list[str] = []
        patch = ((dsh_meta.get("bundle") or {}).get("patch") if isinstance(dsh_meta.get("bundle"), dict) else None) or dsh_meta.get("patch")
        if isinstance(patch, str):
            native_parts.append("cordis.patch.yml（Agent 预设/工具/面板配置）")
        for js_name in ("index.js", "index.mjs", "client.js", "client.mjs"):
            if any((path.parent / js_name).exists() for path in _find_root_files(base, "package.json")):
                native_parts.append(js_name)
        if native_parts:
            unsupported.append("这是 DSH 原生 JS 插件，以下运行时部分需要 DSH（Cordis）宿主，OPA 不会执行：" + "、".join(dict.fromkeys(native_parts)))
        if not parsed_skills:
            raise PluginError("这个 DSH 插件只包含 JS 运行时代码，没有可导入的 skills/**/SKILL.md 技能声明；OPA 无法直接运行 DSH 的 JS 插件（DSH 与 OPA 运行时不同）。请换一个带 Skills 的 DSH 插件，或使用 OPA 格式插件。")
    else:
        fmt = "skills"
        name = source_name or (base.name if base.name else "技能包")
        version = "1.0.0"
        description = "导入的技能包"
        author = ""
        homepage = ""
    for meta in (package_json or {}, plugin_json or {}):
        if not description and isinstance(meta.get("description"), str):
            description = meta["description"]

    if not parsed_skills and not instructions:
        raise PluginError("插件包里没有找到可导入的 Skill（SKILL.md）或指令（plugin.json 的 instructions / INSTRUCTIONS.md）")
    if fmt == "skills":
        # 去掉 GitHub zip 的 repo-main 顶层目录名
        top = {path.parts[0] for path in base.rglob("SKILL.md") if len(path.parts) > 1}
        if len(top) == 1 and not list(base.glob("SKILL.md")):
            root_name = next(iter(top))
            if root_name:
                name = root_name
    # 去重
    deduped: list[ParsedSkill] = []
    seen_ids: set[str] = set()
    for skill in parsed_skills:
        candidate = slugify(skill.id_hint or skill.name)
        base_candidate = candidate
        counter = 2
        while candidate in seen_ids:
            candidate = f"{base_candidate}-{counter}"[:64]
            counter += 1
        seen_ids.add(candidate)
        skill.id_hint = candidate
        deduped.append(skill)
    return ParsedPlugin(
        format=fmt,
        name=name,
        version=version,
        description=description,
        author=author,
        homepage=homepage,
        skills=deduped,
        instructions=instructions,
        unsupported=unsupported,
        warnings=warnings,
    )


def inspect_single_markdown(data: bytes, url: str) -> ParsedPlugin:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PluginError("无法识别的文件内容：既不是压缩包，也不是 UTF-8 文本") from exc
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise PluginError("SKILL.md 超过 64 KiB 上限")
    meta, instructions = parse_frontmatter(text)
    if not instructions:
        raise PluginError("链接内容不是有效的 SKILL.md（没有正文）")
    filename = url.rstrip("/").split("/")[-1].split("?")[0] or "skill.md"
    fallback_id = Path(filename).stem if filename.lower().endswith((".md", ".markdown")) else "linked-skill"
    name_value = meta.get("name") if isinstance(meta.get("name"), str) and str(meta.get("name", "")).strip() else fallback_id
    description = str(meta.get("description") or f"通过链接导入的技能（{filename}）")
    permission_value = meta.get("required_permissions") or meta.get("permissions")
    permissions: list[str] = []
    if isinstance(permission_value, list):
        permissions = [str(item).strip() for item in permission_value if str(item).strip()]
    elif isinstance(permission_value, str):
        permissions = [item.strip() for item in permission_value.split(",") if item.strip()]
    skill = ParsedSkill(id_hint=slugify(str(name_value)), name=str(name_value).strip(), description=description.strip(), instructions=instructions.strip(), required_permissions=permissions)
    return ParsedPlugin(format="markdown", name=skill.name, version="1.0.0", description=skill.description, author="", homepage="", skills=[skill], instructions="", unsupported=[], warnings=[])


def parse_download(data: bytes, content_type: str, url: str) -> ParsedPlugin:
    """根据下载内容判断包类型并解析（zip / tar / 单个 SKILL.md）。"""
    if not data:
        raise PluginError("下载到的插件内容为空")
    stream = io.BytesIO(data)
    looks_archive = zipfile.is_zipfile(stream) or data[:2] == b"\x1f\x8b" or data[:6] == b"ustar\x00" or data[257:262] == b"ustar"
    if not looks_archive and content_type.startswith(("text/markdown", "text/plain")):
        return inspect_single_markdown(data, url)
    if not looks_archive:
        # 有些服务器把 zip 标成 octet-stream，尝试按文本解析，失败再提示
        try:
            return inspect_single_markdown(data, url)
        except PluginError:
            pass
    import tempfile

    with tempfile.TemporaryDirectory(prefix="opa-plugin-") as tmp:
        base = Path(tmp) / "package"
        extract_archive(data, base)
        name_hint = ""
        if url:
            name_hint = Path(url.split("?")[0].rstrip("/")).stem or ""
        if not any(base.rglob("*")):
            raise PluginError("插件包里没有可用的文件")
        return inspect_package(base, source_name=name_hint)


def export_bundle_zip(record: dict[str, Any], skills_payload: list[dict[str, Any]]) -> bytes:
    """导出为 DSH / Claude 通用的 Skills 结构压缩包（skills/<id>/SKILL.md）。"""
    buffer = io.BytesIO()
    manifest: dict[str, Any] = {
        "name": record.get("name"),
        "version": record.get("version") or "1.0.0",
        "description": record.get("description") or "",
        "format": "opas-skills",
        "skills": [item["id"] for item in skills_payload],
    }
    if record.get("instructions"):
        manifest["instructions"] = record["instructions"]
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("plugin.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for item in skills_payload:
            markdown = dump_skill_markdown(item["id"], item["description"], item["instructions"], item.get("required_permissions") or [], item.get("plugin_id"))
            archive.writestr(f"skills/{item['id']}/SKILL.md", markdown)
        archive.writestr(
            "README.md",
            "# OPA 插件技能包（兼容 DSH / Claude Skills 格式）\n\n"
            "- `skills/<id>/SKILL.md` 带 YAML frontmatter（name / description），DSH 的技能加载类插件可以直接读取。\n"
            "- 在 OPA 中可直接用插件页粘贴该压缩包链接安装，或在设置 → Skills 中查看。\n",
        )
    return buffer.getvalue()
