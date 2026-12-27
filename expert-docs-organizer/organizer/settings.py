"""창 프로그램의 설정 저장. API 키는 Windows 계정으로 암호화해 이 PC에만 둔다."""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

from .config import Config, validate

MODELS = ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]
_DEFAULTS = {"input": "", "output": "", "model": MODELS[0], "effort": "medium", "prefix": "L", "digits": 3,
             "max_file_mb": 5, "api_key_protected": ""}


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    path = Path(base) / "ExpertDocsOrganizer"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _path() -> Path:
    return app_dir() / "settings.json"


def protect(text: str) -> str:
    """Windows DPAPI로 암호화한다. 같은 PC의 같은 Windows 계정에서만 풀 수 있다."""
    if not text or sys.platform != "win32":
        return ""  # Windows가 아니면 키를 저장하지 않는다
    import win32crypt

    blob = win32crypt.CryptProtectData(text.encode("utf-8"), "ExpertDocsOrganizer", None, None, None, 0)
    return base64.b64encode(blob).decode("ascii")


def unprotect(blob: str) -> str:
    if not blob or sys.platform != "win32":
        return ""
    import win32crypt

    try:
        return win32crypt.CryptUnprotectData(base64.b64decode(blob), None, None, None, 0)[1].decode("utf-8")
    except Exception:  # 다른 PC·다른 계정에서 가져온 설정이면 풀 수 없다
        return ""


def load() -> dict:
    data = dict(_DEFAULTS)
    try:
        data.update(json.loads(_path().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    data["api_key"] = unprotect(data.get("api_key_protected", ""))
    return data


def save(data: dict) -> None:
    stored = {k: data.get(k, v) for k, v in _DEFAULTS.items()}
    stored["api_key_protected"] = protect(data.get("api_key", ""))
    _path().write_text(json.dumps(stored, ensure_ascii=False, indent=1), encoding="utf-8")


def _number(value, default: float) -> float:
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return default


def to_config(data: dict) -> Config:
    """창에 입력한 값으로 실행 설정을 만든다. 값이 빠졌으면 SystemExit."""
    if not data.get("input") or not data.get("output"):
        raise SystemExit("원본 폴더와 결과 폴더를 먼저 정해 주세요.")
    cfg = Config(
        input=Path(data["input"]),
        output=Path(data["output"]),
        prefix=str(data.get("prefix") or "L"),
        digits=int(data.get("digits") or 3),
        api_model=data.get("model") or MODELS[0],
        api_effort=data.get("effort") or "medium",
        api_key=data.get("api_key", ""),
        max_file_mb=_number(data.get("max_file_mb"), 5.0),
    )
    validate(cfg)
    return cfg
