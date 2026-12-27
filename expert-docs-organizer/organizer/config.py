"""설정 파일(config.toml) 읽기."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# 문서 종류 내부 코드 → 기본 한글 이름(파일명에 쓰임)
DEFAULT_LABELS = {
    "resume": "이력서",
    "profile": "프로필",
    "bank": "통장사본",
    "id": "신분증사본",
    "id_bank": "신분증통장사본",
}
# 계획서에서만 쓰는 종류(파일로 저장하지 않음)
OTHER_LABEL = "기타"
UNKNOWN_LABEL = "미분류"

SOURCE_EXTS = {".pdf", ".hwp", ".hwpx", ".ppt", ".pptx", ".doc", ".docx", ".jpg", ".jpeg", ".png"}
EDITABLE_EXTS = {".hwp", ".hwpx", ".ppt", ".pptx", ".doc", ".docx"}


@dataclass
class Config:
    input: Path
    output: Path
    prefix: str = "L"
    digits: int = 3
    separator: str = "-"
    labels: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LABELS))
    keep_editable_original: bool = True
    ocr_engine: str = "auto"  # auto | windows | tesseract | none
    tesseract_cmd: str = ""
    ocr_dpi: int = 200
    api_enabled: bool = True
    api_model: str = "claude-opus-5-6"
    api_effort: str = "medium"
    api_classify: bool = True
    api_key: str = ""  # 비어 있으면 환경변수·로그인 정보를 쓴다
    write_person_txt: bool = True
    max_file_mb: float = 5.0  # 이보다 큰 PDF는 그림을 다시 압축해 줄인다(0이면 줄이지 않음)

    @property
    def admin_dir(self) -> Path:
        return self.output / "_관리"

    @property
    def cache_dir(self) -> Path:
        return self.admin_dir / "cache"

    @property
    def plan_path(self) -> Path:
        return self.output / "계획서.xlsx"

    def label_of(self, code: str, other_label: str = "") -> str:
        """종류 코드 → 계획서·파일명에 쓰는 이름. 그 밖의 서류(other)는 서류 이름을 그대로 쓴다."""
        if code == "other":
            return other_label or OTHER_LABEL
        if code == "unknown":
            return UNKNOWN_LABEL
        return self.labels[code]

    def code_of(self, label: str) -> str:
        """계획서의 문서종류 글자 → 종류 코드. 기본 다섯 가지가 아니면 그 밖의 서류(other)."""
        label = (label or "").strip()
        for code, name in self.labels.items():
            if name == label:
                return code
        if label in (UNKNOWN_LABEL, ""):
            return "unknown"
        return "other"

    @property
    def max_file_bytes(self) -> int:
        return int(self.max_file_mb * 1024 * 1024)


def load_config(path: Path) -> Config:
    if not path.exists():
        raise SystemExit(
            f"설정 파일이 없습니다: {path}\n"
            "config.example.toml 을 config.toml 로 복사한 뒤 폴더 경로를 적어 주세요."
        )
    with path.open("rb") as f:
        raw = tomllib.load(f)
    paths = raw.get("paths", {})
    if not paths.get("input") or not paths.get("output"):
        raise SystemExit("config.toml 의 [paths] 에 input, output 폴더를 적어 주세요.")
    naming = raw.get("naming", {})
    opts = raw.get("options", {})
    api = raw.get("api", {})
    labels = dict(DEFAULT_LABELS)
    labels.update(naming.get("labels", {}))
    cfg = Config(
        input=Path(paths["input"]).expanduser(),
        output=Path(paths["output"]).expanduser(),
        prefix=naming.get("prefix", "L"),
        digits=int(naming.get("digits", 3)),
        separator=naming.get("separator", "-"),
        labels=labels,
        keep_editable_original=bool(opts.get("keep_editable_original", True)),
        ocr_engine=opts.get("ocr_engine", "auto"),
        tesseract_cmd=opts.get("tesseract_cmd", ""),
        ocr_dpi=int(opts.get("ocr_dpi", 200)),
        api_enabled=bool(api.get("enabled", True)),
        api_model=api.get("model", "claude-opus-5-6"),
        api_effort=api.get("effort", "medium"),
        api_classify=bool(api.get("use_for_classification", True)),
        write_person_txt=bool(opts.get("write_person_txt", True)),
        max_file_mb=float(opts.get("max_file_mb", 5)),
    )
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    """원본 보호: 결과 폴더가 원본 폴더 안에 있으면 멈춘다."""
    try:
        inside = cfg.output.resolve().is_relative_to(cfg.input.resolve())
    except OSError:
        inside = False
    if inside:
        raise SystemExit("결과 폴더는 원본 폴더 바깥에 두어야 합니다(원본 보호).")
