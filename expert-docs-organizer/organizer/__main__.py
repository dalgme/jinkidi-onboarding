"""실행: python -m organizer <명령> [--config config.toml]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="organizer", description="전문가 서류 정리 도구")
    parser.add_argument("--config", default="config.toml", help="설정 파일 경로")
    parser.add_argument("--log", default="", help="화면 대신 이 파일에 기록(창 없는 exe로 명령 실행할 때)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="환경 점검")
    p = sub.add_parser("plan", help="계획서(엑셀) 만들기 — 파일은 건드리지 않음")
    p.add_argument("--all", action="store_true", help="이미 처리한 파일도 다시 포함")
    p.add_argument("--no-api", action="store_true", help="API 보조 판단 없이")
    p.add_argument("--limit", type=int, default=0, help="앞에서 N개 파일만(시험용)")
    sub.add_parser("apply", help="계획서대로 결과 폴더에 저장")
    p = sub.add_parser("extract", help="이력서·프로필에서 이력 정보 추출")
    p.add_argument("--force", action="store_true", help="이미 추출한 사람도 다시")
    p.add_argument("--only", default="", help="이 ID만(예: L001)")
    p = sub.add_parser("ocr", help="파일 한 개의 글자를 읽어 보여 줌(스캔이 왜 안 읽히는지 확인용)")
    p.add_argument("file")
    args = parser.parse_args(argv)
    if args.log:
        sys.stdout = sys.stderr = open(args.log, "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔에서 한글이 깨지지 않게
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    cfg = load_config(Path(args.config))

    if args.command == "doctor":
        from .doctor import run

        return 0 if run(cfg) else 1
    if args.command == "plan":
        from .plan import make_plan

        make_plan(cfg, include_done=args.all, use_api=not args.no_api, limit=args.limit)
    elif args.command == "apply":
        from .apply import apply_plan

        apply_plan(cfg)
    elif args.command == "ocr":
        from . import ocr
        from .analyze import read_pages
        from .convert import Converter

        engine = ocr.make_engine(cfg.ocr_engine, cfg.tesseract_cmd)
        pdf = cfg.cache_dir / "ocr-test.pdf"
        Converter().to_pdf(Path(args.file), pdf)
        print(f"OCR: {engine.name}")
        for page in read_pages(pdf, engine, cfg.ocr_dpi)[0]:
            print(f"--- {page.index + 1}쪽 ---\n{page.text.strip()}")
    elif args.command == "extract":
        from .extract import extract_all

        extract_all(cfg, force=args.force, only=args.only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
