from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import tempfile

import yaml


USER_SKILLS_DIR = (
    Path(__file__).resolve().parents[1] / "skills" / "user"
)


def get_user_skill_dir(username: str) -> Path:
    """获取当前用户创建的技能目录。"""

    user_id = hashlib.sha256(
        username.encode("utf-8")
    ).hexdigest()

    return USER_SKILLS_DIR / user_id
def compute_checksum(content: str) -> str:
    """计算 Skill 文件的内容校验和。"""

    return hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()[:16]
def split_skill(content: str) -> tuple[str, str]:
    """分离 Skill 的 YAML 元数据和 Markdown 正文。"""

    # 兼容没有 Frontmatter 的固定技能。
    if not content.startswith("---\n"):
        return "", content.strip()

    header, sep, body = content[4:].partition("\n---\n")

    if not sep:
        raise ValueError("Invalid skill frontmatter.")

    return header, body.strip()
def read_skill_metadata(
    path: Path,
    scope: str,
) -> dict[str, Any]:
    """读取技能文件，只返回元数据。"""

    if path.is_symlink():
        raise ValueError("Unexpected skill link.")

    content = path.read_text(encoding="utf-8")

    header, body = split_skill(content)

    if not body:
        raise ValueError("Empty skill body.")

    name = path.stem

    # 兼容目前没有 Frontmatter 的固定技能。
    if not header and scope == "main":
        meta = {
            "name": name,
            "description": name.replace("-", " "),
        }

    else:
        meta = yaml.safe_load(header)

    # 校验技能名称。
    if not isinstance(meta, dict) or meta.get("name") != name:
        raise ValueError("Invalid skill name.")

    description = meta.get("description", "")
    tags = meta.get("tags", [])

    if not isinstance(description, str) or not isinstance(tags, list):
        raise ValueError("Invalid skill metadata.")

    return {
        "name": name,
        "description": description,
        "tags": [
            tag for tag in tags
            if isinstance(tag, str)
        ],
        "scope": scope,
        "version": meta.get("version"),
        "created_at": meta.get("created_at"),
        "updated_at": meta.get("updated_at"),
        "path": str(path),
        "checksum": compute_checksum(content),
    }

def save_new_skill(
    username: str,
    name: str,
    description: str,
    body: str,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """创建一份新的用户 Skill。"""

    if not isinstance(username, str) or not username.strip():
        raise ValueError("Missing username.")

    # 校验技能名称。
    if not isinstance(name, str) or not re.fullmatch(
        r"[a-z][a-z0-9-]{0,63}",
        name,
    ):
        raise ValueError("Invalid skill name.")

    if not isinstance(description, str) or not description.strip():
        raise ValueError("Skill description cannot be empty.")

    if not isinstance(body, str) or not body.strip():
        raise ValueError("Skill body cannot be empty.")
    # 统一正文换行符，保证写入和读取时的 Checksum 一致。
    body = body.replace("\r\n", "\n").replace("\r", "\n")

    if tags is None:
        tags = []

    if not isinstance(tags, list) or not all(
        isinstance(tag, str) for tag in tags
    ):
        raise ValueError("Skill tags must be a list of strings.")

    # 创建用户技能目录。
    skill_dir = get_user_skill_dir(username)
    skill_dir.mkdir(parents=True, exist_ok=True)

    path = skill_dir / f"{name}.md"

    # 构建元数据。
    metadata = {
        "name": name,
        "description": description.strip(),
        "version": "1.0.0",
        "scope": "user",
        "tags": tags,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    # 将 Python 字典转换成 YAML 文本。
    frontmatter = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
    )

    # 拼接完整 Markdown。
    content = (
        "---\n"
        + frontmatter
        + "---\n\n"
        + body.strip()
        + "\n"
    )

    # 使用独占创建模式，防止覆盖已有文件。
    with path.open("x", encoding="utf-8") as file:
        file.write(content)

    return {
        **metadata,
        "path": str(path),
        "checksum": compute_checksum(content),
    }

def save_skill_update(
    username: str,
    name: str,
    addition: str,
    expected_version: str,
) -> dict[str, Any]:
    """向当前用户的已有技能追加新的通用经验。"""

    if not isinstance(username, str) or not username.strip():
        raise ValueError("Missing username.")

    if not isinstance(name, str) or not re.fullmatch(
        r"[a-z][a-z0-9-]{0,63}",
        name,
    ):
        raise ValueError("Invalid skill name.")

    if not isinstance(addition, str) or not addition.strip():
        raise ValueError("Skill addition cannot be empty.")

    # 定位当前用户自己的技能文件。
    skill_dir = get_user_skill_dir(username)
    path = skill_dir / f"{name}.md"

    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("Personal skill not found.")

    # 读取原来的 Markdown 文件。
    content = path.read_text(encoding="utf-8")

    if not content.startswith("---\n"):
        raise ValueError("Invalid skill frontmatter.")

    header, separator, body = content[4:].partition("\n---\n")

    if not separator or not body.strip():
        raise ValueError("Invalid skill content.")

    try:
        metadata = yaml.safe_load(header)
    except yaml.YAMLError as exc:
        raise ValueError("Invalid skill metadata.") from exc

    if (
        not isinstance(metadata, dict)
        or metadata.get("name") != name
        or metadata.get("scope") != "user"
    ):
        raise ValueError("Invalid skill metadata.")

    # 检查版本有没有发生变化。
    version = metadata.get("version")

    if not isinstance(version, str) or version != expected_version:
        raise ValueError("Skill version has changed.")

    addition = (
        addition
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip()
    )

    # 防止重复追加相同内容。
    if addition in body:
        raise ValueError("This knowledge already exists.")

    # 更新版本号。
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Invalid skill version.")

    major, minor, patch = version.split(".")

    metadata["version"] = f"{major}.{minor}.{int(patch) + 1}"

    metadata["updated_at"] = datetime.now(
        timezone.utc
    ).isoformat()

    # 保留原来的正文，追加新的经验。
    new_body = body.strip() + "\n\n" + addition

    frontmatter = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
    )

    new_content = (
        "---\n"
        + frontmatter
        + "---\n\n"
        + new_body
        + "\n"
    )

    # 先写入临时文件，再替换原文件。
    temp_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=skill_dir,
        suffix=".tmp",
        delete=False,
    )

    temp_path = Path(temp_file.name)

    try:
        with temp_file as file:
            file.write(new_content)

        temp_path.replace(path)

    finally:
        temp_path.unlink(missing_ok=True)

    return {
        **metadata,
        "path": str(path),
        "checksum": compute_checksum(new_content),
    }