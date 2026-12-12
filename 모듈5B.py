import os
import sys
import re
import ctypes
from pathlib import Path

from PyQt6.QtCore import Qt, QEvent, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QFrame, QMessageBox
)

import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

# region 1. C 엔진 (CalcTechCProject.dll - 모듈 1B) 바인딩

ED_KEY_LEFT      = 1
ED_KEY_RIGHT     = 2
ED_KEY_UP        = 3
ED_KEY_DOWN      = 4
ED_KEY_BACKSPACE = 5
ED_KEY_DELETE = 6

ED_NODE_SQRT  = 4
ED_NODE_FRAC  = 5
ED_NODE_POW   = 6
ED_NODE_PAREN = 7


def load_calctech_dll() -> ctypes.CDLL:
    # 1. 현재 실행 중인 파이썬 파일(.py) 위치를 기준으로 레포지토리 루트 계산
    repo_root = Path(__file__).resolve().parent

    # 2. Visual Studio가 실제로 DLL을 뱉어내는 '단일 원본 폴더'만 지정
    dll_path = repo_root / "C-engine" / "x64" / "Debug" / "CalcTechCProject.dll"

    if not dll_path.exists():
        raise FileNotFoundError(f"VS 빌드 출력물을 찾을 수 없습니다: {dll_path}")

    # 3. Windows DLL 검색 경로에 해당 빌드 폴더를 직접 등록 (복붙 불필요)
    os.add_dll_directory(str(dll_path.parent))

    dll = ctypes.CDLL(str(dll_path))
    _bind_editor_signatures(dll)
    print("로드된 dll: ", Path)
    return dll

def _bind_editor_signatures(dll: ctypes.CDLL) -> None:
    dll.editor_create.argtypes = []
    dll.editor_create.restype = ctypes.c_void_p

    dll.editor_free.argtypes = [ctypes.c_void_p]
    dll.editor_free.restype = None

    dll.editor_insert_char.argtypes = [ctypes.c_void_p, ctypes.c_char]
    dll.editor_insert_char.restype = None

    dll.editor_insert_struct.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.editor_insert_struct.restype = None

    dll.editor_handle_key.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.editor_handle_key.restype = None

    dll.editor_insert_piecewise.argtypes = [ctypes.c_void_p, ctypes.c_int]
    dll.editor_insert_piecewise.restype = None

    dll.editor_to_latex.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    dll.editor_to_latex.restype = None

    dll.editor_to_plain_expr.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    dll.editor_to_plain_expr.restype = ctypes.c_int

    dll.editor_click_at.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
    dll.editor_click_at.restype = None

# endregion

# 2. 모듈 5B 독립형 WYSIWYG 수식 편집기 위젯
# ※WYSIWYG: What You See Is What You Get의 줄임말
# 추후 모듈 5A에 그대로 끼워 넣을 수 있도록 캡슐화
class FormulaEditorWidget(QWidget):
    # Enter로 수식이 확정되었을 때 모듈 1A·5A로 전달할 평문 수식 시그널
    formulaConfirmed = pyqtSignal(str)
    heightChanged = pyqtSignal(int)  # 분기 입력 시 높이 전달용
    tabPressed = pyqtSignal()
    visibilityToggled = pyqtSignal(bool)  
    analysisToggled = pyqtSignal(bool)  # 개별 함수 심화분석(특징점·점근선·도함수) 토글
    

    def __init__(self, dll: ctypes.CDLL, curve_color: str = "#2196f3", default_analysis: bool = True, parent=None):
        super().__init__(parent)
        self.dll = dll
        self.curve_color = curve_color
        self.is_curve_visible = True
        self.is_analysis_active = default_analysis
        self.ed_state = self.dll.editor_create()
        self.text_artist = None
        self.is_all_selected = False  # Ctrl+A 전체 선택 상태
        self.dark_mode = True

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.installEventFilter(self)

        self._init_ui()
        self.canvas.mpl_connect("button_press_event", self._on_canvas_click)
        self.refresh_preview()
        self.canvas_frame.setFixedHeight(74)

    def focusNextPrevChild(self, next_child: bool) -> bool:
        return False  # Qt 기본 Tab 포커스 이동 차단
    
    def get_clean_latex(self) -> str:
        raw = self.get_raw_latex()
        return raw.replace("|", "").replace("\\square", "{}")

    def get_plain_expr(self) -> str:
        if not self.ed_state:
            return ""
        raw = self.get_raw_latex().replace("|", "").replace("\\square", "").strip()
        if not raw:
            return ""
        out_buf = ctypes.create_string_buffer(1024)
        ok = self.dll.editor_to_plain_expr(self.ed_state, out_buf, len(out_buf))
        if not ok:
            raise ValueError("수식에 아직 채워지지 않은 빈칸(□)이 남아있습니다.")
        return out_buf.value.decode("utf-8", errors="replace")
    
    def _on_canvas_click(self, event):
        self.setFocus()
        self.is_all_selected = False
        if event.button != 1 or event.inaxes != self.ax or self.text_artist is None:
            self.refresh_preview()
            return

        renderer = self.canvas.get_renderer()
        bbox = self.text_artist.get_window_extent(renderer=renderer)
        if bbox.width <= 0 or bbox.height <= 0:
            self.refresh_preview()
            return

        nx = max(0.0, min(1.0, (event.x - bbox.x0) / bbox.width))
        mid_y = (bbox.y0 + bbox.y1) * 0.5
        ny = max(-1.0, min(1.0, (event.y - mid_y) / (bbox.height * 0.5)))

        self.dll.editor_click_at(self.ed_state, nx, ny)
        self.refresh_preview()
    
    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # (1) 상단 퀵 구조 삽입 버튼 바 + 계산 결과 배지
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)

        btn_reset = QPushButton("초기화 (Esc)")
        btn_reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_reset.clicked.connect(self.reset_editor)
        toolbar.addWidget(btn_reset)
        toolbar.addStretch()

        self._calc_symbolic = None
        self._calc_numeric = None
        self._show_symbolic = True

        self.btn_result = QPushButton("")
        self.btn_result.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_result.setVisible(False)
        self.btn_result.setToolTip("클릭하여 기호 복원값 / 소수 근삿값 전환")
        self.btn_result.setStyleSheet(
            "QPushButton { background-color: #1e293b; color: #38bdf8; border: 1px solid #0284c7; "
            "border-radius: 4px; padding: 3px 12px; font-family: Consolas; font-size: 13px; font-weight: bold; }"
            "QPushButton:hover { background-color: #0f172a; border-color: #7dd3fc; }"
        )
        self.btn_result.clicked.connect(self._toggle_result_format)
        toolbar.addWidget(self.btn_result)

        self.btn_analysis = QPushButton("분석")
        self.btn_analysis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_analysis.setToolTip("이 함수의 특징점·주기·점근선·도함수 분석 표시 전환")
        self.btn_analysis.clicked.connect(self._toggle_analysis)
        self._update_analysis_button_style()

        self.btn_vis = QPushButton("● 표시")
        self.btn_vis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_vis.setToolTip("캔버스에서 이 함수 그래프 표시/숨김 전환")
        self.btn_vis.clicked.connect(self._toggle_curve_visibility)
        self._update_vis_button_style()
        toolbar.addWidget(self.btn_vis)
        layout.addLayout(toolbar)

        self.btn_analysis = QPushButton("분석")
        self.btn_analysis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_analysis.setToolTip("이 함수의 특징점·주기·점근선·도함수 분석 표시 전환")
        self.btn_analysis.clicked.connect(self._toggle_analysis)
        self._update_analysis_button_style()
        toolbar.addWidget(self.btn_analysis)

        # (2) 실시간 2D LaTeX 조판 캔버스
        self.canvas_frame = QFrame()
        self.canvas_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.canvas_frame.setStyleSheet("background-color: #1e1e1e; border: 1px solid #3c3c3c; border-radius: 6px;")
        canvas_layout = QVBoxLayout(self.canvas_frame)
        canvas_layout.setContentsMargins(4, 4, 4, 4)

        self.fig = Figure(figsize=(7, 1.8), dpi=110)
        self.fig.patch.set_facecolor("#1e1e1e")
        self.ax = self.fig.add_subplot(111)
        self.ax.set_facecolor("#1e1e1e")
        self.ax.axis("off")

        self.canvas = FigureCanvas(self.fig)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        canvas_layout.addWidget(self.canvas)
        layout.addWidget(self.canvas_frame)

    def set_calc_result(self, symbolic_str: str | None, numeric_val: float | None):
        if symbolic_str is None and numeric_val is None:
            self.clear_calc_result()
            return
        self._calc_symbolic = symbolic_str
        self._calc_numeric = numeric_val
        self._show_symbolic = True
        self._update_result_badge()
        self.btn_result.setVisible(True)

    def clear_calc_result(self):
        self._calc_symbolic = None
        self._calc_numeric = None
        self.btn_result.setVisible(False)

    def _toggle_result_format(self):
        self._show_symbolic = not self._show_symbolic
        self._update_result_badge()

    def _update_result_badge(self):
        if self._show_symbolic and self._calc_symbolic:
            self.btn_result.setText(f"= {self._calc_symbolic}")
        elif self._calc_numeric is not None:
            self.btn_result.setText(f"= {self._calc_numeric:.10g}")

    def _toggle_analysis(self):
        self.is_analysis_active = not self.is_analysis_active
        self._update_analysis_button_style()
        self.analysisToggled.emit(self.is_analysis_active)

    def _update_analysis_button_style(self):
        if self.is_analysis_active:
            self.btn_analysis.setStyleSheet(
                f"QPushButton {{ background-color: #1e293b; color: {self.curve_color}; "
                f"border: 1px solid {self.curve_color}; border-radius: 4px; "
                f"padding: 3px 9px; font-size: 11px; font-weight: bold; }}"
                f"QPushButton:hover {{ background-color: #334155; }}"
            )
        else:
            self.btn_analysis.setStyleSheet(
                "QPushButton { background-color: #18181b; color: #6b7280; "
                "border: 1px solid #3f3f46; border-radius: 4px; "
                "padding: 3px 9px; font-size: 11px; }"
                "QPushButton:hover { background-color: #27272a; color: #9ca3af; }"
            )            
    
    def _toggle_curve_visibility(self):
        self.is_curve_visible = not self.is_curve_visible
        self._update_vis_button_style()
        self.visibilityToggled.emit(self.is_curve_visible)

    def _update_vis_button_style(self):
        if self.is_curve_visible:
            self.btn_vis.setText("● 표시")
            self.btn_vis.setStyleSheet(
                f"QPushButton {{ background-color: #1f2937; color: {self.curve_color}; "
                f"border: 1px solid {self.curve_color}; border-radius: 4px; "
                f"padding: 3px 9px; font-size: 11px; font-weight: bold; }}"
                f"QPushButton:hover {{ background-color: #374151; }}"
            )
        else:
            self.btn_vis.setText("○ 숨김")
            self.btn_vis.setStyleSheet(
                "QPushButton { background-color: #18181b; color: #6b7280; "
                "border: 1px solid #3f3f46; border-radius: 4px; "
                "padding: 3px 9px; font-size: 11px; }"
                "QPushButton:hover { background-color: #27272a; color: #9ca3af; }"
            )

    def reset_editor(self):
        if self.ed_state:
            self.dll.editor_free(self.ed_state)
        self.ed_state = self.dll.editor_create()
        self.refresh_preview()
        self.setFocus()
        self.clear_calc_result()

    def _insert_struct(self, node_type: int):
        self.dll.editor_insert_struct(self.ed_state, node_type)
        self.refresh_preview()
        self.setFocus()

    def get_raw_latex(self) -> str:
        buf = ctypes.create_string_buffer(2048)
        self.dll.editor_to_latex(self.ed_state, buf, len(buf))
        return buf.value.decode("utf-8", errors="replace")

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.refresh_preview()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.refresh_preview()

    def refresh_preview(self):
        raw_latex = self.get_raw_latex()
        if raw_latex.startswith("f(x) = "):
            raw_latex = raw_latex[7:]
        render_latex = raw_latex.replace("\\square", "[|]")
        if not render_latex.strip():
            render_latex = "[|]"
        if not self.hasFocus():
            render_latex = render_latex.replace("|", "")

        line_count = max(1, render_latex.count("\\\\") + 1)
        font_sz = 14 if line_count >= 3 else (16 if line_count == 2 else 20)

        self.ax.clear()
        self.ax.set_facecolor("#1e1e1e")
        self.ax.axis("off")

        try:
            self.text_artist = self.ax.text(
                0.03, 0.5, f"${render_latex}$",
                color="#ffffff", fontsize=font_sz,
                va="center", ha="left", transform=self.ax.transAxes
            )
            self.canvas.draw()
            renderer = self.canvas.get_renderer()
            bbox = self.text_artist.get_window_extent(renderer=renderer)

            # 실제 렌더링된 수식 픽셀 높이에 상하 여백(28px)을 더해 프레임 높이 결정
            if bbox.height > 0:
                target_canvas_h = max(74, min(220, int(bbox.height + 28)))
                if self.canvas_frame.height() != target_canvas_h:
                    self.canvas_frame.setFixedHeight(target_canvas_h)
                    self.heightChanged.emit(target_canvas_h + 48)
                    self.canvas.draw()

            if self.is_all_selected and bbox.width > 0 and bbox.height > 0:
                inv = self.ax.transAxes.inverted()
                ax_x0, ax_y0 = inv.transform((bbox.x0, bbox.y0))
                ax_x1, ax_y1 = inv.transform((bbox.x1, bbox.y1))
                self.ax.axvspan(
                    ax_x0, ax_x1,
                    ymin=max(0.0, ax_y0), ymax=min(1.0, ax_y1),
                    transform=self.ax.transAxes,
                    color="#264f78", alpha=0.55, zorder=0
                )
                self.canvas.draw()
        except Exception:
            self.text_artist = None
            self.ax.clear()
            self.ax.set_facecolor("#1e1e1e")
            self.ax.axis("off")
            self.ax.text(
                0.03, 0.5, raw_latex,
                color="#ffb86c", fontsize=14, family="Consolas",
                va="center", ha="left", transform=self.ax.transAxes,
                parse_math=False
            )
            self.canvas.draw_idle()
            self.text_artist = None
            # 괄호 닫힘 전 중간 입력 상태 등에서 mathtext 파싱이 일시 실패할 때의 안전 폴백
            self.ax.clear()
            self.ax.set_facecolor("#1e1e1e")
            self.ax.axis("off")
            self.ax.text(
                0.03, 0.5, raw_latex,
                color="#ffb86c", fontsize=14, family="Consolas",
                va="center", ha="left", transform=self.ax.transAxes,
                parse_math=False
            )
            self.canvas.draw_idle()
    # eventFilter: Qt가 Ctrl+A / Ctrl+C 단축키를 가로채지 못하도록 최우선 확보
    def eventFilter(self, obj, event):
        if obj is self and event.type() == QEvent.Type.ShortcutOverride:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                if event.key() in (Qt.Key.Key_A, Qt.Key.Key_C):
                    event.accept()
                    return True
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backspace, Qt.Key.Key_Delete,
                               Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
                event.accept()
                return True
        if obj is self and event.type() == QEvent.Type.KeyPress:
            self._handle_key_event(event)
            return True
        return super().eventFilter(obj, event)

    def _handle_key_event(self, event):
        key = event.key()
        mods = event.modifiers()

        # 0. Tab: f,g입력창 이동
        if key == Qt.Key.Key_Tab:
            self.tabPressed.emit()
            return

        # 1. Ctrl + A: 수식 전체 선택
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_A:
            self.is_all_selected = True
            self.refresh_preview()
            return

        # 2. Ctrl + C: 커서('|')를 제거한 순수 LaTeX 코드를 클립보드에 복사
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_C:
            clean_latex = self.get_clean_latex()
            QApplication.clipboard().setText(clean_latex)
            return

        # 3. 전체 선택 상태에서 Backspace/Delete -> 즉시 전체 초기화
        if self.is_all_selected and key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.is_all_selected = False
            self.reset_editor()
            return

        # 4. 전체 선택 상태에서 새 문자나 구조(F1~F4) 입력 -> 기존 수식 비우고 새로 입력
        if self.is_all_selected:
            is_char = bool(event.text() and len(event.text()) == 1 and 32 <= ord(event.text()) <= 126)
            if is_char:
                self.is_all_selected = False
                self.reset_editor()
            elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Tab):
                # 방향키를 누르면 전체 선택만 해제하고 커서 이동 진행
                self.is_all_selected = False

        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            out_buf = ctypes.create_string_buffer(1024)
            ok = self.dll.editor_to_plain_expr(self.ed_state, out_buf, len(out_buf))
            if ok:
                plain_expr = out_buf.value.decode("utf-8", errors="replace")
                self.formulaConfirmed.emit(plain_expr)
            else:
                QMessageBox.warning(self, "빈칸 경고", "아직 채워지지 않은 빈칸(□)이 남아있습니다!")
            return

        if key == Qt.Key.Key_Escape:
            self.reset_editor()
            return
        if key == Qt.Key.Key_Backspace:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_BACKSPACE)
        elif key == Qt.Key.Key_Left:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_LEFT)
        elif key == Qt.Key.Key_Right or key == Qt.Key.Key_Tab:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_RIGHT)
        elif key == Qt.Key.Key_Up:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_UP)
        elif key == Qt.Key.Key_Down:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_DOWN)
        else:
            text = event.text()
            if text and len(text) == 1 and 32 <= ord(text) <= 126:
                self.dll.editor_insert_char(self.ed_state, text.encode("ascii"))

        self.refresh_preview()

    def closeEvent(self, event):
        if self.ed_state:
            self.dll.editor_free(self.ed_state)
            self.ed_state = None
        super().closeEvent(event)

# 3. 단독 실행 테스트 윈도우
class Module5BSandboxWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CalcTech 모듈 5B - WYSIWYG 수식 편집기 단독 검증")
        self.resize(820, 380)
        self.dark_mode = True
        dll = load_calctech_dll()

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        guide = QLabel(
            "▶ 캔버스 영역을 클릭한 뒤 수식을 입력하세요.\n"
            "   • 자동 치환 테스트: pi, alpha, theta, inf / frac, sqrt, nthroot, abs, inv, logbase, indef_int, diff, lim, sum, int\n"
            "   • 조작키: F1(분수) | F2(거듭제곱) | F3(루트) | F4(괄호) | 방향키 & Tab(슬롯 이동) | Enter(1A 전달용 평문 변환)"
        )
        guide.setStyleSheet("color: #333333; font-size: 12px;")
        layout.addWidget(guide)

        self.editor = FormulaEditorWidget(dll)
        layout.addWidget(self.editor)

        # 모듈 1A로 넘어갈 최종 평문(plain_expr)과 생 LaTeX 확인용 출력창
        self.raw_latex_box = QLineEdit()
        self.raw_latex_box.setReadOnly(True)
        self.raw_latex_box.setPlaceholderText("실시간 생성 LaTeX 문자열이 여기에 표시됩니다.")
        layout.addWidget(self.raw_latex_box)

        self.plain_expr_box = QLineEdit()
        self.plain_expr_box.setReadOnly(True)
        self.plain_expr_box.setPlaceholderText("Enter 키를 누르면 모듈 1A로 전달될 plain_expr 결과가 여기에 출력됩니다.")
        self.plain_expr_box.setStyleSheet("font-weight: bold; color: #0b5394; background-color: #eef6ff;")
        layout.addWidget(self.plain_expr_box)

        # 키 입력 때마다 상단 raw_latex_box도 같이 갱신되도록 훅 연결
        orig_refresh = self.editor.refresh_preview
        def wrapped_refresh():
            orig_refresh()
            self.raw_latex_box.setText(f"[LaTeX] {self.editor.get_raw_latex()}")
        self.editor.refresh_preview = wrapped_refresh
        self.editor.refresh_preview()

        self.editor.formulaConfirmed.connect(
            lambda expr: self.plain_expr_box.setText(f"[모듈 1A 전달 확정 수식]  {expr}")
        )
        self.editor.setFocus()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = Module5BSandboxWindow()
    win.show()
    sys.exit(app.exec())