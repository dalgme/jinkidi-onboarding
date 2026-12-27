"""창 프로그램. 폴더와 API 키를 입력하고 단계별 버튼으로 실행한다."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, settings


class _QueueWriter:
    """print 출력을 창의 기록 칸으로 보낸다(작업 스레드 → 화면 스레드)."""

    def __init__(self, q: queue.Queue) -> None:
        self.q = q

    def write(self, text: str) -> int:
        if text:
            self.q.put(text)
        return len(text)

    def flush(self) -> None:
        pass


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 — 사용자가 고른 결과 파일·폴더를 연다
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.busy = False
        self.log_queue: queue.Queue = queue.Queue()
        sys.stdout = sys.stderr = _QueueWriter(self.log_queue)
        data = settings.load()
        self.vars = {
            "input": tk.StringVar(value=data["input"]),
            "output": tk.StringVar(value=data["output"]),
            "api_key": tk.StringVar(value=data["api_key"]),
            "model": tk.StringVar(value=data["model"]),
            "max_file_mb": tk.StringVar(value=str(data["max_file_mb"])),
        }
        self.extra = {k: data[k] for k in ("effort", "prefix", "digits")}
        self.status = tk.StringVar(value="준비됨")
        self.chat = None  # 대화는 처음 보낼 때 시작한다
        self.chat_key: tuple = ()
        self._build()
        self.root.after(100, self._drain_log)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    # --- 화면 ---
    def _build(self) -> None:
        root = self.root
        root.title(f"전문가 서류 정리 {__version__}")
        root.geometry("880x760")
        root.minsize(760, 600)
        pad = {"padx": 8, "pady": 4}

        box = ttk.LabelFrame(root, text="설정")
        box.pack(fill="x", padx=10, pady=(10, 4))
        box.columnconfigure(1, weight=1)
        for row, (key, label) in enumerate((("input", "원본 폴더"), ("output", "결과 폴더"))):
            ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", **pad)
            ttk.Entry(box, textvariable=self.vars[key]).grid(row=row, column=1, sticky="ew", **pad)
            ttk.Button(box, text="찾아보기", command=lambda k=key: self._browse(k)).grid(row=row, column=2, **pad)
        ttk.Label(box, text="API 키").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(box, textvariable=self.vars["api_key"], show="•").grid(row=2, column=1, sticky="ew", **pad)
        ttk.Combobox(box, textvariable=self.vars["model"], values=settings.MODELS, state="readonly",
                     width=18).grid(row=2, column=2, **pad)
        limit = ttk.Frame(box)
        limit.grid(row=3, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(limit, text="용량 제한").pack(side="left")
        ttk.Entry(limit, textvariable=self.vars["max_file_mb"], width=6, justify="right").pack(side="left", padx=(14, 4))
        ttk.Label(limit, text="MB — 저장한 PDF가 이보다 크면 자동으로 줄여 다시 저장합니다(0이면 줄이지 않음)").pack(side="left")
        ttk.Label(
            box, foreground="#555555",
            text="원본 폴더는 읽기만 합니다. API 키는 이 PC의 Windows 계정으로 암호화해 저장하며, 이력 정보 추출과 AI와 대화에 쓰입니다.",
        ).grid(row=4, column=0, columnspan=3, sticky="w", **pad)

        steps = ttk.LabelFrame(root, text="순서대로 실행")
        steps.pack(fill="x", padx=10, pady=4)
        self.buttons: list[ttk.Button] = []
        for col, (label, command) in enumerate((
            ("1. 환경 점검", self.on_doctor),
            ("2. 계획 만들기", self.on_plan),
            ("계획서 열기", self.on_open_plan),
            ("3. 계획대로 실행", self.on_apply),
            ("4. 이력 정보 추출", self.on_extract),
            ("결과 폴더 열기", self.on_open_output),
        )):
            b = ttk.Button(steps, text=label, command=command)
            b.grid(row=0, column=col, sticky="ew", padx=6, pady=8)
            steps.columnconfigure(col, weight=1)
            self.buttons.append(b)

        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=4)
        frame = ttk.Frame(self.tabs)
        self.tabs.add(frame, text="  작업 기록  ")
        self.log = tk.Text(frame, wrap="word", state="disabled", height=20)
        scroll = ttk.Scrollbar(frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self._build_chat()
        ttk.Label(root, textvariable=self.status, anchor="w").pack(fill="x", padx=12, pady=(0, 8))
        self._write(
            "처음이면 '1. 환경 점검'부터 실행하세요.\n"
            "2번은 계획서(엑셀)만 만듭니다. 계획서의 노란 줄을 확인·수정해 저장한 뒤 3번을 누르면 결과 폴더에 저장됩니다.\n\n"
        )

    def _build_chat(self) -> None:
        tab = ttk.Frame(self.tabs)
        self.tabs.add(tab, text="  AI와 대화  ")
        top = ttk.Frame(tab)
        top.pack(fill="both", expand=True)
        self.talk = tk.Text(top, wrap="word", state="disabled", height=14)
        scroll = ttk.Scrollbar(top, command=self.talk.yview)
        self.talk.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.talk.pack(side="left", fill="both", expand=True)
        self.talk.tag_configure("me", foreground="#0b4f9e", spacing1=8)
        self.talk.tag_configure("ai", spacing1=8)
        self.talk.tag_configure("note", foreground="#777777")
        self.talk.tag_configure("error", foreground="#b00020", spacing1=8)
        bottom = ttk.Frame(tab)
        bottom.pack(fill="x", pady=(6, 2))
        self.ask = tk.Text(bottom, wrap="word", height=3)
        self.ask.pack(side="left", fill="x", expand=True)
        self.ask.bind("<Return>", self._on_enter)
        side = ttk.Frame(bottom)
        side.pack(side="right", padx=(6, 0))
        self.send_button = ttk.Button(side, text="보내기", command=self.on_send)
        self.send_button.pack(fill="x")
        ttk.Button(side, text="새 대화", command=self.on_new_chat).pack(fill="x", pady=(4, 0))
        self.buttons.append(self.send_button)
        self._say("note", (
            "보류·검토필요·실행 중 문제가 난 건을 물어보세요. 예) \"보류된 건 정리해 줘\", \"5번 줄은 왜 검토필요야?\", "
            "\"7번 줄은 홍길동 통장사본으로 바꿔 줘\"\n"
            "AI는 계획서와 실행 기록을 직접 확인하고, 요청하면 계획서 칸을 고칩니다(고치기 전 계획서는 자동 보관). "
            "실제 저장은 '3. 계획대로 실행'을 눌러야 됩니다.\n"
            "신분증·통장사본·미분류 문서의 내용은 AI에게 보내지 않습니다. 파일명·쪽·검토사유와 여기에 쓰신 글은 전송됩니다. "
            "Enter로 보내고, Shift+Enter로 줄을 바꿉니다.\n"
        ))

    def _say(self, tag: str, text: str) -> None:
        self.talk.configure(state="normal")
        self.talk.insert("end", text + "\n", tag)
        self.talk.see("end")
        self.talk.configure(state="disabled")

    def _on_enter(self, event) -> str | None:
        if event.state & 0x1:  # Shift+Enter 는 줄바꿈
            return None
        self.on_send()
        return "break"

    def _browse(self, key: str) -> None:
        chosen = filedialog.askdirectory(initialdir=self.vars[key].get() or None)
        if chosen:
            self.vars[key].set(os.path.normpath(chosen))

    def _write(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_log(self) -> None:
        try:
            while True:
                item = self.log_queue.get_nowait()
                if not isinstance(item, tuple):
                    self._write(item)
                elif item[0] == "say":  # 대화 탭에 쓸 글
                    self._say(item[1], item[2])
                else:  # 작업 스레드가 보낸 '끝' 신호
                    self._finish(*item)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_log)

    # --- 설정 ---
    def _data(self) -> dict:
        data = {k: v.get().strip() for k, v in self.vars.items()}
        data.update(self.extra)
        return data

    def _config(self):
        data = self._data()
        settings.save(data)
        return settings.to_config(data)

    def _has_key(self) -> bool:
        return bool(self.vars["api_key"].get().strip() or os.environ.get("ANTHROPIC_API_KEY")
                    or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def _close(self) -> None:
        if self.busy and not messagebox.askyesno("확인", "작업이 진행 중입니다. 그래도 닫을까요?"):
            return
        try:
            settings.save(self._data())
        finally:
            self.root.destroy()

    # --- 작업 실행 ---
    def _start(self, title: str, work, quiet: bool = False) -> None:
        if self.busy:
            return
        try:
            cfg = self._config()
        except SystemExit as e:
            messagebox.showwarning("설정 확인", str(e))
            return
        self.busy = True
        for b in self.buttons:
            b.state(["disabled"])
        self.status.set(f"{title} 진행 중…")
        if not quiet:
            self.tabs.select(0)
            self._write(f"\n━━ {title} ━━\n")

        def run() -> None:
            try:
                work(cfg)
                result = "끝"
            except SystemExit as e:  # 사용자에게 알려 줄 문제(설정·순서)
                print(f"\n{e}")
                result = "중단"
            except PermissionError as e:
                print(f"\n파일을 쓸 수 없습니다: {e.filename}\n엑셀 등에서 그 파일을 닫은 뒤 다시 실행하세요.")
                result = "중단"
            except Exception:
                print("\n예기치 못한 오류입니다. 아래 내용을 그대로 전달해 주세요.\n" + traceback.format_exc())
                result = "오류"
            self.log_queue.put((title, result))  # 화면 갱신은 화면 스레드가 한다

        threading.Thread(target=run, daemon=True).start()

    def _finish(self, title: str, result: str) -> None:
        self.busy = False
        for b in self.buttons:
            b.state(["!disabled"])
        self.status.set(f"{title} — {result}")
        if title in ("계획 만들기", "계획대로 실행") and result == "끝":
            self._write("보류·검토필요·문제 건은 'AI와 대화' 탭에서 물어볼 수 있습니다.\n")

    def on_doctor(self) -> None:
        from .doctor import run

        has_key = self._has_key()  # 화면 값은 화면 스레드에서 읽어 둔다

        def work(cfg):
            cfg.api_enabled = has_key
            run(cfg)
            if not cfg.api_enabled:
                print("API 키가 없습니다. 폴더 정리는 되지만 '4. 이력 정보 추출'은 키를 넣어야 합니다.")

        self._start("환경 점검", work)

    def on_plan(self) -> None:
        from .plan import make_plan

        has_key = self._has_key()
        self._start("계획 만들기", lambda cfg: make_plan(cfg, use_api=has_key))

    def on_apply(self) -> None:
        if not messagebox.askyesno("확인", "계획서(엑셀)를 확인하고 저장하셨나요?\n계획서대로 결과 폴더에 파일을 저장합니다."):
            return
        from .apply import apply_plan

        self._start("계획대로 실행", apply_plan)

    def on_extract(self) -> None:
        if not self._has_key():
            messagebox.showwarning("API 키", "이력 정보 추출에는 API 키가 필요합니다. 위 칸에 입력해 주세요.")
            return
        from .extract import extract_all

        self._start("이력 정보 추출", extract_all)

    # --- AI와 대화 ---
    def on_new_chat(self) -> None:
        if self.busy:
            return
        self.chat = None
        self._say("note", "\n── 새 대화를 시작합니다 ──")

    def on_send(self) -> None:
        text = self.ask.get("1.0", "end").strip()
        if not text or self.busy:
            return
        if not self._has_key():
            messagebox.showwarning("API 키", "AI와 대화하려면 API 키가 필요합니다. 위 칸에 입력해 주세요.")
            return
        key = tuple(v.get().strip() for v in self.vars.values())

        def say(tag: str, body: str) -> None:  # 화면 갱신은 화면 스레드가 한다
            self.log_queue.put(("say", tag, body))

        def work(cfg) -> None:
            from .api import ApiFailure, ApiStop
            from .chat import ChatSession

            if self.chat is None or self.chat_key != key:  # 폴더·키·모델이 바뀌면 새로 시작한다
                self.chat, self.chat_key = ChatSession(cfg), key
            try:
                answer = self.chat.send(text, lambda note: say("note", f"  · {note}"))
                say("ai", f"AI  {answer}")
            except (ApiFailure, ApiStop) as e:
                say("error", f"보내지 못했습니다: {e}")
            except Exception:
                say("error", "예기치 못한 오류입니다. 아래 내용을 그대로 전달해 주세요.\n" + traceback.format_exc())

        self.ask.delete("1.0", "end")
        self._say("me", f"나  {text}")
        self._start("AI와 대화", work, quiet=True)

    def on_open_plan(self) -> None:
        self._open(lambda cfg: cfg.plan_path, "계획서가 아직 없습니다. '2. 계획 만들기'를 먼저 실행하세요.")

    def on_open_output(self) -> None:
        self._open(lambda cfg: cfg.output, "결과 폴더가 아직 없습니다.")

    def _open(self, pick, missing: str) -> None:
        try:
            path = pick(self._config())
        except SystemExit as e:
            messagebox.showwarning("설정 확인", str(e))
            return
        if path.exists():
            open_path(path)
        else:
            messagebox.showinfo("안내", missing)


def main() -> None:
    if sys.platform == "win32":
        try:  # 고해상도 화면에서 글자가 흐려지지 않게
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()
