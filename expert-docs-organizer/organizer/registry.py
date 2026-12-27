"""사람 ↔ ID 명부와 처리 기록. 한 번 정한 ID는 바뀌지 않는다."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

from .config import Config

PersonKey = tuple[str, str]  # (이름, 구분)


def _load(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class Registry:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.path = cfg.admin_dir / "registry.json"
        self.people: list[dict] = _load(self.path, {"people": []})["people"]

    def _format(self, n: int) -> str:
        return f"{self.cfg.prefix}{n:0{self.cfg.digits}d}"

    def _next_number(self) -> int:
        return max((p["number"] for p in self.people), default=0) + 1

    def find(self, key: PersonKey) -> str | None:
        for p in self.people:
            if (p["name"], p.get("tag", "")) == key:
                return p["id"]
        return None

    def preview(self, keys: list[PersonKey]) -> dict[PersonKey, str]:
        """명부를 바꾸지 않고 ID를 미리 본다. 새 사람은 가나다순으로 다음 번호를 받는다."""
        out, n = {}, self._next_number()
        for key in sorted(set(keys)):
            existing = self.find(key)
            if existing:
                out[key] = existing
            else:
                out[key] = self._format(n)
                n += 1
        return out

    def assign(self, keys: list[PersonKey]) -> dict[PersonKey, str]:
        out = self.preview(keys)
        now = datetime.now().isoformat(timespec="seconds")
        for key, pid in sorted(out.items(), key=lambda kv: kv[1]):
            if not self.find(key):
                number = int(pid[len(self.cfg.prefix):])
                self.people.append({"id": pid, "number": number, "name": key[0], "tag": key[1], "created": now})
        return out

    def folder_name(self, pid: str, name: str) -> str:
        return f"{pid}{self.cfg.separator}{name}"

    def save(self) -> None:
        _save(self.path, {"people": self.people})


class Ledger:
    """원본 파일(내용 해시)별로 무엇을 어디에 저장했는지 기록한다."""

    def __init__(self, cfg: Config) -> None:
        self.path = cfg.admin_dir / "ledger.json"
        self.files: dict[str, dict] = _load(self.path, {})

    def entry(self, sha1: str, rel: str) -> dict:
        e = self.files.setdefault(sha1, {"path": rel, "saved": {}, "excluded": [], "done": False})
        e["path"] = rel
        return e

    def is_done(self, sha1: str) -> bool:
        return bool(self.files.get(sha1, {}).get("done"))

    def handled_pages(self, sha1: str) -> set[str]:
        e = self.files.get(sha1, {})
        return set(e.get("saved", {})) | set(e.get("excluded", []))

    def saved_info(self) -> dict[str, dict]:
        """저장한 파일(결과 폴더 기준 경로) → {sha1, pages, date}. 문서일자와 글자 기록을 찾는 데 쓴다."""
        out = {}
        for sha1, e in self.files.items():
            for pages, target in e.get("saved", {}).items():
                out[target] = {"sha1": sha1, "pages": pages, "date": e.get("dates", {}).get(pages, "")}
        return out

    def save(self) -> None:
        _save(self.path, self.files)


def allot_name(folder: Path, base: str, sep: str, taken: set[str]) -> str:
    """folder 안에서 겹치지 않는 PDF 파일명. 같은 이름이 있으면 -2, -3 을 붙인다."""
    n, name = 1, f"{base}.pdf"
    while (folder / name).exists() or str(folder / name) in taken:
        n += 1
        name = f"{base}{sep}{n}.pdf"
    taken.add(str(folder / name))
    return name


VERSIONED = ("resume", "profile")  # 여러 건이면 v1, v2 … 로 나누어 두는 종류


def version_number(path: Path) -> int:
    """파일명 끝의 버전 번호(-v3 → 3). 번호가 없으면 1."""
    m = re.search(r"v(\d+)$", path.stem)
    return int(m.group(1)) if m else 1


def latest_version(cfg: Config, folder: Path, kind: str, info: dict[str, dict]) -> Path | None:
    """사람 폴더에서 그 종류의 최신본. 문서일자가 가장 늦은 것, 같으면 버전 번호가 큰 것."""
    files = sorted(folder.glob(f"*{cfg.separator}{cfg.label_of(kind)}*.pdf"))
    if not files:
        return None

    def key(p: Path) -> tuple[str, int]:
        rel = p.relative_to(cfg.output).as_posix()
        day = info.get(rel, {}).get("date") or date.fromtimestamp(p.stat().st_mtime).isoformat()
        return day, version_number(p)

    return max(files, key=key)
