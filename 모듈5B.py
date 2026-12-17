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
from PyQt6.QtGui import QFont
from matplotlib.path import Path as MplPath
from matplotlib.patches import PathPatch
from matplotlib.transforms import Bbox
import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

# 1. C 엔진 (CalcTechCProject.dll - 모듈 1B) 바인딩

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


def load_calctech_dll():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(base_dir, "CalcTechCProject.dll"),                                    # 1순위: 모듈5A/5B와 같은 폴더 (제출용)
        os.path.join(base_dir, "C-engine", "x64", "Debug", "CalcTechCProject.dll"),        # 2순위: VS Debug 빌드 출력물
        os.path.join(base_dir, "C-engine", "x64", "Release", "CalcTechCProject.dll"),      # 3순위: VS Release 빌드 출력물
    ]
    dll_path = next((p for p in candidates if os.path.exists(p)), None)
    if dll_path is None:
        raise FileNotFoundError(
            "CalcTechCProject.dll을 찾을 수 없습니다. 확인한 경로:\n" + "\n".join(candidates)
        )
    dll = ctypes.CDLL(dll_path)
    _bind_editor_signatures(dll)  # ← 이 한 줄이 핵심! (64비트 포인터 타입 바인딩)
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

# 2. 모듈 5B 독립형 WYSIWYG 수식 편집기 위젯
# ※WYSIWYG: What You See Is What You Get의 줄임말
# 추후 모듈 5A에 그대로 끼워 넣을 수 있도록 캡슐화
class FormulaEditorWidget(QWidget):
    # Enter로 수식이 확정되었을 때 모듈 1A·5A로 전달할 평문 수식 시그널
    formulaConfirmed = pyqtSignal(str)
    heightChanged = pyqtSignal(int)
    tabPressed = pyqtSignal()
    visibilityToggled = pyqtSignal(bool)
    analysisToggled = pyqtSignal(bool)
    textChanged = pyqtSignal()      
    escapePressed = pyqtSignal()    
    incompleteSlot = pyqtSignal(str)

    def __init__(self, dll: ctypes.CDLL, curve_color: str = "#2196f3", 
    default_analysis: bool = True, show_toolbar: bool = True, read_only: bool = False, parent=None):
        super().__init__(parent)
        self.dll = dll
        self.curve_color = curve_color
        self.is_curve_visible = True
        self.is_analysis_active = default_analysis
        self.show_toolbar = show_toolbar
        self.ed_state = self.dll.editor_create()
        self.text_artist = None
        self.is_all_selected = False
        self.dark_mode = True
        self._override_latex: str | None = None
        self._desired_h = 110 if show_toolbar else 74
        self._has_warning = False

        from PyQt6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.installEventFilter(self)
        self.read_only = read_only

        self._init_ui()
        self.canvas.mpl_connect("button_press_event", self._on_canvas_click)
        self._apply_canvas_height(74, emit_signal=False)
        self.refresh_preview()

    def desired_height(self) -> int:
        return self._desired_h

    def _apply_canvas_height(self, canvas_h: int, emit_signal: bool = True):
        canvas_h = max(74, min(240, int(canvas_h)))
        toolbar_h = 34 if self.show_toolbar else 0
        total_h = canvas_h + toolbar_h

        if self.canvas_frame.height() != canvas_h or self._desired_h != total_h:
            self.canvas_frame.setFixedHeight(canvas_h)
            self._desired_h = total_h
            self.setFixedHeight(total_h)
            self.updateGeometry()
            if emit_signal:
                self.heightChanged.emit(total_h)

    def focusNextPrevChild(self, next_child: bool) -> bool:
        return False  # Qt 기본 Tab 포커스 이동 차단
    
    def get_clean_latex(self) -> str:
        raw = self.get_raw_latex()
        return raw.replace("|", "").replace("\\square", "{}")

    def set_warning(self, active: bool):
        active = bool(active)
        if self._has_warning == active:
            return
        self._has_warning = active
        if active:
            self.canvas_frame.setStyleSheet(
                "background-color: #1e1e1e; border: 2px solid #f59e0b; border-radius: 6px;"
            )
        else:
            self.canvas_frame.setStyleSheet(
                "background-color: #1e1e1e; border: 1px solid #3c3c3c; border-radius: 6px;"
            )

    def has_content(self) -> bool:
        """빈칸(□) 유무와 무관하게 입력된 내용이 있는지 안전하게 판별"""
        return bool(self._strip_cursor_only(self.get_raw_latex()).strip())

    def try_get_plain_expr(self) -> tuple[bool, str]:
        """ValueError를 던지지 않고 (성공여부, 평문 수식 또는 경고문구) 반환"""
        if not self.ed_state:
            return True, ""
        # \left|, \right| 절댓값 기호가 지워지지 않도록 _strip_cursor_only 사용
        raw = self._strip_cursor_only(self.get_raw_latex()).replace("\\square", "").strip()
        if not raw:
            return True, ""
        out_buf = ctypes.create_string_buffer(1024)
        ok = self.dll.editor_to_plain_expr(self.ed_state, out_buf, len(out_buf))
        if not ok:
            return False, "수식에 아직 채워지지 않은 빈칸(□)이 남아있습니다."
        plain = (
            out_buf.value.decode("utf-8", errors="replace")
            .replace("restrict(", "Restrict(")
            .replace("piecewise(", "Piecewise(")
        )
        return True, plain

    def get_plain_expr(self) -> str:
        ok, res = self.try_get_plain_expr()
        if not ok:
            raise ValueError(res)
        return res
    
    def _on_canvas_click(self, event):
        if self.read_only:
            return
        if self._override_latex is not None:
            self._override_latex = None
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
        layout.setSpacing(6)

        self.toolbar_widget = QWidget()
        toolbar = QHBoxLayout(self.toolbar_widget)
        toolbar.setContentsMargins(0, 0, 0, 0)

        self.btn_reset = QPushButton("초기화 (Esc)")
        self.btn_reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_reset.clicked.connect(self.reset_editor)
        toolbar.addWidget(self.btn_reset)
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

        self.btn_vis = QPushButton("● 표시")
        self.btn_vis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_vis.setToolTip("캔버스에서 이 함수 그래프 표시/숨김 전환")
        self.btn_vis.clicked.connect(self._toggle_curve_visibility)
        self._update_vis_button_style()
        toolbar.addWidget(self.btn_vis)

        self.btn_analysis = QPushButton("분석")
        self.btn_analysis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_analysis.setToolTip("이 함수의 특징점·주기·점근선·도함수 분석 표시 전환")
        self.btn_analysis.clicked.connect(self._toggle_analysis)
        self._update_analysis_button_style()
        toolbar.addWidget(self.btn_analysis)

        self.toolbar_widget.setVisible(self.show_toolbar)
        layout.addWidget(self.toolbar_widget)

        self.canvas_frame = QFrame()
        self.canvas_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.canvas_frame.setStyleSheet("background-color: #1e1e1e; border: 1px solid #3c3c3c; border-radius: 6px;")
        canvas_layout = QVBoxLayout(self.canvas_frame)
        canvas_layout.setContentsMargins(4, 4, 4, 4)

        self.fig = Figure(figsize=(6, 0.7), dpi=110)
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
        self._override_latex = None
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
        if self._override_latex is not None:
            return self._override_latex
        buf = ctypes.create_string_buffer(2048)
        self.dll.editor_to_latex(self.ed_state, buf, len(buf))
        return buf.value.decode("utf-8", errors="replace")

    def set_latex(self, latex_str: str):
        latex_str = latex_str.replace(r"\;", r"\quad ")
        latex_str = latex_str.replace("<=", r"\le ").replace(">=", r"\ge ")
        self._override_latex = latex_str
        self.refresh_preview()

    def remove_mension_brackets(self, keyword_set: set[str] | dict) -> bool:
        """_override_latex를 건드리지 않고 C 편집기(ed_state)에서 [키워드]만 직접 제거."""
        if not self.ed_state or self.read_only:
            return False
        self._override_latex = None

        kw_pat = re.compile(
            r"(?:\\ |\s)*(?:\\left)?\[\s*\\?([a-zA-Z0-9_=+\-κ()]+)(?::(\d+))?\s*(?:\\right)?\]+"
        )

        def _strip_cursor(tex: str) -> tuple[str, int]:
            safe = tex.replace(r"\left|", "@@LA@@").replace(r"\right|", "@@RA@@")
            pos = safe.find("|")
            no_cur = safe.replace("|", "")
            restored = no_cur.replace("@@LA@@", r"\left|").replace("@@RA@@", r"\right|")
            if pos != -1:
                prefix_restored = safe[:pos].replace("@@LA@@", r"\left|").replace("@@RA@@", r"\right|")
                cur_idx = len(prefix_restored)
            else:
                cur_idx = -1
            return restored, cur_idx

        def _norm(tex: str) -> str:
            return re.sub(r"(\\ |\s)+", "", tex)

        def _cursor_at_target_end(tex: str) -> bool:
            c_tex, c_idx = _strip_cursor(tex)
            if c_idx == -1:
                return False
            return any(
                m.group(1).lower().strip() in keyword_set and m.end() == c_idx
                for m in kw_pat.finditer(c_tex)
            )

        removed_any = False
        for _ in range(5):
            raw0 = self.get_raw_latex()
            clean0, _ = _strip_cursor(raw0)

            target_match = next(
                (m for m in kw_pat.finditer(clean0) if m.group(1).lower().strip() in keyword_set),
                None,
            )
            if target_match is None:
                break

            expected_clean = (clean0[:target_match.start()] + clean0[target_match.end():]).strip()
            expected_norm = _norm(expected_clean)
            if not expected_norm:
                self.reset_editor()
                removed_any = True
                break

            found = _cursor_at_target_end(raw0)
            if not found:
                prev = raw0
                for _ in range(512):
                    self.dll.editor_handle_key(self.ed_state, ED_KEY_RIGHT)
                    cur = self.get_raw_latex()
                    if _cursor_at_target_end(cur):
                        found = True
                        break
                    if cur == prev:
                        break
                    prev = cur

            if not found:
                prev = self.get_raw_latex()
                for _ in range(512):
                    self.dll.editor_handle_key(self.ed_state, ED_KEY_LEFT)
                    cur = self.get_raw_latex()
                    if _cursor_at_target_end(cur):
                        found = True
                        break
                    if cur == prev:
                        break
                    prev = cur

            if not found:
                break

            max_bs = len(target_match.group(0)) + 6
            prev = self.get_raw_latex()
            deleted_ok = False
            for _ in range(max_bs):
                self.dll.editor_handle_key(self.ed_state, ED_KEY_BACKSPACE)
                cur = self.get_raw_latex()
                cur_clean, _ = _strip_cursor(cur)
                if _norm(cur_clean) == expected_norm:
                    deleted_ok = True
                    removed_any = True
                    break
                if cur == prev:
                    break
                prev = cur

            if not deleted_ok:
                break

        self.is_all_selected = False
        self.refresh_preview()
        return removed_any
    
    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self._override_latex is not None and not self.read_only: self._override_latex = None
        self.refresh_preview()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.refresh_preview()

    @staticmethod
    def _sanitize_mathtext_line(expr: str) -> str:
        """단일 행 수식을 Matplotlib mathtext 호환 문법으로 안전하게 정규화"""
    
        # 1. Matplotlib 미지원 공백 명령어(\;, \:, \quad 등) 및 부등호 치환
        # 2. Matplotlib 지원 공백 명령어(\;, \,) 유지 및 부등호 치환
        s = (
            expr.replace(r"\left|", "@@LEFT_ABS@@")
            .replace(r"\right|", "@@RIGHT_ABS@@")
            .replace("[|]", "@@CURSOR_SLOT@@")
            .replace("[]", "@@EMPTY_SLOT@@")
            .replace("|", "@@CURSOR@@")
            .replace("@@LEFT_ABS@@", r"\left|")
            .replace("@@RIGHT_ABS@@", r"\right|")
        )
        s = re.sub(r"<\s*=", r"\\leq ", s)
        s = re.sub(r">\s*=", r"\\geq ", s)
        s = re.sub(r"!\s*=", r"\\neq ", s)
        s = re.sub(
            r"\\(?:text|operatorname)\{([^{}]*)\}",
            lambda m: r"\mathrm{" + m.group(1).replace(" ", r"\ ") + "}",
            s,
        )
        # 빈 위/아래첨자(^{}, _{}) 제거
        s = re.sub(r"([\^_])\{\s*\}", "", s)

        # 2. 커서를 Matplotlib 지원 토큰(\mathrm{|})으로 복원
        s = (
            s.replace("@@CURSOR_SLOT@@", r"[\,\mathrm{|}\,]")
            .replace("@@EMPTY_SLOT@@", r"[\;\;]")
            .replace("@@CURSOR@@", r"{\mathrm{|}}")
        )

        # 3. 미완성 부등호/연산자 뒤에 바로 \right)나 끝이 오면 빈 상자({}) 보충
        s = re.sub(
            r"(\\le|\\ge|\\neq|<|>|=|\+|-)\s*(?=\\right\)|$)",
            r"\1 {}",
            s,
        )
        return s.strip()
    
    @staticmethod
    def _extract_substack(latex_str: str):
        """\\left\\{ \\substack{ row1 \\\\ row2 ... } \\right. 구조 분리"""
        target = r"\substack{"
        start = latex_str.find(target)
        if start == -1:
            return None

        pos = start + len(target)
        depth = 1
        i = pos
        while i < len(latex_str) and depth > 0:
            if latex_str[i] == "{" and (i == 0 or latex_str[i - 1] != "\\"):
                depth += 1
            elif latex_str[i] == "}" and (i == 0 or latex_str[i - 1] != "\\"):
                depth -= 1
            i += 1

        if depth != 0:
            return None

        prefix = re.sub(r"\\left\\\{\s*$", "", latex_str[:start]).strip()
        suffix = re.sub(r"^\s*\\right\.", "", latex_str[i:]).strip()
        inner = latex_str[pos : i - 1].strip()

        # 중괄호 깊이 0인 위치의 '\\' 기준으로만 행 분리
        rows = []
        buf = []
        d = 0
        k = 0
        while k < len(inner):
            ch = inner[k]
            if ch == "{" and (k == 0 or inner[k - 1] != "\\"):
                d += 1
                buf.append(ch)
                k += 1
            elif ch == "}" and (k == 0 or inner[k - 1] != "\\"):
                d -= 1
                buf.append(ch)
                k += 1
            elif d == 0 and inner[k : k + 2] == r"\\":
                rows.append("".join(buf).strip())
                buf = []
                k += 2
            else:
                buf.append(ch)
                k += 1
        rows.append("".join(buf).strip())

        return prefix, [r if r else "[]" for r in rows], suffix

    def _draw_curly_brace(self, x: float, y_bot: float, y_top: float, width: float):
        """다단 분기용 벡터 왼쪽 중괄호({)를 Axes 좌표계에 직접 렌더링"""
        h = y_top - y_bot
        y_mid = (y_bot + y_top) * 0.5
        stem_x = x + 0.48 * width

        verts = [
            (x + width, y_top),
            (x + 0.45 * width, y_top),
            (stem_x, y_top - 0.05 * h),
            (stem_x, y_top - 0.15 * h),
            (stem_x, y_mid + 0.10 * h),
            (stem_x, y_mid + 0.04 * h),
            (x + 0.25 * width, y_mid + 0.01 * h),
            (x, y_mid),
            (x + 0.25 * width, y_mid - 0.01 * h),
            (stem_x, y_mid - 0.04 * h),
            (stem_x, y_mid - 0.10 * h),
            (stem_x, y_bot + 0.15 * h),
            (stem_x, y_bot + 0.05 * h),
            (x + 0.45 * width, y_bot),
            (x + width, y_bot),
        ]
        codes = [
            MplPath.MOVETO,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.LINETO,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.LINETO,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
        ]
        patch = PathPatch(
            MplPath(verts, codes),
            facecolor="none",
            edgecolor="#ffffff",
            linewidth=1.6,
            capstyle="round",
            transform=self.ax.transAxes,
        )
        self.ax.add_patch(patch)

    @staticmethod
    def _strip_cursor_only(latex: str) -> str:
        # \left|, \right|는 보호하고 커서용 |만 제거
        return (
            latex.replace(r"\left|", "@@LEFT_ABS@@")
            .replace(r"\right|", "@@RIGHT_ABS@@")
            .replace("|", "")
            .replace("@@LEFT_ABS@@", r"\left|")
            .replace("@@RIGHT_ABS@@", r"\right|")
        )
    
    def refresh_preview(self):
        raw_latex = self.get_raw_latex().strip()
        if raw_latex.startswith("f(x) = "):
            raw_latex = raw_latex[7:]

        is_editing = self.hasFocus() and (self._override_latex is None)
        base_latex = raw_latex if is_editing else self._strip_cursor_only(raw_latex)
        if not base_latex.strip():
            base_latex = "|" if is_editing else "[]"

        self.ax.clear()
        self.ax.set_facecolor("#1e1e1e")
        self.ax.axis("off")

        extracted = self._extract_substack(base_latex)

        # ── 분기 A: 2단 이상 분기함수(\substack) -> 행별 개별 1줄 렌더링 + 벡터 중괄호 ──
        if extracted is not None:
            prefix, rows, suffix = extracted
            n = max(1, len(rows))
            font_sz = 15 if n >= 3 else 17

            target_canvas_h = max(82, min(240, n * 30 + 26))
            self._apply_canvas_height(target_canvas_h)

            self.ax.clear()
            self.ax.set_facecolor("#1e1e1e")
            self.ax.axis("off")

            self.canvas.draw()
            renderer = self.canvas.get_renderer()
            inv = self.ax.transAxes.inverted()
            bboxes = []

            cur_x = 0.03
            if prefix:
                p_clean = self._sanitize_mathtext_line(prefix)
                try:
                    p_artist = self.ax.text(
                        cur_x, 0.5, f"${p_clean}$",
                        color="#ffffff", fontsize=font_sz,
                        va="center", ha="left", transform=self.ax.transAxes
                    )
                    self.canvas.draw()
                    p_box = p_artist.get_window_extent(renderer=renderer)
                    bboxes.append(p_box)
                    cur_x = inv.transform((p_box.x1, p_box.y0))[0] + 0.012
                except Exception:
                    pass

            fig_w_px = max(300, self.canvas.width())
            brace_w = min(0.024, max(0.011, 11.0 / fig_w_px))
            y_bot, y_top = 0.14, 0.86
            self._draw_curly_brace(cur_x, y_bot, y_top, brace_w)

            row_x = cur_x + brace_w + 0.014
            step = (y_top - y_bot) / n
            last_artist = None
            max_row_x1 = row_x

            for idx, r_raw in enumerate(rows):
                y_pos = y_top - step * (idx + 0.5)
                r_clean = self._sanitize_mathtext_line(r_raw)
                drawn_row = False
                for cand in (r_clean, r_clean.replace(r"\mathrm{|}", r"\,")):
                    try:
                        t_art = self.ax.text(
                            row_x, y_pos, f"${cand}$",
                            color="#ffffff", fontsize=font_sz,
                            va="center", ha="left", transform=self.ax.transAxes
                        )
                        self.canvas.draw()
                        r_box = t_art.get_window_extent(renderer=renderer)
                        bboxes.append(r_box)
                        max_row_x1 = max(max_row_x1, inv.transform((r_box.x1, r_box.y0))[0])
                        last_artist = t_art
                        drawn_row = True
                        break
                    except Exception:
                        t_art.remove()
                if not drawn_row:
                    t_fb = self.ax.text(
                        row_x, y_pos, r_raw.replace("|", "").replace("[]", "[  ]"),
                        color="#e5e7eb", fontsize=font_sz - 2, family=["Consolas", "DejaVu Sans Mono", "Malgun Gothic"],
                        va="center", ha="left", transform=self.ax.transAxes,
                        parse_math=False
                    )
                    self.canvas.draw()
                    fb_box = t_fb.get_window_extent(renderer=renderer)
                    bboxes.append(fb_box)
                    max_row_x1 = max(max_row_x1, inv.transform((fb_box.x1, fb_box.y0))[0])
                    last_artist = t_fb

            if suffix:
                s_clean = self._sanitize_mathtext_line(suffix)
                for cand in (s_clean, s_clean.replace(r"{\mathrm{|}}", r"\,")):
                    if not cand.strip():
                        continue
                    try:
                        s_art = self.ax.text(
                            max_row_x1 + 0.012, 0.5, f"${cand}$",
                            color="#ffffff", fontsize=font_sz,
                            va="center", ha="left", transform=self.ax.transAxes
                        )
                        self.canvas.draw()
                        bboxes.append(s_art.get_window_extent(renderer=renderer))
                        last_artist = s_art
                        break
                    except Exception:
                        s_art.remove()

            self.text_artist = last_artist
            if self.is_all_selected and bboxes:
                u = Bbox.union(bboxes)
                ax_x0, ax_y0 = inv.transform((u.x0, u.y0))
                ax_x1, ax_y1 = inv.transform((u.x1, u.y1))
                self.ax.axvspan(
                    ax_x0, ax_x1,
                    ymin=max(0.0, ax_y0), ymax=min(1.0, ax_y1),
                    transform=self.ax.transAxes,
                    color="#264f78", alpha=0.55, zorder=0
                )
            self.canvas.draw_idle()
            return
        
        # ── 분기 B: 일반 수식 및 1단 분기 -> 기존 단일 mathtext 렌더링 ──
        s = self._sanitize_mathtext_line(base_latex)
        drawn = False
        for cand in (s, s.replace(r"{\mathrm{|}}", r"\,")):
            if not cand.strip():
                continue
            try:
                self.text_artist = self.ax.text(
                    0.03, 0.5, f"${cand}$",
                    color="#ffffff", fontsize=20,
                    va="center", ha="left", transform=self.ax.transAxes
                )
                self.canvas.draw()
                drawn = True
                break
            except Exception:
                self.ax.clear()
                self.ax.set_facecolor("#1e1e1e")
                self.ax.axis("off")

        if drawn and self.text_artist is not None:
            renderer = self.canvas.get_renderer()
            bbox = self.text_artist.get_window_extent(renderer=renderer)
            if bbox.height > 0:
                target_canvas_h = max(74, min(220, int(bbox.height + 28)))
                self._apply_canvas_height(target_canvas_h)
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
        else:
            self._apply_canvas_height(74)
            self.text_artist = None
            readable = (
                self._strip_cursor_only(raw_latex)
                .replace("[]", "[  ]")
                .replace(r"\left\{", "{")
                .replace(r"\right.", "")
                .replace("\\\\", "  |  ")
                .replace(r"\leq", "≤").replace(r"\le", "≤")
                .replace(r"\geq", "≥").replace(r"\ge", "≥")
                .replace(r"\neq", "≠")
                .replace(r"\quad", "  ")
            )
            self.ax.text(
                0.03, 0.5, readable,
                color="#e5e7eb", fontsize=14, family=["Consolas", "DejaVu Sans Mono", "Malgun Gothic"],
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
        if self.read_only:
            return
        if self._override_latex is not None:
            self._override_latex = None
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
            ok, res = self.try_get_plain_expr()
            if ok:
                self.set_warning(False)
                self.formulaConfirmed.emit(res)
            else:
                self.set_warning(True)
                self.incompleteSlot.emit(res)   # QMessageBox 제거, 커서/포커스 유지
            return
        
        if key == Qt.Key.Key_Escape:
            self.escapePressed.emit()
            return

        if key == Qt.Key.Key_Backspace:
            self.set_warning(False)
            self.dll.editor_handle_key(self.ed_state, ED_KEY_BACKSPACE)
        elif key == Qt.Key.Key_Delete:
            self.set_warning(False)
            self.dll.editor_handle_key(self.ed_state, ED_KEY_DELETE)
        elif key == Qt.Key.Key_Left:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_LEFT)
        elif key == Qt.Key.Key_Right:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_RIGHT)
        elif key == Qt.Key.Key_Up:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_UP)
        elif key == Qt.Key.Key_Down:
            self.dll.editor_handle_key(self.ed_state, ED_KEY_DOWN)
        else:
            text = event.text()
            if text and len(text) == 1 and 32 <= ord(text) <= 126:
                self.set_warning(False)
                self.dll.editor_insert_char(self.ed_state, text.encode("ascii"))

        self.refresh_preview()
        self.textChanged.emit()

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

        mono = QFont()
        mono.setFamilies(["Consolas", "DejaVu Sans Mono", "Malgun Gothic"])
        mono.setPointSize(9)
        self.raw_latex_box.setFont(mono)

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
