"""원본 파일을 PDF로 바꾼다. 원본은 읽기만 한다."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf

IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
HWP_EXTS = {".hwp", ".hwpx"}
PPT_EXTS = {".ppt", ".pptx"}
DOC_EXTS = {".doc", ".docx"}


class ConvertError(RuntimeError):
    pass


class Converter:
    """한글·파워포인트·워드를 한 번만 띄워 여러 파일에 재사용한다."""

    def __init__(self) -> None:
        if sys.platform == "win32":
            import pythoncom

            pythoncom.CoInitialize()  # 창 프로그램의 작업 스레드에서도 한글·오피스를 조작할 수 있게
        self._hwp = None
        self._ppt = None
        self._word = None

    def to_pdf(self, src: Path, dst: Path) -> None:
        ext = src.suffix.lower()
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".tmp.pdf")
        try:
            if ext == ".pdf":
                shutil.copyfile(src, tmp)
            elif ext in IMAGE_EXTS:
                with pymupdf.open(src) as img:
                    tmp.write_bytes(img.convert_to_pdf())
            elif sys.platform == "win32" and ext in HWP_EXTS:
                self._hwp_to_pdf(src, tmp)
            elif sys.platform == "win32" and ext in PPT_EXTS:
                self._ppt_to_pdf(src, tmp)
            elif sys.platform == "win32" and ext in DOC_EXTS:
                self._word_to_pdf(src, tmp)
            elif ext in HWP_EXTS | PPT_EXTS | DOC_EXTS:
                _libreoffice_to_pdf(src, tmp)
            else:
                raise ConvertError(f"지원하지 않는 형식: {ext}")
            with pymupdf.open(tmp) as doc:  # 열리는 PDF인지 확인
                if doc.page_count == 0:
                    raise ConvertError("변환 결과에 쪽이 없습니다.")
            tmp.replace(dst)
        except ConvertError:
            raise
        except Exception as e:
            raise ConvertError(f"{type(e).__name__}: {e}") from e
        finally:
            tmp.unlink(missing_ok=True)

    # --- Windows: 설치된 프로그램을 자동 조작 ---
    def _hwp_to_pdf(self, src: Path, dst: Path) -> None:
        if self._hwp is None:
            register_hwp_security_module()
            from pyhwpx import Hwp

            self._hwp = Hwp(new=True, visible=False)
            try:  # 확인 창이 떠서 멈추지 않게: 확인 / 확인·취소→확인 / 예·아니오·취소→아니오
                self._hwp.set_message_box_mode(0x1 | 0x10 | 0x2000)
            except Exception:
                pass
        hwp = self._hwp
        try:
            if not hwp.open(str(src), arg="forceopen:true;versionwarning:false"):
                raise ConvertError("한글에서 파일을 열지 못했습니다(암호·손상 여부 확인).")
            hwp.save_as(str(dst), "PDF")
            if not dst.exists() or dst.stat().st_size == 0:  # 반환값 대신 결과 파일로 확인한다
                raise ConvertError("한글에서 PDF로 저장하지 못했습니다.")
        except ConvertError:
            raise
        except Exception:
            self._hwp = None  # 한글이 죽었을 수 있으니 다음 파일에서 새로 띄운다
            raise
        finally:
            try:
                hwp.clear(1)  # 저장하지 않고 닫기
            except Exception:
                self._hwp = None

    def _ppt_to_pdf(self, src: Path, dst: Path) -> None:
        if self._ppt is None:
            import win32com.client

            self._ppt = win32com.client.DispatchEx("PowerPoint.Application")
        try:
            pres = self._ppt.Presentations.Open(str(src), -1, 0, 0)  # 읽기 전용, 창 없이
        except Exception:
            self._ppt = None
            raise
        try:
            pres.SaveAs(str(dst), 32)  # 32 = PDF
        finally:
            pres.Close()

    def _word_to_pdf(self, src: Path, dst: Path) -> None:
        if self._word is None:
            import win32com.client

            self._word = win32com.client.DispatchEx("Word.Application")
            self._word.Visible = False
        try:
            doc = self._word.Documents.Open(str(src), ReadOnly=True)
        except Exception:
            self._word = None
            raise
        try:
            doc.SaveAs(str(dst), FileFormat=17)  # 17 = PDF
        finally:
            doc.Close(False)

    def close(self) -> None:
        for app, quit_ in ((self._hwp, "quit"), (self._ppt, "Quit"), (self._word, "Quit")):
            if app is not None:
                try:
                    getattr(app, quit_)()
                except Exception:
                    pass
        self._hwp = self._ppt = self._word = None


def register_hwp_security_module() -> bool:
    """한글이 파일을 열 때마다 '접근 허용'을 묻지 않도록 보안모듈을 등록한다(현재 사용자 레지스트리).

    모듈 파일은 실행할 때마다 위치가 바뀌지 않도록 사용자 폴더에 복사해 둔다.
    """
    import winreg

    from .settings import app_dir

    name = "FilePathCheckerModule.dll"
    bundled = Path(getattr(sys, "_MEIPASS", "")) / "hwp" / name  # exe 안에 넣어 둔 것
    if not bundled.exists():
        import importlib.util

        spec = importlib.util.find_spec("pyhwpx")
        bundled = Path(spec.submodule_search_locations[0]) / name if spec else bundled
    if not bundled.exists():
        return False
    target = app_dir() / name
    try:
        if not target.exists() or target.stat().st_size != bundled.stat().st_size:
            shutil.copyfile(bundled, target)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\HNC\HwpAutomation\Modules") as key:
            winreg.SetValueEx(key, "FilePathCheckerModule", 0, winreg.REG_SZ, str(target))
        return True
    except OSError:
        return False


def _libreoffice_to_pdf(src: Path, dst: Path) -> None:
    """Windows가 아닐 때의 대체 경로(개발·시험용)."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise ConvertError("이 형식은 Windows(한글·오피스 설치)에서만 변환할 수 있습니다.")
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        copy = work / ("src" + src.suffix.lower())
        shutil.copyfile(src, copy)
        r = subprocess.run(
            [soffice, "--headless", f"-env:UserInstallation=file://{work}/profile",
             "--convert-to", "pdf", "--outdir", str(work), str(copy)],
            capture_output=True, text=True, timeout=180,
        )
        out = work / "src.pdf"
        if not out.exists():
            raise ConvertError(f"LibreOffice 변환 실패: {(r.stderr or r.stdout).strip()[:200]}")
        shutil.copyfile(out, dst)
