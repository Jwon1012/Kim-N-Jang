import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
import math
import os
import platform
import sys
import numpy as np
from pathlib import Path
import ctypes
import platform
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,)
try:
    import sympy as sp
    HAS_SYMPY = True
except ImportError:
    HAS_SYMPY = False
# ==============================================================================
# 0. 레포지토리 내의 C DLL 파일 로드
# ==============================================================================
def load_calctech_dll() -> ctypes.CDLL:
    if platform.system() != "Windows":
        raise OSError("CalcTechCProject.dll은 Windows 환경에서만 실행할 수 있습니다.")

    repo_root = Path(__file__).resolve().parent

    # 1순위: 로컬에서 직접 수정 후 새로 빌드한 DLL이 있다면 우선 사용 (개발자용)
    # 2순위: Git으로 배포된 루트 폴더의 CalcTechCProject.dll 사용 (팀원용)
    search_candidates = [
        repo_root / "CalcTech_C_Project_DLL" / "x64" / "Release" / "CalcTechCProject.dll",
        repo_root / "CalcTech_C_Project_DLL" / "x64" / "Debug" / "CalcTechCProject.dll",
        repo_root / "CalcTech_C_Project_DLL" / "Release" / "CalcTechCProject.dll",
        repo_root / "CalcTech_C_Project_DLL" / "Debug" / "CalcTechCProject.dll",
        repo_root / "CalcTechCProject.dll",
    ]

    for dll_path in search_candidates:
        if dll_path.is_file():
            print(f"[CalcTech] 엔진 로드 완료: {dll_path}")
            return ctypes.CDLL(str(dll_path), winmode=0)

    # 예외 폴더 구조 대비 전체 재귀 탐색
    found = next(repo_root.rglob("CalcTechCProject.dll"), None)
    if found:
        print(f"[CalcTech] 자동 탐색으로 엔진 로드 완료: {found}")
        return ctypes.CDLL(str(found), winmode=0)

    raise FileNotFoundError(
        f"[CalcTech] 'CalcTechCProject.dll'을 찾을 수 없습니다.\n"
        f"Git 저장소 최상위 폴더({repo_root})에 CalcTechCProject.dll 파일이 있는지 확인하세요."
    )

# ==============================================================================
# 1. C 구조체 및 열거형 매핑 ("CalcTech공용두꺼비집.h" 기준)
# ==============================================================================
class ASTNode(Structure):
    pass
class ScaleOption(Structure):
    _fields_ = [
        ("scale_target", c_int), 
        ("x_unit_mode", c_int),
        ("include_origin_y", c_int), 
        ("target_ticks", c_int),
    ]
class AScale(Structure):
    _fields_ = [
        ("x_min", c_double),
        ("x_max", c_double),
        ("y_min", c_double),
        ("y_max", c_double),
        ("x_tick_step", c_double),
        ("y_tick_step", c_double),
        ("resolved_pi_x", c_int),
        ("is_1to1_locked", c_int),
    ]
class GraphKeyPoint(Structure):
    _fields_ = [
        ("x", c_double),              # 1번째: x 좌표
        ("y", c_double),              # 2번째: y 좌표
        ("type", c_int),              # 3번째: 특징점 종류 (0~6)
        ("source_func", c_int),       # 4번째: 소속 함수 (0: f, 1: g)
        ("label", c_char * 64),       # 5번째: 라벨 문자열
    ]
class GAsymp(Structure):
    _fields_ = [
        ("type", c_int),
        ("value", c_double),
        ("direction", c_int),
        ("is_confirmed", c_bool),
        ("final_residual", c_double),
        ("equation", c_char * 96),
    ]
KP_TYPE_STYLES = {
    0: ("X절편", "#2ca02c", "circle"),
    1: ("Y절편", "#9467bd", "square"),
    2: ("극대", "#d62728", "triangle_up"),
    3: ("극소", "#1f77b4", "triangle_down"),
    4: ("변곡점", "#ff7f0e", "diamond"),
    5: ("교점", "#e377c2", "star"),
    6: ("특이점(Hole)", "#7f7f7f", "hole"),
}
# ==============================================================================
# 2. C 모듈(모듈 I ~ IV) 자동 컴파일 및 ctypes 바인딩 로더
# ==============================================================================
class CalcTechEngine:
    def __init__(self):
        # 0번 항목에 추가한 DLL 로더 함수 호출
        self.lib = load_calctech_dll()
        self._bind_functions()

    def _bind_functions(self):
        self.lib.calctech_parse_formula.argtypes = [c_char_p]
        self.lib.calctech_parse_formula.restype = POINTER(ASTNode)

        self.lib.ast_to_latex.argtypes = [POINTER(ASTNode), c_char_p, ctypes.c_size_t]
        self.lib.ast_to_latex.restype = None

        self.lib.free_ast.argtypes = [POINTER(ASTNode)]
        self.lib.free_ast.restype = None

        self.lib.eval_ast.argtypes = [POINTER(ASTNode), c_double]
        self.lib.eval_ast.restype = c_double

        self.lib.num_integrate.argtypes = [POINTER(ASTNode), c_double, c_double, c_int]
        self.lib.num_integrate.restype = c_double

        self.lib.sample_calculus_arrays.argtypes = [
            POINTER(ASTNode),
            c_double,
            c_double,
            c_int,
            POINTER(c_double),
            POINTER(c_double),
            POINTER(c_double),
            POINTER(c_double),
            POINTER(c_double),
        ]
        self.lib.sample_calculus_arrays.restype = None

        self.lib.compute_dynamic_axis_scale.argtypes = [
            POINTER(ASTNode),
            POINTER(ASTNode),
            c_double,
            c_double,
            POINTER(c_double),
            POINTER(c_double),
            c_int,
            POINTER(ScaleOption),
        ]
        self.lib.compute_dynamic_axis_scale.restype = AScale

        self.lib.extract_graph_keypoints.argtypes = [
            POINTER(ASTNode),
            POINTER(ASTNode),
            c_double,
            c_double,
            POINTER(GraphKeyPoint),
            c_int,
        ]
        self.lib.extract_graph_keypoints.restype = c_int

        self.lib.detect_function_period.argtypes = [
            POINTER(ASTNode),
            c_double,
            c_char_p,
            ctypes.c_size_t,
        ]
        self.lib.detect_function_period.restype = c_double

        self.lib.calctech_analyze_asymptotes.argtypes = [
            POINTER(ASTNode),
            c_double,
            c_double,
            c_int,
            POINTER(c_double),
            c_int,
            POINTER(c_char_p),
            POINTER(c_int),
            c_int,
            POINTER(GAsymp),
            c_int,
        ]
        self.lib.calctech_analyze_asymptotes.restype = c_int

    def _extract_symbolic_asymptote_candidates(self, expr_str):
        vert_xs, nonvert_exprs, nonvert_types = [], [], []
        if not HAS_SYMPY:
            return vert_xs, nonvert_exprs, nonvert_types

        try:
            x = sp.Symbol("x", real=True)
            sym_expr = sp.sympify(expr_str.replace("^", "**"))
            num, den = sp.fraction(sp.together(sym_expr))

            if den != 1:
                sols = sp.solve(sp.Eq(den, 0), x)
                for s in sols:
                    if s.is_real:
                        vert_xs.append(float(s.evalf()))

            if sym_expr.is_rational_function(x) and den != 1:
                q, _ = sp.div(sp.Poly(num, x), sp.Poly(den, x))
                q_expr = q.as_expr()
                deg = sp.degree(q_expr, x)
                if deg == 0:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(1)
                elif deg == 1:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(2)
                elif deg >= 2:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(3)
        except Exception:
            pass

        return vert_xs, nonvert_exprs, nonvert_types
    
    def _get_derivative_expr(self, expr_str: str) -> str:
        if not HAS_SYMPY:
            return "f'(x) [수치 도함수]"
        try:
            x = sp.Symbol("x", real=True)
            sym_expr = sp.sympify(expr_str.replace("^", "**"))
            deriv_expr = sp.simplify(sp.diff(sym_expr, x))
            return str(deriv_expr).replace("**", "^")
        except Exception:
            return "f'(x) [수치 도함수]"
 
    def run_pipeline(
        self,
        f_expr: str,
        g_expr: str = None,
        x_range=(-6.0, 6.0),
        num_points=2000,
        canvas_width_px=1000,
    ):
        x_min, x_max = float(x_range[0]), float(x_range[1])

        f_root = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
        if not f_root:
            raise ValueError(f"[모듈 I 오류] 수식을 파싱할 수 없습니다: {f_expr}")

        g_root = None
        if g_expr and g_expr.strip():
            g_root = self.lib.calctech_parse_formula(g_expr.encode("utf-8"))

        latex_buf = ctypes.create_string_buffer(512)
        self.lib.ast_to_latex(f_root, latex_buf, 512)
        f_latex = latex_buf.value.decode("utf-8", errors="replace")

        c_dbl_p = POINTER(c_double)
        x_arr = np.zeros(num_points, dtype=np.float64)
        y_arr = np.zeros(num_points, dtype=np.float64)
        dy_arr = np.zeros(num_points, dtype=np.float64)
        d2y_arr = np.zeros(num_points, dtype=np.float64)
        int_arr = np.zeros(num_points, dtype=np.float64)

        self.lib.sample_calculus_arrays(
            f_root,
            x_min,
            x_max,
            num_points,
            x_arr.ctypes.data_as(c_dbl_p),
            y_arr.ctypes.data_as(c_dbl_p),
            dy_arr.ctypes.data_as(c_dbl_p),
            d2y_arr.ctypes.data_as(c_dbl_p),
            int_arr.ctypes.data_as(c_dbl_p),
        )

        yg_arr = None
        if g_root:
            yg_arr = np.zeros(num_points, dtype=np.float64)
            self.lib.sample_calculus_arrays(
                g_root,
                x_min,
                x_max,
                num_points,
                None,
                yg_arr.ctypes.data_as(c_dbl_p),
                None,
                None,
                None,
            )

        opt = ScaleOption(
            x_unit_mode=0, scale_target=0, include_origin_y=True, target_ticks=8
        )
        scale = self.lib.compute_dynamic_axis_scale(
            f_root,
            g_root,
            x_min,
            x_max,
            y_arr.ctypes.data_as(c_dbl_p),
            yg_arr.ctypes.data_as(c_dbl_p) if yg_arr is not None else None,
            num_points,
            ctypes.byref(opt),
        )

        period_buf = ctypes.create_string_buffer(64)
        period_val = self.lib.detect_function_period(
            f_root, abs(x_max - x_min) * 2.0, period_buf, 64
        )
        period_label = period_buf.value.decode("utf-8", errors="replace")

        MAX_KP = 128
        kp_buf = (GraphKeyPoint * MAX_KP)()
        kp_cnt = self.lib.extract_graph_keypoints(
            f_root, g_root, x_min, x_max, kp_buf, MAX_KP
        )
        keypoints = [
            {
                "type": kp_buf[i].type,
                "x": kp_buf[i].x,
                "y": kp_buf[i].y,
                "label": kp_buf[i].label.decode("utf-8", errors="replace"),
            }
            for i in range(kp_cnt)
        ]

        vert_xs, nv_exprs, nv_types = self._extract_symbolic_asymptote_candidates(f_expr)
        c_vert_arr = (c_double * len(vert_xs))(*vert_xs) if vert_xs else None
        c_nv_exprs = (
            (c_char_p * len(nv_exprs))(*[e.encode("utf-8") for e in nv_exprs])
            if nv_exprs
            else None
        )
        c_nv_types = (c_int * len(nv_types))(*nv_types) if nv_types else None

        MAX_ASYMP = 32
        asymp_buf = (GAsymp * MAX_ASYMP)()
        asymp_cnt = self.lib.calctech_analyze_asymptotes(
            f_root,
            x_min,
            x_max,
            canvas_width_px,
            c_vert_arr,
            len(vert_xs),
            c_nv_exprs,
            c_nv_types,
            len(nv_exprs),
            asymp_buf,
            MAX_ASYMP,
        )

        asymptotes = []
        for i in range(asymp_cnt):
            eq_str = asymp_buf[i].equation.decode("utf-8", errors="replace")
            a_type = asymp_buf[i].type
            curve_y = None
            if a_type in (2, 3) and "=" in eq_str:
                rhs = eq_str.split("=", 1)[1].strip()
                cand_ast = self.lib.calctech_parse_formula(rhs.encode("utf-8"))
                if cand_ast:
                    curve_y = np.zeros(num_points, dtype=np.float64)
                    self.lib.sample_calculus_arrays(
                        cand_ast,
                        x_min,
                        x_max,
                        num_points,
                        None,
                        curve_y.ctypes.data_as(c_dbl_p),
                        None,
                        None,
                        None,
                    )
                    self.lib.free_ast(cand_ast)

            asymptotes.append(
                {
                    "type": a_type,
                    "value": asymp_buf[i].value,
                    "confirmed": asymp_buf[i].is_confirmed,
                    "equation": eq_str,
                    "curve_y": curve_y,
                }
            )

        # AST 메모리를 유지한 채 슬라이더 조작 시 초고속 C 연산 수행
        def c_simpson_integrate(a, b):
            return self.lib.num_integrate(f_root, float(a), float(b), 1000)

        def c_sample_interval(lo, hi, n=300):
            xs = np.zeros(n, dtype=np.float64)
            ys = np.zeros(n, dtype=np.float64)
            self.lib.sample_calculus_arrays(
                f_root,
                float(lo),
                float(hi),
                n,
                xs.ctypes.data_as(c_dbl_p),
                ys.ctypes.data_as(c_dbl_p),
                None,
                None,
                None,
            )
            return xs, ys

        def cleanup():
            if f_root:
                self.lib.free_ast(f_root)
            if g_root:
                self.lib.free_ast(g_root)

        return {
            "f_expr": f_expr,
            "f_latex": f_latex,
            "df_expr": self._get_derivative_expr(f_expr), 
            "g_expr": g_expr,
            "x": x_arr,
            "y": y_arr,
            "dy": dy_arr,
            "d2y": d2y_arr,
            "yg": yg_arr,
            "scale": scale,
            "period_val": period_val,
            "period_label": period_label,
            "keypoints": keypoints,
            "asymptotes": asymptotes,
            "integrate_fn": c_simpson_integrate,
            "sample_interval_fn": c_sample_interval,
            "cleanup_fn": cleanup,
        }
# ==============================================================================
# 3. PyQt6 QPainter 기반 고성능 수학 그래프 캔버스 위젯
# ==============================================================================
class CalcTechCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(820, 520)
        self.setMouseTracking(True)

        self.pkt = None
        self.int_a = -1.5
        self.int_b = 2.0
        self.int_val = 0.0
        self.int_xs = np.array([])
        self.int_ys = np.array([])

        # 레이어 표시 옵션
        self.show_derivative = False
        self.show_asymptotes = False
        self.show_keypoints = False
        self.show_integral = False

        # 마우스 호버 추적
        self.hover_pos = None
        self.hovered_kp = None         # 마우스가 올라간 특징점 딕셔너리
        self.hovered_curve_pt = None   # 곡선 위 가장 가까운 점 (sx, sy, dx, dy)

        # 여백 설정
        self.margin_left = 68
        self.margin_right = 30
        self.margin_top = 48
        self.margin_bottom = 48

    def set_packet(self, pkt, init_a, init_b):
        if self.pkt and "cleanup_fn" in self.pkt:
            self.pkt["cleanup_fn"]()
        self.pkt = pkt
        self.update_integral_bounds(init_a, init_b)

    def update_integral_bounds(self, a, b):
        self.int_a = a
        self.int_b = b
        if not self.pkt:
            return
        lo, hi = (a, b) if a <= b else (b, a)
        if abs(hi - lo) < 1e-9:
            self.int_xs = np.array([])
            self.int_ys = np.array([])
            self.int_val = 0.0
        else:
            self.int_xs, self.int_ys = self.pkt["sample_interval_fn"](lo, hi, 300)
            self.int_val = self.pkt["integrate_fn"](a, b)
        self.update()

    def _plot_rect(self) -> QRectF:
        w = max(self.width() - self.margin_left - self.margin_right, 50)
        h = max(self.height() - self.margin_top - self.margin_bottom, 50)
        return QRectF(self.margin_left, self.margin_top, w, h)

    def _data_to_screen(self, x, y, rect: QRectF, sc: AScale) -> QPointF:
        sx = rect.left() + (x - sc.x_min) / (sc.x_max - sc.x_min) * rect.width()
        sy = rect.bottom() - (y - sc.y_min) / (sc.y_max - sc.y_min) * rect.height()
        return QPointF(sx, sy)

    def _screen_to_data(self, pos: QPointF, rect: QRectF, sc: AScale):
        x = sc.x_min + (pos.x() - rect.left()) / rect.width() * (sc.x_max - sc.x_min)
        y = sc.y_min + (rect.bottom() - pos.y()) / rect.height() * (sc.y_max - sc.y_min)
        return x, y
    
    def mouseMoveEvent(self, event):
        self.hover_pos = event.position()
        self.hovered_kp = None
        self.hovered_curve_pt = None

        if self.pkt:
            rect = self._plot_rect()
            sc = self.pkt["scale"]
            if rect.contains(self.hover_pos):
                mx, my = self.hover_pos.x(), self.hover_pos.y()

                # 1순위: 특징점 스냅핑 (특징점 레이어가 켜져 있을 때)
                if self.show_keypoints:
                    best_dist = 14.0
                    for kp in self.pkt["keypoints"]:
                        pt = self._data_to_screen(kp["x"], kp["y"], rect, sc)
                        dist = math.hypot(pt.x() - mx, pt.y() - my)
                        if dist <= best_dist:
                            best_dist = dist
                            self.hovered_kp = (kp, pt)

                # 2순위: 특징점이 아니면 곡선 f(x) 위 추적
                if self.hovered_kp is None:
                    xs, ys = self.pkt["x"], self.pkt["y"]
                    if len(xs) > 0:
                        dx_mouse, _ = self._screen_to_data(self.hover_pos, rect, sc)
                        idx = int(np.argmin(np.abs(xs - dx_mouse)))
                        xv, yv = float(xs[idx]), float(ys[idx])
                        if math.isfinite(yv):
                            pt = self._data_to_screen(xv, yv, rect, sc)
                            if rect.contains(pt) and abs(pt.y() - my) <= 14.0:
                                self.hovered_curve_pt = (pt, xv, yv)

        self.update()

    def leaveEvent(self, event):
        self.hover_pos = None
        self.hovered_kp = None
        self.hovered_curve_pt = None
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))

        if not self.pkt:
            return

        rect = self._plot_rect()
        sc = self.pkt["scale"]
        y_span = max(abs(sc.y_max - sc.y_min), 1.0)

        # 1. 상단 타이틀 및 LaTeX 수식 정보
        painter.setPen(QColor("#111111"))
        title_font = QFont("Malgun Gothic", 11, QFont.Weight.Bold)
        painter.setFont(title_font)
        period_str = (
            f"  |  주기: {self.pkt['period_label']}"
            if self.pkt["period_label"] != "None"
            else ""
        )
        header = f"LaTeX: {self.pkt['f_latex']}{period_str}"
        painter.drawText(
            QRectF(self.margin_left, 10, rect.width(), 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            header,
        )

        # 2. 그리드 및 눈금 그리기
        self._draw_grid_and_axes(painter, rect, sc)

        # 클리핑 영역 설정
        painter.save()
        painter.setClipRect(rect)

        # 3. 정적분 영역 채우기 [모듈 II]
        if self.show_integral and len(self.int_xs) > 1:
            self._draw_integral_area(painter, rect, sc, y_span)

        # 4. 점근선 그리기 [모듈 IV]
        if self.show_asymptotes:
            self._draw_asymptotes(painter, rect, sc, y_span)

        # 5. 함수 곡선 f(x), f'(x), g(x) 그리기
        self._draw_curve(
            painter, self.pkt["x"], self.pkt["y"], rect, sc, y_span, "#1f77b4", 2.4, Qt.PenStyle.SolidLine
        )
        if self.show_derivative:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["dy"], rect, sc, y_span, "#ff7f0e", 1.6, Qt.PenStyle.DashLine
            )
        if self.pkt["yg"] is not None:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["yg"], rect, sc, y_span, "#9467bd", 2.0, Qt.PenStyle.DashDotLine
            )

        # 6. 특징점 그리기 [모듈 III]
        if self.show_keypoints:
            self._draw_keypoints(painter, rect, sc)

        painter.restore()

        # 7. 플롯 외곽 테두리
        painter.setPen(QPen(QColor("#333333"), 1.2))
        painter.drawRect(rect)

        # 8. 좌상단 정적분 결과 카드 & 우상단 범례 오버레이
        if self.show_integral:
            self._draw_integral_info_box(painter, rect)
        self._draw_legend_box(painter, rect)

        # 9. 특징점 / 곡선 스냅핑 말풍선 툴팁
        self._draw_hover_tooltip(painter, rect)

    def _draw_hover_tooltip(self, painter: QPainter, rect: QRectF):
        if self.hovered_kp is not None:
            kp, pt = self.hovered_kp
            type_name, color_hex, _ = KP_TYPE_STYLES.get(kp["type"], ("특징점", "#111827", "circle"))
            color = QColor(color_hex)

            # 강조 외곽 링
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 2.2))
            painter.drawEllipse(pt, 8.5, 8.5)

            text = f"{type_name} {kp['label']}"
            border_color = color
        elif self.hovered_curve_pt is not None:
            pt, xv, yv = self.hovered_curve_pt
            painter.setBrush(QBrush(QColor("#1f77b4")))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(pt, 5.0, 5.0)

            text = f"({xv:.3f}, {yv:.3f})"
            border_color = QColor("#1f77b4")
        else:
            return

        font = QFont("Malgun Gothic", 9, QFont.Weight.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        box_w = fm.horizontalAdvance(text) + 18
        box_h = 26

        bx = pt.x() + 12
        by = pt.y() - box_h - 8
        if bx + box_w > rect.right():
            bx = pt.x() - box_w - 12
        if by < rect.top():
            by = pt.y() + 12

        box = QRectF(bx, by, box_w, box_h)
        painter.setBrush(QBrush(QColor(255, 255, 255, 242)))
        painter.setPen(QPen(border_color, 1.3))
        painter.drawRoundedRect(box, 5, 5)

        painter.setPen(QColor("#111827"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_grid_and_axes(self, painter: QPainter, rect: QRectF, sc: AScale):
        tick_font = QFont("Consolas", 8)
        painter.setFont(tick_font)

        x_step = sc.x_tick_step if sc.x_tick_step > 0 else (sc.x_max - sc.x_min) / 8.0
        y_step = sc.y_tick_step if sc.y_tick_step > 0 else (sc.y_max - sc.y_min) / 8.0

        grid_pen = QPen(QColor("#e5e7eb"), 1.0, Qt.PenStyle.DotLine)
        text_pen = QColor("#4b5563")

        # X축 눈금
        start_kx = math.ceil(sc.x_min / x_step)
        end_kx = math.floor(sc.x_max / x_step)
        for k in range(start_kx, end_kx + 1):
            xv = k * x_step
            pt = self._data_to_screen(xv, 0, rect, sc)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))

            painter.setPen(text_pen)
            if sc.resolved_pi_x:
                ratio = xv / math.pi
                lbl = f"{ratio:.2g}π" if abs(ratio) > 1e-6 else "0"
            else:
                lbl = f"{xv:.3g}" if abs(xv) > 1e-9 else "0"
            painter.drawText(
                QRectF(pt.x() - 32, rect.bottom() + 4, 64, 18),
                Qt.AlignmentFlag.AlignCenter,
                lbl,
            )

        # Y축 눈금
        start_ky = math.ceil(sc.y_min / y_step)
        end_ky = math.floor(sc.y_max / y_step)
        for k in range(start_ky, end_ky + 1):
            yv = k * y_step
            pt = self._data_to_screen(0, yv, rect, sc)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(rect.left(), pt.y()), QPointF(rect.right(), pt.y()))

            painter.setPen(text_pen)
            lbl = f"{yv:.3g}" if abs(yv) > 1e-9 else "0"
            painter.drawText(
                QRectF(4, pt.y() - 9, self.margin_left - 10, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )

        # X=0, Y=0 주축선
        axis_pen = QPen(QColor("#111827"), 1.1)
        painter.setPen(axis_pen)
        if sc.x_min <= 0 <= sc.x_max:
            p0 = self._data_to_screen(0, 0, rect, sc)
            painter.drawLine(QPointF(p0.x(), rect.top()), QPointF(p0.x(), rect.bottom()))
        if sc.y_min <= 0 <= sc.y_max:
            p0 = self._data_to_screen(0, 0, rect, sc)
            painter.drawLine(QPointF(rect.left(), p0.y()), QPointF(rect.right(), p0.y()))

    def _draw_curve(self, painter: QPainter, xs, ys, rect: QRectF, sc: AScale, y_span, color_hex, width, style):
        pen = QPen(QColor(color_hex), width, style)
        painter.setPen(pen)
        path = QPainterPath()
        pen_down = False
        prev_y = None

        for xv, yv in zip(xs, ys):
            if not math.isfinite(yv) or abs(yv) > max(abs(sc.y_min), abs(sc.y_max)) * 10:
                pen_down = False
                prev_y = None
                continue
            # 점근선 불연속점(급격한 점프)에서 선 끊기
            if prev_y is not None and abs(yv - prev_y) > y_span * 1.5:
                pen_down = False

            pt = self._data_to_screen(xv, yv, rect, sc)
            if not pen_down:
                path.moveTo(pt)
                pen_down = True
            else:
                path.lineTo(pt)
            prev_y = yv

        painter.drawPath(path)

    def _draw_integral_area(self, painter: QPainter, rect: QRectF, sc: AScale, y_span):
        is_forward = self.int_a <= self.int_b
        fill_color = QColor("#2ca02c") if is_forward else QColor("#d62728")
        fill_color.setAlpha(65)
        painter.setBrush(QBrush(fill_color))
        painter.setPen(Qt.PenStyle.NoPen)

        # 불연속 구간을 분할해 다각형으로 채우기
        y0_screen = self._data_to_screen(0, 0, rect, sc).y()
        seg_pts = []
        prev_y = None

        def flush_segment(pts):
            if len(pts) < 2:
                return
            poly = QPolygonF()
            poly.append(QPointF(pts[0].x(), y0_screen))
            for p in pts:
                poly.append(p)
            poly.append(QPointF(pts[-1].x(), y0_screen))
            painter.drawPolygon(poly)

        for xv, yv in zip(self.int_xs, self.int_ys):
            if not math.isfinite(yv) or (prev_y is not None and abs(yv - prev_y) > y_span * 1.5):
                flush_segment(seg_pts)
                seg_pts = []
                prev_y = None
                if not math.isfinite(yv):
                    continue
            seg_pts.append(self._data_to_screen(xv, yv, rect, sc))
            prev_y = yv
        flush_segment(seg_pts)

        # 시작점 a, 끝점 b 경계선
        pa = self._data_to_screen(self.int_a, 0, rect, sc)
        pb = self._data_to_screen(self.int_b, 0, rect, sc)
        painter.setPen(QPen(QColor("#2ca02c"), 1.3, Qt.PenStyle.DashDotLine))
        painter.drawLine(QPointF(pa.x(), rect.top()), QPointF(pa.x(), rect.bottom()))
        painter.setPen(QPen(QColor("#d62728"), 1.3, Qt.PenStyle.DashDotLine))
        painter.drawLine(QPointF(pb.x(), rect.top()), QPointF(pb.x(), rect.bottom()))

    def _draw_asymptotes(self, painter: QPainter, rect: QRectF, sc: AScale, y_span):
        for asymp in self.pkt["asymptotes"]:
            if not asymp["confirmed"]:
                continue
            a_type = asymp["type"]
            if a_type == 0:
                pt = self._data_to_screen(asymp["value"], 0, rect, sc)
                painter.setPen(QPen(QColor("#d62728"), 1.5, Qt.PenStyle.DotLine))
                painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))
            elif a_type == 1:
                pt = self._data_to_screen(0, asymp["value"], rect, sc)
                painter.setPen(QPen(QColor("#8c564b"), 1.5, Qt.PenStyle.DotLine))
                painter.drawLine(QPointF(rect.left(), pt.y()), QPointF(rect.right(), pt.y()))
            elif asymp["curve_y"] is not None:
                self._draw_curve(
                    painter, self.pkt["x"], asymp["curve_y"], rect, sc, y_span, "#8c564b", 1.5, Qt.PenStyle.DotLine
                )

    def _draw_keypoints(self, painter: QPainter, rect: QRectF, sc: AScale):
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        r = 5.0
        for kp in self.pkt["keypoints"]:
            pt = self._data_to_screen(kp["x"], kp["y"], rect, sc)
            if not rect.contains(pt):
                continue
            _, color_hex, shape = KP_TYPE_STYLES.get(kp["type"], ("특징점", "#000000", "circle"))
            color = QColor(color_hex)

            if shape == "hole":
                painter.setBrush(QBrush(QColor("#ffffff")))
                painter.setPen(QPen(color, 2.0))
                painter.drawEllipse(pt, r, r)
            else:
                painter.setBrush(QBrush(color))
                painter.setPen(QPen(QColor("#ffffff"), 1.0))
                if shape == "square":
                    painter.drawRect(QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2))
                elif shape == "triangle_up":
                    poly = QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.3),
                        QPointF(pt.x() - r * 1.1, pt.y() + r),
                        QPointF(pt.x() + r * 1.1, pt.y() + r),
                    ])
                    painter.drawPolygon(poly)
                elif shape == "triangle_down":
                    poly = QPolygonF([
                        QPointF(pt.x(), pt.y() + r * 1.3),
                        QPointF(pt.x() - r * 1.1, pt.y() - r),
                        QPointF(pt.x() + r * 1.1, pt.y() - r),
                    ])
                    painter.drawPolygon(poly)
                elif shape == "diamond":
                    poly = QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.3),
                        QPointF(pt.x() + r * 1.3, pt.y()),
                        QPointF(pt.x(), pt.y() + r * 1.3),
                        QPointF(pt.x() - r * 1.3, pt.y()),
                    ])
                    painter.drawPolygon(poly)
                else:
                    painter.drawEllipse(pt, r, r)

            painter.setPen(color)
            painter.drawText(QPointF(pt.x() + 7, pt.y() - 6), kp["label"])

    def _draw_integral_info_box(self, painter: QPainter, rect: QRectF):
        box = QRectF(rect.left() + 12, rect.top() + 12, 235, 52)
        painter.setBrush(QBrush(QColor(240, 249, 240, 235)))
        painter.setPen(QPen(QColor("#2ca02c"), 1.2))
        painter.drawRoundedRect(box, 6, 6)

        painter.setPen(QColor("#111827"))
        painter.setFont(QFont("Malgun Gothic", 9, QFont.Weight.Bold))
        txt = f"정적분 구간: [{self.int_a:.2f}, {self.int_b:.2f}]\nC 심프슨 1/3 결과: {self.int_val:.6f}"
        painter.drawText(
            box.adjusted(10, 6, -10, -6),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            txt,
        )

    def _draw_legend_box(self, painter: QPainter, rect: QRectF): 
        items = [("#1f77b4", f"f(x) = {self.pkt['f_expr']}")]
        if self.show_derivative:
            items.append(("#ff7f0e", f"f'(x) = {self.pkt['df_expr']}"))
        if self.pkt["yg"] is not None:
            items.append(("#9467bd", f"g(x) = {self.pkt['g_expr']}"))
        if self.show_asymptotes:
            for a in self.pkt["asymptotes"]:
                if a["confirmed"]:
                    items.append(("#8c564b", f"점근선: {a['equation']}"))

        box_h = 14 + len(items) * 19
        box_w = 240
        box = QRectF(rect.right() - box_w - 12, rect.top() + 12, box_w, box_h)

        painter.setBrush(QBrush(QColor(255, 255, 255, 230)))
        painter.setPen(QPen(QColor("#cbd5e1"), 1.0))
        painter.drawRoundedRect(box, 6, 6)

        painter.setFont(QFont("Malgun Gothic", 8))
        for idx, (c_hex, label) in enumerate(items):
            y_pos = box.top() + 16 + idx * 19
            painter.setPen(QPen(QColor(c_hex), 2.2))
            painter.drawLine(QPointF(box.left() + 10, y_pos), QPointF(box.left() + 28, y_pos))
            painter.setPen(QColor("#1f2937"))
            painter.drawText(
                QRectF(box.left() + 34, y_pos - 9, box_w - 42, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

    def _draw_hover_tooltip(self, painter: QPainter, rect: QRectF):
        if self.hovered_kp is not None:
            kp, pt = self.hovered_kp
            type_name, color_hex, _ = KP_TYPE_STYLES.get(kp["type"], ("특징점", "#111827", "circle"))
            color = QColor(color_hex)

            # 강조 외곽 링
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 2.2))
            painter.drawEllipse(pt, 8.5, 8.5)

            text = f"{type_name} {kp['label']}"
            border_color = color
        elif self.hovered_curve_pt is not None:
            pt, xv, yv = self.hovered_curve_pt
            # 곡선 위 스냅 점
            painter.setBrush(QBrush(QColor("#1f77b4")))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(pt, 5.0, 5.0)

            text = f"({xv:.3f}, {yv:.3f})"
            border_color = QColor("#1f77b4")
        else:
            return

        font = QFont("Malgun Gothic", 9, QFont.Weight.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        box_w = fm.horizontalAdvance(text) + 18
        box_h = 26

        # 화면 우측/상단 경계를 벗어나지 않도록 말풍선 위치 자동 보정
        bx = pt.x() + 12
        by = pt.y() - box_h - 8
        if bx + box_w > rect.right():
            bx = pt.x() - box_w - 12
        if by < rect.top():
            by = pt.y() + 12

        box = QRectF(bx, by, box_w, box_h)
        painter.setBrush(QBrush(QColor(255, 255, 255, 242)))
        painter.setPen(QPen(border_color, 1.3))
        painter.drawRoundedRect(box, 5, 5)

        painter.setPen(QColor("#111827"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

# ==============================================================================
# 4. PyQt6 메인 윈도우 (수식 입력, 슬라이더, 레이어 제어 UI)
# ==============================================================================
class CalcTechMainWindow(QMainWindow):

    def __init__(self, engine: CalcTechEngine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("CalcTech 통합 미적분·점근선 분석기 (PyQt6)")
        self.resize(1120, 780)

        self.x_min = -5.0
        self.x_max = 7.0
        self.slider_steps = 1000

        self._init_ui()
        self.analyze_formula(init_a=2.0, init_b=5.0)

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(8)

        # 1. 상단 수식 및 범위 입력 바
        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("f(x) ="))
        self.input_f = QLineEdit("(x^2 - 2*x + 2) / (x - 1)")
        self.input_f.setMinimumWidth(240)
        self.input_f.returnPressed.connect(lambda: self.analyze_formula())
        top_bar.addWidget(self.input_f)

        top_bar.addWidget(QLabel("g(x) ="))
        self.input_g = QLineEdit("x + 1")
        self.input_g.setPlaceholderText("선택 사항 (교점/비교)")
        self.input_g.setMaximumWidth(160)
        self.input_g.returnPressed.connect(lambda: self.analyze_formula())
        top_bar.addWidget(self.input_g)

        top_bar.addWidget(QLabel("x 범위:"))
        self.input_xmin = QLineEdit("-5.0")
        self.input_xmin.setMaximumWidth(60)
        self.input_xmax = QLineEdit("7.0")
        self.input_xmax.setMaximumWidth(60)
        top_bar.addWidget(self.input_xmin)
        top_bar.addWidget(QLabel("~"))
        top_bar.addWidget(self.input_xmax)

        self.btn_run = QPushButton("분석 실행")
        self.btn_run.setStyleSheet(
            "background-color: #1f77b4; color: white; font-weight: bold; padding: 5px 14px;"
        )
        self.btn_run.clicked.connect(lambda: self.analyze_formula())
        top_bar.addWidget(self.btn_run)
        main_layout.addLayout(top_bar)

        # 2. 레이어 표시 토글 체크박스 바
        toggle_bar = QHBoxLayout()
        self.chk_deriv = QCheckBox("도함수 f'(x) 표시")
        self.chk_deriv.setChecked(False)
        self.chk_deriv.toggled.connect(self._on_toggle_layers)

        self.chk_asymp = QCheckBox("점근선 표시 [모듈 IV]")
        self.chk_asymp.setChecked(False)
        self.chk_asymp.toggled.connect(self._on_toggle_layers)

        self.chk_kp = QCheckBox("특징점 표시 [모듈 III]")
        self.chk_kp.setChecked(False)
        self.chk_kp.toggled.connect(self._on_toggle_layers)

        self.chk_int = QCheckBox("정적분 영역 표시 [모듈 II]")
        self.chk_int.setChecked(False)
        self.chk_int.toggled.connect(self._on_toggle_layers)

        for chk in (self.chk_deriv, self.chk_asymp, self.chk_kp, self.chk_int):
            toggle_bar.addWidget(chk)
        toggle_bar.addStretch()
        main_layout.addLayout(toggle_bar)

        # 3. 중앙 그래프 캔버스
        self.canvas = CalcTechCanvas()
        main_layout.addWidget(self.canvas, stretch=1)

        # 4. 하단 정적분 슬라이더 컨트롤 패널
        bottom_panel = QHBoxLayout()
        sliders_layout = QVBoxLayout()

        # 시작점 (a) 슬라이더
        row_a = QHBoxLayout()
        self.lbl_a = QLabel("시작점 (a): 2.00")
        self.lbl_a.setFixedWidth(120)
        self.slider_a = QSlider(Qt.Orientation.Horizontal)
        self.slider_a.setRange(0, self.slider_steps)
        self.slider_a.valueChanged.connect(self._on_slider_changed)
        row_a.addWidget(self.lbl_a)
        row_a.addWidget(self.slider_a)

        # 끝점 (b) 슬라이더
        row_b = QHBoxLayout()
        self.lbl_b = QLabel("끝점 (b): 5.00")
        self.lbl_b.setFixedWidth(120)
        self.slider_b = QSlider(Qt.Orientation.Horizontal)
        self.slider_b.setRange(0, self.slider_steps)
        self.slider_b.valueChanged.connect(self._on_slider_changed)
        row_b.addWidget(self.lbl_b)
        row_b.addWidget(self.slider_b)

        sliders_layout.addLayout(row_a)
        sliders_layout.addLayout(row_b)
        bottom_panel.addLayout(sliders_layout, stretch=1)

        self.btn_reset = QPushButton("구간 초기화")
        self.btn_reset.setFixedSize(100, 54)
        self.btn_reset.clicked.connect(self._reset_sliders)
        bottom_panel.addWidget(self.btn_reset)

        main_layout.addLayout(bottom_panel)

    def _val_to_slider(self, val, xmin, xmax):
        ratio = (val - xmin) / (xmax - xmin)
        return int(round(max(0.0, min(1.0, ratio)) * self.slider_steps))

    def _slider_to_val(self, pos, xmin, xmax):
        return xmin + (pos / self.slider_steps) * (xmax - xmin)

    def analyze_formula(self, init_a=None, init_b=None):
        f_expr = self.input_f.text().strip()
        g_expr = self.input_g.text().strip() or None
        try:
            x_min = float(self.input_xmin.text())
            x_max = float(self.input_xmax.text())
            if x_min >= x_max:
                raise ValueError("x 최소값은 최대값보다 작아야 합니다.")
        except ValueError as e:
            QMessageBox.warning(self, "입력 오류", str(e))
            return

        try:
            pkt = self.engine.run_pipeline(
                f_expr=f_expr,
                g_expr=g_expr,
                x_range=(x_min, x_max),
                canvas_width_px=max(self.canvas.width(), 800),
            )
        except Exception as e:
            QMessageBox.critical(self, "수식 분석 오류", str(e))
            return

        sc = pkt["scale"]
        self.x_min, self.x_max = sc.x_min, sc.x_max

        if init_a is None:
            init_a = sc.x_min + (sc.x_max - sc.x_min) * 0.3
        if init_b is None:
            init_b = sc.x_min + (sc.x_max - sc.x_min) * 0.7

        self.default_a, self.default_b = init_a, init_b

        self.slider_a.blockSignals(True)
        self.slider_b.blockSignals(True)
        self.slider_a.setValue(self._val_to_slider(init_a, sc.x_min, sc.x_max))
        self.slider_b.setValue(self._val_to_slider(init_b, sc.x_min, sc.x_max))
        self.slider_a.blockSignals(False)
        self.slider_b.blockSignals(False)

        self.lbl_a.setText(f"시작점 (a): {init_a:.2f}")
        self.lbl_b.setText(f"끝점 (b): {init_b:.2f}")
        self.canvas.set_packet(pkt, init_a, init_b)

    def _on_slider_changed(self):
        a = self._slider_to_val(self.slider_a.value(), self.x_min, self.x_max)
        b = self._slider_to_val(self.slider_b.value(), self.x_min, self.x_max)
        self.lbl_a.setText(f"시작점 (a): {a:.2f}")
        self.lbl_b.setText(f"끝점 (b): {b:.2f}")
        self.canvas.update_integral_bounds(a, b)

    def _reset_sliders(self):
        self.slider_a.setValue(self._val_to_slider(self.default_a, self.x_min, self.x_max))
        self.slider_b.setValue(self._val_to_slider(self.default_b, self.x_min, self.x_max))

    def _on_toggle_layers(self):
        self.canvas.show_derivative = self.chk_deriv.isChecked()
        self.canvas.show_asymptotes = self.chk_asymp.isChecked()
        self.canvas.show_keypoints = self.chk_kp.isChecked()
        self.canvas.show_integral = self.chk_int.isChecked()
        self.canvas.update()

    def closeEvent(self, event):
        if self.canvas.pkt and "cleanup_fn" in self.canvas.pkt:
            self.canvas.pkt["cleanup_fn"]()
        super().closeEvent(event)
# ==============================================================================
# 5. 애플리케이션 엔트리 포인트
# ==============================================================================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Malgun Gothic", 9))

    engine = CalcTechEngine()
    window = CalcTechMainWindow(engine)
    window.show()
    sys.exit(app.exec())