import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
from fractions import Fraction
import math
import os
import platform
import subprocess
import sys

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import sympy as sp

    HAS_SYMPY = True
except ImportError:
    HAS_SYMPY = False


# ==============================================================================
# 1. C 구조체 및 열거형 매핑 ("CalcTech공용두꺼비집.h" 기준)
# ==============================================================================
class ASTNode(Structure):
    pass


class ScaleOption(Structure):
    _fields_ = [
        ("x_unit_mode", c_int),
        ("scale_target", c_int),
        ("include_origin_y", c_bool),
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
        ("type", c_int),  # 0:X절편, 1:Y절편, 2:극대, 3:극소, 4:변곡, 5:교점, 6:Hole
        ("x", c_double),
        ("y", c_double),
        ("label", c_char * 64),
    ]


class GAsymp(Structure):
    _fields_ = [
        ("type", c_int),  # 0:VERTICAL, 1:HORIZONTAL, 2:OBLIQUE, 3:CURVILINEAR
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

DERIVATIVE_MODES = [
    "I. 접선 영역 넓이 S(t)",
    "II. 정적분 변화량 g(x)",
    "III. 접선 절편·삼각형 넓이",
    "IV. 합성함수 f(g(x)) 개형",
    "V. 연쇄 도함수 f → f' → f''",
    "VI. 평균값 정리 & 경사하강법",
    "VII. 곡선 길이 s(x) vs 현",
    "VIII. 뉴턴-랩슨 교점 궤적",
    "IX. 테일러 급수 근사 & 오차",
    "X. 역함수 투영 & 곡률·접촉원",
]


# ==============================================================================
# 2. 무리수·초월수 기호 복원기 & π 분수 눈금 포맷터
# ==============================================================================
def restore_symbolic_irrational(val: float, eps: float = 1e-7) -> str:
    if val is None or math.isnan(val) or math.isinf(val):
        return "NaN"
    if abs(val) < eps:
        return "0"

    r_int = round(val)
    if abs(val - r_int) < eps:
        return f"{int(r_int)}"

    for q in range(2, 101):
        p_dbl = round(val * q)
        if abs(val - p_dbl / q) < eps:
            p = int(p_dbl)
            g = math.gcd(p, q)
            p //= g
            rq = q // g
            return f"{p}" if rq == 1 else f"{p}/{rq}"

    pi_ratio = val / math.pi
    for q in range(1, 25):
        p_dbl = round(pi_ratio * q)
        if abs(p_dbl) > 0 and abs(pi_ratio - p_dbl / q) < eps:
            p = int(p_dbl)
            g = math.gcd(p, q)
            p //= g
            rq = q // g
            if rq == 1:
                return "π" if p == 1 else ("-π" if p == -1 else f"{p}π")
            return f"π/{rq}" if p == 1 else (f"-π/{rq}" if p == -1 else f"{p}π/{rq}")

    sq = val * val
    r_sq = round(sq)
    if 2 <= r_sq <= 200 and abs(sq - r_sq) < eps:
        d = int(r_sq)
        if math.isqrt(d) ** 2 != d:
            return f"{'-' if val < 0 else ''}√({d})"

    for q in range(1, 13):
        for d in range(2, 61):
            if any(d % (k * k) == 0 for k in range(2, math.isqrt(d) + 1)):
                continue
            sq_d = math.sqrt(d)
            p_plus = round(val * q - sq_d)
            if abs(val - (p_plus + sq_d) / q) < 1e-9:
                p = int(p_plus)
                if p == 0:
                    return f"√({d})" if q == 1 else f"√({d})/{q}"
                return f"{p} + √({d})" if q == 1 else f"({p} + √({d}))/{q}"

            p_minus = round(val * q + sq_d)
            if abs(val - (p_minus - sq_d) / q) < 1e-9:
                p = int(p_minus)
                if p == 0:
                    return f"-√({d})" if q == 1 else f"-√({d})/{q}"
                return f"{p} - √({d})" if q == 1 else f"({p} - √({d}))/{q}"

    for a in range(-5, 6):
        if a == 0:
            continue
        b = round(val - a * math.e)
        if abs(b) <= 10 and abs(val - (a * math.e + b)) < eps:
            a_str = "e" if a == 1 else ("-e" if a == -1 else f"{a}e")
            if abs(b) < eps:
                return a_str
            return f"{a_str} {'+' if b > 0 else '-'} {int(abs(b))}"

    for n in range(2, 31):
        ln_n = math.log(n)
        if abs(val - ln_n) < eps:
            return f"ln({n})"
        if abs(val + ln_n) < eps:
            return f"-ln({n})"

    return f"{val:.5f}"


def format_pi_tick(val: float) -> str:
    ratio = val / math.pi
    if abs(ratio) < 1e-6:
        return "0"
    frac = Fraction(ratio).limit_denominator(12)
    if abs(ratio - float(frac)) < 1e-4:
        num, den = frac.numerator, frac.denominator
        if den == 1:
            return "π" if num == 1 else ("-π" if num == -1 else f"{num}π")
        if num == 1:
            return f"π/{den}"
        if num == -1:
            return f"-π/{den}"
        return f"{num}π/{den}"
    return f"{ratio:.2g}π"


def extract_rational_asymptote_candidates(expr_str: str):
    vert_candidates = []
    nonvert_rhs = []
    nonvert_types = []

    if not HAS_SYMPY:
        return vert_candidates, nonvert_rhs, nonvert_types

    try:
        x = sp.Symbol("x", real=True)
        sym_expr = sp.sympify(expr_str.replace("^", "**"))
        num, den = sp.fraction(sp.together(sym_expr))

        if den != 1:
            for r in sp.solve(sp.Eq(den, 0), x):
                if r.is_real:
                    r_val = float(r.evalf())
                    is_hole = sp.simplify(num.subs(x, r)) == 0
                    vert_candidates.append({
                        "x_val": r_val,
                        "symbolic": restore_symbolic_irrational(r_val),
                        "is_hole_candidate": is_hole,
                    })

        if sym_expr.is_rational_function(x) and den != 1:
            q, _ = sp.div(sp.Poly(sp.expand(num), x), sp.Poly(sp.expand(den), x))
            q_expr = sp.simplify(q.as_expr())
            deg = sp.degree(q_expr, x)
            c_rhs = str(q_expr).replace("**", "^")
            if deg == 0:
                nonvert_rhs.append(c_rhs)
                nonvert_types.append(1)
            elif deg == 1:
                nonvert_rhs.append(c_rhs)
                nonvert_types.append(2)
            elif deg >= 2:
                nonvert_rhs.append(c_rhs)
                nonvert_types.append(3)
    except Exception:
        pass

    return vert_candidates, nonvert_rhs, nonvert_types


# ==============================================================================
# 3. CalcTech 통합 백엔드 엔진 (C DLL 우선 + SymPy 폴백 + AST 메모리 유지)
# ==============================================================================
class CalcTechEngine:

    def __init__(self, c_sources=None, lib_name=None):
        if c_sources is None:
            c_sources = ["모듈I.c", "모듈II.c", "모듈III.c", "모듈IV.c"]

        is_win = platform.system() == "Windows"
        if lib_name is None:
            lib_name = "CalcTechCProject.dll" if is_win else "./libcalctech.so"

        self.lib = None
        self._dll_dir_handle = None
        try:
            if self._needs_rebuild(c_sources, lib_name) and all(os.path.exists(s) for s in c_sources):
                self._build_shared_library(c_sources, lib_name, is_win)

            if os.path.exists(lib_name):
                abs_lib = os.path.abspath(lib_name)
                if is_win and hasattr(os, "add_dll_directory"):
                    self._dll_dir_handle = os.add_dll_directory(os.path.dirname(abs_lib))
                self.lib = ctypes.CDLL(abs_lib)
                self._bind_functions()
        except Exception as e:
            print(f"[안내] C 공유 라이브러리 로드 생략(Python/SymPy 엔진 동작): {e}")
            self.lib = None

    def _needs_rebuild(self, sources, lib_name):
        if not os.path.exists(lib_name):
            return True
        lib_mtime = os.path.getmtime(lib_name)
        for s in sources:
            if os.path.exists(s) and os.path.getmtime(s) > lib_mtime:
                return True
        return False

    def _build_shared_library(self, sources, out_lib, is_win):
        cmd = ["gcc", "-O2", "-shared", "-fPIC", *sources, "-o", out_lib]
        if not is_win:
            cmd.append("-lm")
        print(f"[CalcTech] C 모듈 컴파일 실행: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)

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

    def run_pipeline(
        self,
        f_expr: str,
        g_expr: str = None,
        x_range=(-6.0, 6.0),
        num_points=1600,
        canvas_width_px=1000,
        pi_mode=False,
    ):
        if not f_expr:
            raise ValueError("주함수 f(x) 수식을 입력해주세요.")
        if self.lib is not None:
            return self._run_with_c(f_expr, g_expr, x_range, num_points, canvas_width_px, pi_mode)
        return self._run_with_sympy(f_expr, g_expr, x_range, num_points, pi_mode)

    def _run_with_c(self, f_expr, g_expr, x_range, num_points, canvas_width_px, pi_mode):
        x_min, x_max = float(x_range[0]), float(x_range[1])

        f_root = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
        if not f_root:
            raise ValueError(f"[모듈 I 오류] 수식을 파싱할 수 없습니다: {f_expr}")

        g_root = None
        if g_expr and g_expr.strip():
            g_root = self.lib.calctech_parse_formula(g_expr.encode("utf-8"))
            if not g_root:
                self.lib.free_ast(f_root)
                raise ValueError(f"[모듈 I 오류] 보조함수 수식을 파싱할 수 없습니다: {g_expr}")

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
            x_unit_mode=(1 if pi_mode else 0),
            scale_target=0,
            include_origin_y=True,
            target_ticks=8,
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

        MAX_KP = 64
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

        vert_cands, nv_exprs, nv_types = extract_rational_asymptote_candidates(f_expr)
        vert_xs = [v["x_val"] for v in vert_cands]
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

        def c_eval(xv):
            return self.lib.eval_ast(f_root, float(xv))

        def c_eval_df(xv):
            h = 1e-6
            y_p = self.lib.eval_ast(f_root, float(xv) + h)
            y_m = self.lib.eval_ast(f_root, float(xv) - h)
            if not (math.isfinite(y_p) and math.isfinite(y_m)):
                return float("nan")
            return (y_p - y_m) / (2.0 * h)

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
            "engine": "C DLL (모듈 I~IV 연동)",
            "f_expr": f_expr,
            "f_latex": f_latex,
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
            "eval_fn": c_eval,
            "eval_df_fn": c_eval_df,
            "integrate_fn": c_simpson_integrate,
            "sample_interval_fn": c_sample_interval,
            "cleanup_fn": cleanup,
        }

    def _run_with_sympy(self, f_expr, g_expr, x_range, num_points, pi_mode):
        if not HAS_SYMPY:
            raise RuntimeError("C DLL이 없고 SymPy도 설치되어 있지 않습니다.")

        x_min, x_max = float(x_range[0]), float(x_range[1])
        x_sym = sp.Symbol("x", real=True)
        try:
            f_sym = sp.sympify(f_expr.replace("^", "**"))
        except Exception as e:
            raise ValueError(f"수식 파싱 오류 ({f_expr}): {e}")

        df_sym = sp.diff(f_sym, x_sym)
        d2f_sym = sp.diff(df_sym, x_sym)

        f_np = sp.lambdify(x_sym, f_sym, "numpy")
        df_np = sp.lambdify(x_sym, df_sym, "numpy")
        d2f_np = sp.lambdify(x_sym, d2f_sym, "numpy")

        x_arr = np.linspace(x_min, x_max, num_points)

        def safe_vec(fn, arr):
            with np.errstate(all="ignore"):
                out = np.asarray(fn(arr), dtype=float)
                if out.ndim == 0:
                    out = np.full_like(arr, float(out))
                out[~np.isfinite(out)] = np.nan
                out[np.abs(out) > 1e5] = np.nan
                return out

        y_arr = safe_vec(f_np, x_arr)
        dy_arr = safe_vec(df_np, x_arr)
        d2y_arr = safe_vec(d2f_np, x_arr)

        yg_arr = None
        if g_expr and g_expr.strip():
            try:
                g_sym = sp.sympify(g_expr.replace("^", "**"))
            except Exception as e:
                raise ValueError(f"보조함수 파싱 오류 ({g_expr}): {e}")
            yg_arr = safe_vec(sp.lambdify(x_sym, g_sym, "numpy"), x_arr)

        valid_y = y_arr[np.isfinite(y_arr)]
        if len(valid_y) > 0:
            lo, hi = np.percentile(valid_y, [3, 97])
            pad = max((hi - lo) * 0.25, 2.0)
            y_min, y_max = float(min(lo - pad, -1.0)), float(max(hi + pad, 1.0))
        else:
            y_min, y_max = -5.0, 5.0

        x_step = (math.pi / 2.0) if pi_mode else (x_max - x_min) / 8.0
        y_step = (y_max - y_min) / 8.0
        scale = AScale(
            x_min=x_min,
            x_max=x_max,
            y_min=y_min,
            y_max=y_max,
            x_tick_step=x_step,
            y_tick_step=y_step,
            resolved_pi_x=(1 if pi_mode else 0),
            is_1to1_locked=0,
        )

        keypoints = []
        if x_min <= 0.0 <= x_max:
            try:
                y0 = float(f_sym.subs(x_sym, 0).evalf())
                if math.isfinite(y0):
                    keypoints.append({
                        "type": 1,
                        "x": 0.0,
                        "y": y0,
                        "label": f"(0, {restore_symbolic_irrational(y0)})",
                    })
            except Exception:
                pass

        for idx in range(num_points - 1):
            if np.isfinite(y_arr[idx]) and np.isfinite(y_arr[idx + 1]) and y_arr[idx] * y_arr[idx + 1] <= 0:
                rx = 0.5 * (x_arr[idx] + x_arr[idx + 1])
                if abs(y_arr[idx]) < 1.0:
                    keypoints.append({
                        "type": 0,
                        "x": rx,
                        "y": 0.0,
                        "label": f"({restore_symbolic_irrational(rx)}, 0)",
                    })
            if np.isfinite(dy_arr[idx]) and np.isfinite(dy_arr[idx + 1]) and dy_arr[idx] * dy_arr[idx + 1] <= 0:
                ex = 0.5 * (x_arr[idx] + x_arr[idx + 1])
                ey = float(f_np(ex))
                if math.isfinite(ey) and abs(dy_arr[idx]) < 5.0:
                    kp_t = 2 if d2y_arr[idx] < 0 else 3
                    keypoints.append({
                        "type": kp_t,
                        "x": ex,
                        "y": ey,
                        "label": f"({restore_symbolic_irrational(ex)}, {restore_symbolic_irrational(ey)})",
                    })
            if yg_arr is not None:
                d1 = y_arr[idx] - yg_arr[idx]
                d2 = y_arr[idx + 1] - yg_arr[idx + 1]
                if np.isfinite(d1) and np.isfinite(d2) and d1 * d2 <= 0 and abs(d1) < 2.0:
                    ix = 0.5 * (x_arr[idx] + x_arr[idx + 1])
                    iy = float(f_np(ix))
                    if math.isfinite(iy):
                        keypoints.append({
                            "type": 5,
                            "x": ix,
                            "y": iy,
                            "label": f"({restore_symbolic_irrational(ix)}, {restore_symbolic_irrational(iy)})",
                        })

        vert_cands, nv_rhs, nv_types = extract_rational_asymptote_candidates(f_expr)
        asymptotes = []
        for v in vert_cands:
            if v["is_hole_candidate"]:
                try:
                    lim_y = float(sp.limit(f_sym, x_sym, v["x_val"]).evalf())
                    keypoints.append({
                        "type": 6,
                        "x": v["x_val"],
                        "y": lim_y,
                        "label": f"({v['symbolic']}, {restore_symbolic_irrational(lim_y)})",
                    })
                except Exception:
                    pass
            else:
                asymptotes.append({
                    "type": 0,
                    "value": v["x_val"],
                    "confirmed": True,
                    "equation": f"x = {v['symbolic']}",
                    "curve_y": None,
                })

        for rhs, a_type in zip(nv_rhs, nv_types):
            q_sym = sp.sympify(rhs.replace("^", "**"))
            q_val = float(q_sym.evalf()) if a_type == 1 else float("nan")
            q_curve = safe_vec(sp.lambdify(x_sym, q_sym, "numpy"), x_arr) if a_type in (2, 3) else None
            asymptotes.append({
                "type": a_type,
                "value": q_val,
                "confirmed": True,
                "equation": f"y = {rhs}",
                "curve_y": q_curve,
            })

        def py_eval(xv):
            try:
                v = float(f_np(xv))
                return v if math.isfinite(v) else float("nan")
            except Exception:
                return float("nan")

        def py_eval_df(xv):
            try:
                v = float(df_np(xv))
                return v if math.isfinite(v) else float("nan")
            except Exception:
                return float("nan")

        def py_integrate(a, b):
            xs = np.linspace(a, b, 500)
            ys = safe_vec(f_np, xs)
            ys = np.nan_to_num(ys, nan=0.0)
            return float(np.trapezoid(ys, xs) if hasattr(np, "trapezoid") else np.trapz(ys, xs))

        def py_sample_interval(lo, hi, n=300):
            xs = np.linspace(lo, hi, n)
            ys = safe_vec(f_np, xs)
            return xs, ys

        return {
            "engine": "Python/SymPy 폴백 엔진",
            "f_expr": f_expr,
            "f_latex": sp.latex(f_sym),
            "g_expr": g_expr,
            "x": x_arr,
            "y": y_arr,
            "dy": dy_arr,
            "d2y": d2y_arr,
            "yg": yg_arr,
            "scale": scale,
            "period_val": 0.0,
            "period_label": "None",
            "keypoints": keypoints,
            "asymptotes": asymptotes,
            "eval_fn": py_eval,
            "eval_df_fn": py_eval_df,
            "integrate_fn": py_integrate,
            "sample_interval_fn": py_sample_interval,
            "cleanup_fn": lambda: None,
        }


# ==============================================================================
# 4. PyQt6 통합 벡터 캔버스 (마우스 줌/팬/클릭 + 레이어 토글 + PIP 서브캔버스)
# ==============================================================================
class CalcTechIntegratedCanvas(QWidget):

    def __init__(self, on_point_picked=None, on_view_changed=None, parent=None):
        super().__init__(parent)
        self.setMinimumSize(860, 620)
        self.setMouseTracking(True)

        self.on_point_picked = on_point_picked
        self.on_view_changed = on_view_changed

        self.pkt = None
        self.pip_mode_idx = 0
        self.param_t = 1.0
        self.param_n = 4
        self.int_a = -1.5
        self.int_b = 2.0
        self.int_val = 0.0
        self.is_improper_integral = False
        self.int_xs = np.array([])
        self.int_ys = np.array([])

        # 레이어 표시 토글 상태
        self.show_derivative = True
        self.show_asymptotes = True
        self.show_keypoints = True
        self.show_integral = True
        self.show_pip = True
        self.dark_mode = False
        self.symlog_y = False

        # 마우스 상태
        self.hover_pos = None
        self.is_panning = False
        self.pan_start_pos = None
        self.pan_start_range = None
        self.secant_pts = []

        # 여백 설정
        self.margin_left = 68
        self.margin_right = 28
        self.margin_top = 46
        self.margin_bottom = 46

    def clear_canvas(self):
        if self.pkt and "cleanup_fn" in self.pkt:
            self.pkt["cleanup_fn"]()
        self.pkt = None
        self.secant_pts.clear()
        self.int_xs = np.array([])
        self.int_ys = np.array([])
        self.int_val = 0.0
        self.is_improper_integral = False
        self.update()

    def set_packet(self, pkt, init_a, init_b):
        if self.pkt and "cleanup_fn" in self.pkt:
            self.pkt["cleanup_fn"]()
        self.pkt = pkt
        self.secant_pts.clear()
        self.update_integral_bounds(init_a, init_b)

    def set_params(self, mode_idx: int, t: float, n: int, a: float, b: float):
        self.pip_mode_idx = mode_idx
        self.param_t = t
        self.param_n = n
        self.update_integral_bounds(a, b)

    def update_integral_bounds(self, a, b):
        self.int_a = a
        self.int_b = b
        self.is_improper_integral = False
        if not self.pkt:
            return
        lo, hi = (a, b) if a <= b else (b, a)
        if abs(hi - lo) < 1e-9:
            self.int_xs = np.array([])
            self.int_ys = np.array([])
            self.int_val = 0.0
            self.update()
            return

        # 적분 구간 (lo, hi) 내부에 수직 점근선(type == 0) 존재 여부 확인
        for asymp in self.pkt.get("asymptotes", []):
            if asymp["confirmed"] and asymp["type"] == 0:
                vx = asymp["value"]
                if lo < vx < hi:
                    self.is_improper_integral = True
                    break

        self.int_xs, self.int_ys = self.pkt["sample_interval_fn"](lo, hi, 350)
        if self.is_improper_integral:
            self.int_val = float("nan")
        else:
            self.int_val = self.pkt["integrate_fn"](a, b)
        self.update()

    def _plot_rect(self) -> QRectF:
        w = max(self.width() - self.margin_left - self.margin_right, 80)
        h = max(self.height() - self.margin_top - self.margin_bottom, 80)
        return QRectF(self.margin_left, self.margin_top, w, h)

    def _transform_y(self, y: float) -> float:
        if not self.symlog_y:
            return y
        linthresh = 0.5
        if abs(y) <= linthresh:
            return y
        sign = 1.0 if y > 0 else -1.0
        return sign * (linthresh + math.log10(abs(y) / linthresh))

    def _inv_transform_y(self, ty: float) -> float:
        if not self.symlog_y:
            return ty
        linthresh = 0.5
        if abs(ty) <= linthresh:
            return ty
        sign = 1.0 if ty > 0 else -1.0
        return sign * linthresh * (10.0 ** (abs(ty) - linthresh))

    def _y_bounds(self, sc: AScale):
        return self._transform_y(sc.y_min), self._transform_y(sc.y_max)

    def _data_to_screen(self, x: float, y: float, rect: QRectF, sc: AScale) -> QPointF:
        ty = self._transform_y(y)
        ty_min, ty_max = self._y_bounds(sc)
        sx = rect.left() + (x - sc.x_min) / max(sc.x_max - sc.x_min, 1e-9) * rect.width()
        sy = rect.bottom() - (ty - ty_min) / max(ty_max - ty_min, 1e-9) * rect.height()
        return QPointF(sx, sy)

    def _screen_to_data(self, pos: QPointF, rect: QRectF, sc: AScale):
        ty_min, ty_max = self._y_bounds(sc)
        x = sc.x_min + (pos.x() - rect.left()) / rect.width() * (sc.x_max - sc.x_min)
        ty = ty_min + (rect.bottom() - pos.y()) / rect.height() * (ty_max - ty_min)
        return x, self._inv_transform_y(ty)

    # --------------------------------------------------------------------------
    # 마우스 인터랙션
    # --------------------------------------------------------------------------
    def mouseMoveEvent(self, event):
        self.hover_pos = event.position()
        if self.is_panning and self.pkt and self.pan_start_pos is not None:
            rect = self._plot_rect()
            x0, x1 = self.pan_start_range
            dx_px = event.position().x() - self.pan_start_pos.x()
            dx_data = -dx_px / rect.width() * (x1 - x0)
            if self.on_view_changed:
                self.on_view_changed(x0 + dx_data, x1 + dx_data, False)
        self.update()

    def leaveEvent(self, event):
        self.hover_pos = None
        self.is_panning = False
        self.update()

    def mousePressEvent(self, event):
        if not self.pkt:
            return
        rect = self._plot_rect()
        pos = event.position()
        if not rect.contains(pos):
            return

        sc = self.pkt["scale"]
        dx, _ = self._screen_to_data(pos, rect, sc)
        mods = event.modifiers()

        if event.button() == Qt.MouseButton.LeftButton and (mods & Qt.KeyboardModifier.ShiftModifier):
            if self.on_point_picked:
                self.on_point_picked("t", dx)
            return

        if event.button() == Qt.MouseButton.LeftButton and (mods & Qt.KeyboardModifier.ControlModifier):
            fy = self.pkt["eval_fn"](dx)
            if math.isfinite(fy):
                if len(self.secant_pts) >= 2:
                    self.secant_pts.clear()
                self.secant_pts.append((dx, fy))
                if len(self.secant_pts) == 2 and self.on_point_picked:
                    self.on_point_picked("secant", self.secant_pts)
                self.update()
            return

        if event.button() == Qt.MouseButton.LeftButton and (mods & Qt.KeyboardModifier.AltModifier):
            if self.on_point_picked:
                self.on_point_picked("ab", dx)
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.is_panning = True
            self.pan_start_pos = pos
            self.pan_start_range = (sc.x_min, sc.x_max)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.is_panning:
            self.is_panning = False
            if self.pkt and self.on_view_changed:
                sc = self.pkt["scale"]
                self.on_view_changed(sc.x_min, sc.x_max, True)

    def wheelEvent(self, event):
        if not self.pkt:
            return
        rect = self._plot_rect()
        pos = event.position()
        if not rect.contains(pos):
            return

        sc = self.pkt["scale"]
        cx, _ = self._screen_to_data(pos, rect, sc)
        factor = 0.85 if event.angleDelta().y() > 0 else 1.18
        new_min = cx - (cx - sc.x_min) * factor
        new_max = cx + (sc.x_max - cx) * factor
        if new_max - new_min > 1e-4 and self.on_view_changed:
            self.on_view_changed(new_min, new_max, True)

    # --------------------------------------------------------------------------
    # 메인 페인팅 파이프라인
    # --------------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        bg_col = QColor("#181a1f") if self.dark_mode else QColor("#ffffff")
        fg_col = QColor("#f3f4f6") if self.dark_mode else QColor("#111827")
        painter.fillRect(self.rect(), bg_col)

        if not self.pkt:
            painter.setPen(QColor("#6b7280") if self.dark_mode else QColor("#9ca3af"))
            painter.setFont(QFont("Malgun Gothic", 10))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "상단에서 수식을 입력한 뒤 [수식 분석 및 렌더링] 버튼을 눌러주세요.",
            )
            return

        rect = self._plot_rect()
        sc = self.pkt["scale"]
        x_span = max(abs(sc.x_max - sc.x_min), 1.0)
        y_span = max(abs(sc.y_max - sc.y_min), 1.0)

        # 1. 상단 수식 및 엔진 타이틀 바
        painter.setPen(fg_col)
        painter.setFont(QFont("Malgun Gothic", 10, QFont.Weight.Bold))
        period_str = (
            f"  |  주기: {self.pkt['period_label']}"
            if self.pkt["period_label"] != "None"
            else ""
        )
        header = f"[{self.pkt['engine']}]  LaTeX: {self.pkt['f_latex']}{period_str}"
        painter.drawText(
            QRectF(self.margin_left, 8, rect.width(), 30),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            header,
        )

        # 2. 좌표축 및 그리드 렌더링
        self._draw_grid_and_axes(painter, rect, sc)

        painter.save()
        painter.setClipRect(rect)

        # 3. 정적분 영역 채우기
        if self.show_integral and len(self.int_xs) > 1:
            self._draw_integral_area(painter, rect, sc, y_span)

        # 4. 점근선 렌더링
        if self.show_asymptotes:
            self._draw_asymptotes(painter, rect, sc, y_span)

        # 5. 함수 곡선 f(x), f'(x), g(x)
        self._draw_curve(
            painter, self.pkt["x"], self.pkt["y"], rect, sc, y_span, "#2196f3", 2.5, Qt.PenStyle.SolidLine
        )
        if self.show_derivative:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["dy"], rect, sc, y_span, "#ff9800", 1.6, Qt.PenStyle.DashLine
            )
        if self.pkt["yg"] is not None:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["yg"], rect, sc, y_span, "#ab47bc", 2.0, Qt.PenStyle.DashDotLine
            )

        # 6. 특징점 및 라벨 충돌 회피 렌더링
        if self.show_keypoints:
            self._draw_keypoints(painter, rect, sc)

        # 7. 선택된 두 점을 잇는 할선(Secant Line)
        self._draw_secant_overlay(painter, rect, sc, y_span)

        # 8. 10대 파생함수 PIP 서브캔버스 & 메인 오버레이
        if self.show_pip:
            pip_w = min(340.0, rect.width() * 0.34)
            pip_h = min(220.0, rect.height() * 0.36)
            pip_rect = QRectF(rect.right() - pip_w - 12, rect.bottom() - pip_h - 12, pip_w, pip_h)
            self._render_pip_and_overlay(painter, rect, pip_rect, sc, x_span, y_span)

        # 9. 마우스 호버 십자선
        if self.hover_pos and rect.contains(self.hover_pos):
            painter.setPen(QPen(QColor("#888888"), 1.0, Qt.PenStyle.DotLine))
            painter.drawLine(QPointF(self.hover_pos.x(), rect.top()), QPointF(self.hover_pos.x(), rect.bottom()))
            painter.drawLine(QPointF(rect.left(), self.hover_pos.y()), QPointF(rect.right(), self.hover_pos.y()))

        painter.restore()

        # 10. 외곽 테두리, HUD, 범례, 하단 도움말/좌표
        border_col = QColor("#4b5563") if self.dark_mode else QColor("#333333")
        painter.setPen(QPen(border_col, 1.2))
        painter.drawRect(rect)

        if self.show_integral:
            self._draw_integral_info_box(painter, rect)
        self._draw_legend_box(painter, rect)

        painter.setPen(QColor("#9ca3af") if self.dark_mode else QColor("#4b5563"))
        painter.setFont(QFont("Malgun Gothic", 8))
        painter.drawText(
            QRectF(rect.left(), rect.bottom() + 24, rect.width() - 220, 20),
            Qt.AlignmentFlag.AlignLeft,
            "조작: 드래그(이동) | 휠(줌) | Shift+클릭(기준점 t) | Alt+클릭(적분 [a,b]) | Ctrl+클릭 2회(할선·교점)",
        )

        if self.hover_pos and rect.contains(self.hover_pos):
            dx, dy = self._screen_to_data(self.hover_pos, rect, sc)
            painter.setFont(QFont("Consolas", 9))
            painter.drawText(
                QRectF(rect.right() - 210, rect.bottom() + 24, 210, 20),
                Qt.AlignmentFlag.AlignRight,
                f"x = {dx:.4f}, y = {dy:.4f}",
            )

    def _draw_grid_and_axes(self, painter: QPainter, rect: QRectF, sc: AScale):
        painter.setFont(QFont("Consolas", 8))
        x_step = sc.x_tick_step if sc.x_tick_step > 0 else (sc.x_max - sc.x_min) / 8.0
        y_step = sc.y_tick_step if sc.y_tick_step > 0 else (sc.y_max - sc.y_min) / 8.0

        grid_col = QColor("#2d3139") if self.dark_mode else QColor("#e5e7eb")
        text_col = QColor("#9ca3af") if self.dark_mode else QColor("#4b5563")
        axis_col = QColor("#d1d5db") if self.dark_mode else QColor("#111827")

        grid_pen = QPen(grid_col, 1.0, Qt.PenStyle.DotLine)

        start_kx = math.ceil(sc.x_min / x_step)
        end_kx = math.floor(sc.x_max / x_step)
        for k in range(start_kx, end_kx + 1):
            xv = k * x_step
            pt = self._data_to_screen(xv, 0, rect, sc)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))

            painter.setPen(text_col)
            lbl = format_pi_tick(xv) if sc.resolved_pi_x else (f"{xv:.3g}" if abs(xv) > 1e-9 else "0")
            painter.drawText(
                QRectF(pt.x() - 32, rect.bottom() + 4, 64, 18),
                Qt.AlignmentFlag.AlignCenter,
                lbl,
            )

        if self.symlog_y:
            y_ticks = [0.0]
            for exp in range(-1, 5):
                val = 0.5 * (10 ** exp)
                if val <= sc.y_max:
                    y_ticks.append(val)
                if -val >= sc.y_min:
                    y_ticks.append(-val)
        else:
            start_ky = math.ceil(sc.y_min / y_step)
            end_ky = math.floor(sc.y_max / y_step)
            y_ticks = [k * y_step for k in range(start_ky, end_ky + 1)]

        for yv in y_ticks:
            pt = self._data_to_screen(0, yv, rect, sc)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(rect.left(), pt.y()), QPointF(rect.right(), pt.y()))

            painter.setPen(text_col)
            lbl = f"{yv:.3g}" if abs(yv) > 1e-9 else "0"
            painter.drawText(
                QRectF(4, pt.y() - 9, self.margin_left - 10, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                lbl,
            )

        painter.setPen(QPen(axis_col, 1.2))
        if sc.x_min <= 0 <= sc.x_max:
            p0 = self._data_to_screen(0, 0, rect, sc)
            painter.drawLine(QPointF(p0.x(), rect.top()), QPointF(p0.x(), rect.bottom()))
        if sc.y_min <= 0 <= sc.y_max:
            p0 = self._data_to_screen(0, 0, rect, sc)
            painter.drawLine(QPointF(rect.left(), p0.y()), QPointF(rect.right(), p0.y()))

    def _draw_curve(self, painter: QPainter, xs, ys, rect: QRectF, sc: AScale, jump_span, color_hex, width, style):
        pen = QPen(QColor(color_hex), width, style)
        painter.setPen(pen)
        path = QPainterPath()
        pen_down = False
        prev_y = None
        limit_y = max(abs(sc.y_min), abs(sc.y_max)) * 12

        for xv, yv in zip(xs, ys):
            if not math.isfinite(xv) or not math.isfinite(yv) or (not self.symlog_y and abs(yv) > limit_y):
                pen_down = False
                prev_y = None
                continue
            if not self.symlog_y and prev_y is not None and abs(yv - prev_y) > jump_span * 1.5:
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
            if not math.isfinite(yv) or (not self.symlog_y and prev_y is not None and abs(yv - prev_y) > y_span * 1.5):
                flush_segment(seg_pts)
                seg_pts = []
                prev_y = None
                if not math.isfinite(yv):
                    continue
            seg_pts.append(self._data_to_screen(xv, yv, rect, sc))
            prev_y = yv
        flush_segment(seg_pts)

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
        placed_boxes = []

        for kp in self.pkt["keypoints"]:
            pt = self._data_to_screen(kp["x"], kp["y"], rect, sc)
            if not rect.contains(pt):
                continue
            _, color_hex, shape = KP_TYPE_STYLES.get(kp["type"], ("특징점", "#000000", "circle"))
            color = QColor(color_hex)

            if shape == "hole":
                painter.setBrush(QBrush(QColor("#181a1f") if self.dark_mode else QColor("#ffffff")))
                painter.setPen(QPen(color, 2.0))
                painter.drawEllipse(pt, r, r)
            else:
                painter.setBrush(QBrush(color))
                painter.setPen(QPen(QColor("#ffffff"), 1.0))
                if shape == "square":
                    painter.drawRect(QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2))
                elif shape == "triangle_up":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.3),
                        QPointF(pt.x() - r * 1.1, pt.y() + r),
                        QPointF(pt.x() + r * 1.1, pt.y() + r),
                    ]))
                elif shape == "triangle_down":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() + r * 1.3),
                        QPointF(pt.x() - r * 1.1, pt.y() - r),
                        QPointF(pt.x() + r * 1.1, pt.y() - r),
                    ]))
                elif shape == "diamond":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.3),
                        QPointF(pt.x() + r * 1.3, pt.y()),
                        QPointF(pt.x(), pt.y() + r * 1.3),
                        QPointF(pt.x() - r * 1.3, pt.y()),
                    ]))
                else:
                    painter.drawEllipse(pt, r, r)

            lbl = kp["label"]
            lbl_w = max(len(lbl) * 6.5, 45)
            offsets = [(7, -18), (7, 6), (-lbl_w - 6, -18), (-lbl_w - 6, 6), (7, -34)]
            chosen_rect = QRectF(pt.x() + 7, pt.y() - 18, lbl_w, 16)
            for ox, oy in offsets:
                cand = QRectF(pt.x() + ox, pt.y() + oy, lbl_w, 16)
                if not any(cand.intersects(b) for b in placed_boxes):
                    chosen_rect = cand
                    break
            placed_boxes.append(chosen_rect)

            painter.setPen(color)
            painter.drawText(chosen_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)

    def _draw_secant_overlay(self, painter: QPainter, rect: QRectF, sc: AScale, y_span):
        if not self.secant_pts:
            return
        for sx, sy in self.secant_pts:
            pt = self._data_to_screen(sx, sy, rect, sc)
            painter.setBrush(QBrush(QColor("#e91e63")))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(pt, 5.5, 5.5)

        if len(self.secant_pts) == 2:
            (x1, y1), (x2, y2) = self.secant_pts
            if abs(x2 - x1) > 1e-9:
                m = (y2 - y1) / (x2 - x1)
                c = y1 - m * x1
                sec_y = m * self.pkt["x"] + c
                self._draw_curve(
                    painter, self.pkt["x"], sec_y, rect, sc, y_span, "#e91e63", 1.8, Qt.PenStyle.DashDotLine
                )

    def _draw_integral_info_box(self, painter: QPainter, rect: QRectF):
        box = QRectF(rect.left() + 12, rect.top() + 12, 245, 52)
        bg = QColor(30, 45, 35, 235) if self.dark_mode else QColor(240, 249, 240, 235)
        fg = QColor("#e5e7eb") if self.dark_mode else QColor("#111827")
        border_col = QColor("#d62728") if self.is_improper_integral else QColor("#2ca02c")

        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(border_col, 1.2))
        painter.drawRoundedRect(box, 6, 6)

        painter.setPen(fg)
        painter.setFont(QFont("Malgun Gothic", 9, QFont.Weight.Bold))
        res_str = "특이 적분 (구간 내 불연속점 포함)" if self.is_improper_integral else f"심프슨 1/3 결과: {self.int_val:.6f}"
        txt = f"정적분 구간: [{self.int_a:.2f}, {self.int_b:.2f}]\n{res_str}"
        painter.drawText(
            box.adjusted(10, 6, -10, -6),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            txt,
        )

    def _draw_legend_box(self, painter: QPainter, rect: QRectF):
        items = [("#2196f3", f"f(x) = {self.pkt['f_expr']}")]
        if self.show_derivative:
            items.append(("#ff9800", "도함수 f'(x)"))
        if self.pkt["yg"] is not None:
            items.append(("#ab47bc", f"g(x) = {self.pkt['g_expr']}"))
        if self.show_asymptotes:
            for a in self.pkt["asymptotes"]:
                if a["confirmed"]:
                    items.append(("#8c564b", f"점근선: {a['equation']}"))

        box_h = 14 + len(items) * 19
        box_w = 230
        box = QRectF(rect.right() - box_w - 12, rect.top() + 12, box_w, box_h)

        bg = QColor(30, 34, 42, 230) if self.dark_mode else QColor(255, 255, 255, 230)
        fg = QColor("#e5e7eb") if self.dark_mode else QColor("#1f2937")
        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(QColor("#4b5563") if self.dark_mode else QColor("#cbd5e1"), 1.0))
        painter.drawRoundedRect(box, 6, 6)

        painter.setFont(QFont("Malgun Gothic", 8))
        for idx, (c_hex, label) in enumerate(items):
            y_pos = box.top() + 16 + idx * 19
            painter.setPen(QPen(QColor(c_hex), 2.2))
            painter.drawLine(QPointF(box.left() + 10, y_pos), QPointF(box.left() + 28, y_pos))
            painter.setPen(fg)
            painter.drawText(
                QRectF(box.left() + 34, y_pos - 9, box_w - 42, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

    # --------------------------------------------------------------------------
    # 10대 파생함수 PIP 서브캔버스
    # --------------------------------------------------------------------------
    def _render_pip_and_overlay(self, painter: QPainter, main_rect: QRectF, pip_rect: QRectF, sc: AScale, x_span, y_span):
        x = self.pkt["x"]
        y = self.pkt["y"]
        dy = self.pkt["dy"]
        d2y = self.pkt["d2y"]
        yg = self.pkt["yg"]
        x_min, x_max = sc.x_min, sc.x_max
        y_min, y_max = sc.y_min, sc.y_max

        t = self.param_t
        n = self.param_n
        idx_t = int(np.clip(round((t - x_min) / max(x_max - x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
        ft = float(y[idx_t]) if math.isfinite(y[idx_t]) else float("nan")
        dft = float(dy[idx_t]) if math.isfinite(dy[idx_t]) else float("nan")
        d2ft = float(d2y[idx_t]) if math.isfinite(d2y[idx_t]) else float("nan")
        mode = self.pip_mode_idx

        if math.isfinite(ft) and math.isfinite(dft):
            tan_y = dft * (x - t) + ft
            self._draw_curve(
                painter, x, tan_y, main_rect, sc, y_span, "#d62728", 1.3, Qt.PenStyle.DashLine
            )
            pt_t = self._data_to_screen(t, ft, main_rect, sc)
            painter.setBrush(QBrush(QColor("#d62728")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(pt_t, 5.0, 5.0)

        pip_x = x
        pip_y = dy
        pip_y2 = None
        pip_title = DERIVATIVE_MODES[mode]

        if mode == 0:
            t_grid = np.linspace(x_min + 0.1, x_max - 0.1, 60)
            s_vals = []
            y_clean = np.nan_to_num(y, nan=0.0)
            for ti in t_grid:
                ii = int(np.clip(round((ti - x_min) / max(x_max - x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
                fti, dfti = float(y_clean[ii]), float(np.nan_to_num(dy[ii], nan=0.0))
                xs = np.linspace(0.0, ti, 40)
                ys_i = np.interp(xs, x, y_clean)
                ts_i = dfti * (xs - ti) + fti
                area = np.trapezoid(np.abs(ys_i - ts_i), xs) if hasattr(np, "trapezoid") else np.trapz(np.abs(ys_i - ts_i), xs)
                s_vals.append(abs(float(area)))
            pip_x, pip_y = t_grid, np.array(s_vals)

        elif mode == 1:
            dx = x[1] - x[0]
            cum = np.cumsum(np.nan_to_num(y, nan=0.0)) * dx
            pip_y = cum - cum[idx_t]

        elif mode == 2:
            with np.errstate(divide="ignore", invalid="ignore"):
                xi = x - y / dy
                yi = y - x * dy
                pip_y = 0.5 * np.abs(xi * yi)
                pip_y[pip_y > 300] = np.nan

        elif mode == 3:
            if yg is not None:
                pip_y = np.array([self.pkt["eval_fn"](float(gv)) if math.isfinite(gv) else np.nan for gv in yg])

        elif mode == 4:
            pip_y = dy
            pip_y2 = d2y

        elif mode == 5:
            b_pt = self.int_b if abs(self.int_b - t) > 0.2 else min(x_max, t + 1.5)
            fb = self.pkt["eval_fn"](b_pt)
            if math.isfinite(fb) and math.isfinite(ft) and abs(b_pt - t) > 1e-6:
                mvt_slope = (fb - ft) / (b_pt - t)
                sec_y = mvt_slope * (x - t) + ft
                self._draw_curve(painter, x, sec_y, main_rect, sc, y_span, "#009688", 1.5, Qt.PenStyle.DashDotLine)
                pip_y = np.abs(dy - mvt_slope)
                pip_y2 = np.zeros_like(x)
            else:
                pip_y = dy

        elif mode == 6:
            dx = x[1] - x[0]
            s_cum = np.cumsum(np.sqrt(1.0 + np.nan_to_num(dy, nan=0.0) ** 2)) * dx
            pip_y = np.abs(s_cum - s_cum[idx_t])
            pip_y2 = np.sqrt((x - t) ** 2 + (y - (ft if math.isfinite(ft) else 0.0)) ** 2)

        elif mode == 7:
            xk = t
            xs_nr = [0.0]
            ys_nr = [abs(ft) if math.isfinite(ft) else 0.0]
            for step in range(1, max(n * 2, 8) + 1):
                fxk = self.pkt["eval_fn"](xk)
                dfxk = self.pkt["eval_df_fn"](xk)
                if not math.isfinite(fxk) or not math.isfinite(dfxk) or abs(dfxk) < 1e-8:
                    break
                xk = xk - fxk / dfxk
                fx_next = self.pkt["eval_fn"](xk)
                if not math.isfinite(fx_next):
                    break
                xs_nr.append(float(step))
                ys_nr.append(abs(fx_next))
            pip_x = np.array(xs_nr if len(xs_nr) > 1 else [0.0, 1.0])
            pip_y = np.array(ys_nr if len(ys_nr) > 1 else [ys_nr[0], ys_nr[0]])

        elif mode == 8:
            if math.isfinite(ft):
                h = max((x_max - x_min) / 160.0, 2e-2)
                coeffs = [ft]
                for k in range(1, min(n, 7) + 1):
                    dk = 0.0
                    valid_k = True
                    for j in range(k + 1):
                        sign = -1.0 if (j % 2 == 1) else 1.0
                        val_j = self.pkt["eval_fn"](t + (k / 2.0 - j) * h)
                        if not math.isfinite(val_j):
                            valid_k = False
                            break
                        dk += sign * math.comb(k, j) * val_j
                    if not valid_k:
                        break
                    dk /= (h ** k)
                    coeffs.append(dk / math.factorial(k))

                dx_arr = x - t
                taylor_y = np.zeros_like(x)
                for c_k in reversed(coeffs):
                    taylor_y = taylor_y * dx_arr + c_k

                self._draw_curve(painter, x, taylor_y, main_rect, sc, y_span, "#00bcd4", 1.7, Qt.PenStyle.DashLine)
                pip_y = np.abs(y - taylor_y)
            else:
                pip_y = np.full_like(x, np.nan)

        elif mode == 9:
            # 역함수 y=x 대칭 투영 시 X축 방향 점프 기준(x_span) 적용
            self._draw_curve(painter, y, x, main_rect, sc, x_span, "#26a69a", 1.6, Qt.PenStyle.DotLine)
            if math.isfinite(ft) and math.isfinite(dft) and math.isfinite(d2ft):
                denom = (1.0 + dft ** 2) ** 1.5
                kappa_t = abs(d2ft) / denom if denom > 1e-8 else 0.0
                if kappa_t > 1e-4 and abs(d2ft) > 1e-8:
                    R = 1.0 / kappa_t
                    cx = t - (dft * (1.0 + dft ** 2)) / d2ft
                    cy = ft + (1.0 + dft ** 2) / d2ft
                    c_pt = self._data_to_screen(cx, cy, main_rect, sc)
                    rx = R / max(x_max - x_min, 1e-9) * main_rect.width()
                    ry = R / max(y_max - y_min, 1e-9) * main_rect.height()
                    painter.setPen(QPen(QColor("#2ca02c"), 1.8))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(c_pt, rx, ry)
            pip_y = np.abs(d2y) / ((1.0 + dy ** 2) ** 1.5)

        valid_py = pip_y[np.isfinite(pip_y)]
        if len(valid_py) > 0:
            plo, phi = float(np.percentile(valid_py, 2)), float(np.percentile(valid_py, 98))
            if abs(phi - plo) < 1e-6:
                plo -= 1.0
                phi += 1.0
            ppad = (phi - plo) * 0.18
            py_min, py_max = plo - ppad, phi + ppad
        else:
            py_min, py_max = -5.0, 5.0

        px_min, px_max = float(pip_x[0]), float(pip_x[-1])
        if abs(px_max - px_min) < 1e-9:
            px_max = px_min + 1.0

        pip_sc = AScale(
            x_min=px_min,
            x_max=px_max,
            y_min=py_min,
            y_max=py_max,
            x_tick_step=(px_max - px_min) / 4.0,
            y_tick_step=(py_max - py_min) / 4.0,
            resolved_pi_x=0,
            is_1to1_locked=0,
        )

        painter.save()
        pip_bg = QColor("#20242c") if self.dark_mode else QColor("#fafcff")
        painter.fillRect(pip_rect, pip_bg)
        painter.setPen(QPen(QColor("#60a5fa") if self.dark_mode else QColor("#94a3b8"), 1.4))
        painter.drawRect(pip_rect)
        painter.setClipRect(pip_rect)

        py_span = max(abs(py_max - py_min), 1.0)
        self._draw_curve(painter, pip_x, pip_y, pip_rect, pip_sc, py_span, "#2ca02c", 2.0, Qt.PenStyle.SolidLine)
        if pip_y2 is not None:
            self._draw_curve(painter, pip_x, pip_y2, pip_rect, pip_sc, py_span, "#ab47bc", 1.5, Qt.PenStyle.DashLine)

        if mode != 7 and px_min <= t <= px_max:
            tx = self._data_to_screen(t, py_min, pip_rect, pip_sc).x()
            painter.setPen(QPen(QColor("#d62728"), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(tx, pip_rect.top()), QPointF(tx, pip_rect.bottom()))

        painter.setPen(QColor("#93c5fd") if self.dark_mode else QColor("#1e3a8a"))
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        painter.drawText(QPointF(pip_rect.left() + 8, pip_rect.top() + 16), f"PIP: {pip_title}")
        painter.restore()


# ==============================================================================
# 5. PyQt6 통합 메인 윈도우
# ==============================================================================
class CalcTechMainWindow(QMainWindow):

    def __init__(self, engine: CalcTechEngine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("CalcTech 통합 미적분·점근선·파생함수 분석 워크벤치 (PyQt6)")
        self.resize(1400, 860)

        self.x_min = -5.0
        self.x_max = 6.0
        self.default_a = 1.6
        self.default_b = 4.35
        self._ab_toggle_next = "a"

        self._init_ui()
        # 슬라이더 위치와 초기 라벨 값을 x_min/x_max 기준으로 동기화
        self.slider_t.setValue(self._val_to_slider(2.15))
        self.slider_a.setValue(self._val_to_slider(self.default_a))
        self.slider_b.setValue(self._val_to_slider(self.default_b))
        self._on_slider_changed()

        self.report_box.setPlainText("대기 중: [수식 분석 및 렌더링] 버튼을 누르면 분석 결과가 표시됩니다.")

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(6)

        # 1. 상단 수식 및 범위 입력 바
        top_bar = QHBoxLayout()
        self.edit_f = QLineEdit("(x^2 - 2*x + 2) / (x - 1)")
        self.edit_f.returnPressed.connect(lambda: self.analyze_formula())

        self.edit_g = QLineEdit("x + 1")
        self.edit_g.setPlaceholderText("선택 사항 (교점/합성)")
        self.edit_g.returnPressed.connect(lambda: self.analyze_formula())

        self.edit_xmin = QLineEdit("-5.0")
        self.edit_xmin.setMaximumWidth(62)
        self.edit_xmax = QLineEdit("6.0")
        self.edit_xmax.setMaximumWidth(62)

        btn_run = QPushButton("수식 분석 및 렌더링")
        btn_run.setStyleSheet("background-color: #1f77b4; color: white; font-weight: bold; padding: 6px 14px;")
        btn_run.clicked.connect(lambda: self.analyze_formula())

        btn_clear = QPushButton("캔버스 비우기")
        btn_clear.setStyleSheet("padding: 6px 12px;")
        btn_clear.clicked.connect(self._clear_workspace)

        top_bar.addWidget(QLabel("주함수 f(x):"))
        top_bar.addWidget(self.edit_f, stretch=2)
        top_bar.addWidget(QLabel("보조함수 g(x):"))
        top_bar.addWidget(self.edit_g, stretch=1)
        top_bar.addWidget(QLabel("x 범위:"))
        top_bar.addWidget(self.edit_xmin)
        top_bar.addWidget(QLabel("~"))
        top_bar.addWidget(self.edit_xmax)
        top_bar.addWidget(btn_run)
        top_bar.addWidget(btn_clear)
        root_layout.addLayout(top_bar)

        # 2. 레이어 & 스케일 & 테마 토글 바
        toggle_bar = QHBoxLayout()
        self.chk_deriv = QCheckBox("도함수 f'(x)")
        self.chk_deriv.setChecked(True)
        self.chk_asymp = QCheckBox("점근선")
        self.chk_asymp.setChecked(True)
        self.chk_kp = QCheckBox("특징점")
        self.chk_kp.setChecked(True)
        self.chk_int = QCheckBox("정적분 영역")
        self.chk_int.setChecked(True)
        self.chk_pip = QCheckBox("PIP 서브캔버스")
        self.chk_pip.setChecked(True)
        self.chk_pi = QCheckBox("X축 π 분수 눈금")
        self.chk_pi.setChecked(False)
        self.chk_symlog = QCheckBox("Y축 SymLog 스케일")
        self.chk_symlog.setChecked(False)
        self.chk_dark = QCheckBox("다크 테마")
        self.chk_dark.setChecked(False)

        for chk in (
            self.chk_deriv,
            self.chk_asymp,
            self.chk_kp,
            self.chk_int,
            self.chk_pip,
            self.chk_symlog,
            self.chk_dark,
        ):
            chk.toggled.connect(self._on_toggle_options)
            toggle_bar.addWidget(chk)

        self.chk_pi.toggled.connect(lambda: self.analyze_formula() if self.canvas.pkt else None)
        toggle_bar.addWidget(self.chk_pi)
        toggle_bar.addStretch()
        root_layout.addLayout(toggle_bar)

        # 3. 중앙 스플리터
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.canvas = CalcTechIntegratedCanvas(
            on_point_picked=self._on_canvas_point_picked,
            on_view_changed=self._on_canvas_view_changed,
        )
        splitter.addWidget(self.canvas)

        side_panel = QWidget()
        side_panel.setMaximumWidth(370)
        side_layout = QVBoxLayout(side_panel)
        side_layout.setContentsMargins(4, 0, 0, 0)

        # 10대 파생함수 PIP 제어
        grp_pip = QGroupBox("10대 파생함수 PIP 서브캔버스")
        pip_form = QFormLayout(grp_pip)
        self.combo_pip = QComboBox()
        self.combo_pip.addItems(DERIVATIVE_MODES)
        self.combo_pip.currentIndexChanged.connect(self._on_slider_changed)
        pip_form.addRow("파생 모드:", self.combo_pip)

        self.slider_t = QSlider(Qt.Orientation.Horizontal)
        self.slider_t.setRange(0, 1000)
        self.lbl_t = QLabel("기준점 t = 2.15")
        self.slider_t.valueChanged.connect(self._on_slider_changed)
        pip_form.addRow(self.lbl_t, self.slider_t)

        self.slider_n = QSlider(Qt.Orientation.Horizontal)
        self.slider_n.setRange(1, 10)
        self.slider_n.setValue(4)
        self.lbl_n = QLabel("차수/반복 n = 4")
        self.slider_n.valueChanged.connect(self._on_slider_changed)
        pip_form.addRow(self.lbl_n, self.slider_n)
        side_layout.addWidget(grp_pip)

        # 정적분 [a, b] 제어
        grp_int = QGroupBox("정적분 구간 [a, b] 제어")
        int_form = QFormLayout(grp_int)
        self.slider_a = QSlider(Qt.Orientation.Horizontal)
        self.slider_a.setRange(0, 1000)
        self.lbl_a = QLabel("시작점 a = 1.60")
        self.slider_a.valueChanged.connect(self._on_slider_changed)
        int_form.addRow(self.lbl_a, self.slider_a)

        self.slider_b = QSlider(Qt.Orientation.Horizontal)
        self.slider_b.setRange(0, 1000)
        self.lbl_b = QLabel("끝점 b = 4.35")
        self.slider_b.valueChanged.connect(self._on_slider_changed)
        int_form.addRow(self.lbl_b, self.slider_b)

        btn_reset = QPushButton("적분 구간 초기화")
        btn_reset.clicked.connect(self._reset_sliders)
        int_form.addRow(btn_reset)
        side_layout.addWidget(grp_int)

        # 통합 분석 리포트
        grp_report = QGroupBox("수식 · 특징점 · 할선 분석 리포트")
        rep_layout = QVBoxLayout(grp_report)
        self.report_box = QTextEdit()
        self.report_box.setReadOnly(True)
        rep_layout.addWidget(self.report_box)
        side_layout.addWidget(grp_report, stretch=1)

        splitter.addWidget(side_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        root_layout.addWidget(splitter, stretch=1)

    def _clear_workspace(self):
        self.canvas.clear_canvas()
        self.report_box.setPlainText("캔버스가 초기화되었습니다. [수식 분석 및 렌더링] 버튼을 눌러주세요.")

    def _val_to_slider(self, val: float) -> int:
        ratio = (val - self.x_min) / max(self.x_max - self.x_min, 1e-9)
        return int(round(max(0.0, min(1.0, ratio)) * 1000))

    def _slider_to_x(self, slider_val: int) -> float:
        return self.x_min + (self.x_max - self.x_min) * (slider_val / 1000.0)

    def analyze_formula(self, init_a=None, init_b=None):
        f_expr = self.edit_f.text().strip()
        g_expr = self.edit_g.text().strip() or None
        try:
            x_min = float(self.edit_xmin.text())
            x_max = float(self.edit_xmax.text())
            if x_max <= x_min:
                raise ValueError("x 최댓값이 최솟값보다 커야 합니다.")
        except ValueError as e:
            QMessageBox.warning(self, "입력 오류", str(e))
            return

        try:
            pkt = self.engine.run_pipeline(
                f_expr=f_expr,
                g_expr=g_expr,
                x_range=(x_min, x_max),
                canvas_width_px=max(self.canvas.width(), 800),
                pi_mode=self.chk_pi.isChecked(),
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

        for sl, val in ((self.slider_a, init_a), (self.slider_b, init_b)):
            sl.blockSignals(True)
            sl.setValue(self._val_to_slider(val))
            sl.blockSignals(False)

        self.canvas.set_packet(pkt, init_a, init_b)
        self._update_report(pkt)
        self._on_slider_changed()

    def _on_slider_changed(self):
        t = self._slider_to_x(self.slider_t.value())
        n = self.slider_n.value()
        a = self._slider_to_x(self.slider_a.value())
        b = self._slider_to_x(self.slider_b.value())

        self.lbl_t.setText(f"기준점 t = {t:.2f}")
        self.lbl_n.setText(f"차수/반복 n = {n}")
        self.lbl_a.setText(f"시작점 a = {a:.2f}")
        self.lbl_b.setText(f"끝점 b = {b:.2f}")

        self.canvas.set_params(self.combo_pip.currentIndex(), t, n, a, b)

    def _reset_sliders(self):
        self.slider_a.setValue(self._val_to_slider(self.default_a))
        self.slider_b.setValue(self._val_to_slider(self.default_b))

    def _on_toggle_options(self):
        self.canvas.show_derivative = self.chk_deriv.isChecked()
        self.canvas.show_asymptotes = self.chk_asymp.isChecked()
        self.canvas.show_keypoints = self.chk_kp.isChecked()
        self.canvas.show_integral = self.chk_int.isChecked()
        self.canvas.show_pip = self.chk_pip.isChecked()
        self.canvas.symlog_y = self.chk_symlog.isChecked()
        self.canvas.dark_mode = self.chk_dark.isChecked()
        self.canvas.update()

    def _on_canvas_view_changed(self, new_min: float, new_max: float, reanalyze: bool):
        self.x_min, self.x_max = new_min, new_max
        self.edit_xmin.setText(f"{new_min:.3f}")
        self.edit_xmax.setText(f"{new_max:.3f}")
        if reanalyze:
            cur_a = self._slider_to_x(self.slider_a.value())
            cur_b = self._slider_to_x(self.slider_b.value())
            self.analyze_formula(init_a=cur_a, init_b=cur_b)
        elif self.canvas.pkt:
            sc = self.canvas.pkt["scale"]
            sc.x_min = new_min
            sc.x_max = new_max
            self.canvas.update()

    def _on_canvas_point_picked(self, kind: str, payload):
        if kind == "t":
            self.slider_t.setValue(self._val_to_slider(payload))
        elif kind == "ab":
            if self._ab_toggle_next == "a":
                self.slider_a.setValue(self._val_to_slider(payload))
                self._ab_toggle_next = "b"
            else:
                self.slider_b.setValue(self._val_to_slider(payload))
                self._ab_toggle_next = "a"
        elif kind == "secant" and self.canvas.pkt:
            (x1, y1), (x2, y2) = payload
            if abs(x2 - x1) < 1e-9:
                return
            m = (y2 - y1) / (x2 - x1)
            c = y1 - m * x1
            pkt = self.canvas.pkt
            xs = pkt["x"]
            diff = pkt["y"] - (m * xs + c)
            roots = []
            for i in range(len(xs) - 1):
                if np.isfinite(diff[i]) and np.isfinite(diff[i + 1]) and diff[i] * diff[i + 1] <= 0:
                    rx = 0.5 * (xs[i] + xs[i + 1])
                    if abs(diff[i]) < 2.0 and all(abs(rx - r) > 1e-2 for r in roots):
                        roots.append(rx)

            sec_info = [
                "\n[할선(Secant Line) 분석 결과]",
                f"  - 선택 점 1: ({x1:.4f}, {y1:.4f})",
                f"  - 선택 점 2: ({x2:.4f}, {y2:.4f})",
                f"  - 할선 방정식: y = {m:.4f}x + {c:.4f}",
                "  - 탐지된 교점: " + (", ".join(f"({r:.3f}, {pkt['eval_fn'](r):.3f})" for r in roots) or "없음"),
            ]
            self._update_report(pkt, extra_lines=sec_info)

    def _update_report(self, pkt, extra_lines=None):
        lines = [
            f"● 활성 엔진: {pkt['engine']}",
            f"● LaTeX 변환: {pkt['f_latex']}",
            f"● 탐지된 주기: {pkt['period_label']}",
            "\n[확정 점근선 목록]",
        ]
        if not pkt["asymptotes"]:
            lines.append("  - 탐지된 점근선 없음")
        for a in pkt["asymptotes"]:
            lines.append(f"  - {a['equation']} (확정={a['confirmed']})")

        lines.append("\n[주요 특징점 좌표 (기호 복원)]")
        if not pkt["keypoints"]:
            lines.append("  - 구간 내 특징점 없음")
        for kp in pkt["keypoints"]:
            t_name, _, _ = KP_TYPE_STYLES.get(kp["type"], ("특징점", None, None))
            lines.append(f"  - {t_name}: {kp['label']}")

        if extra_lines:
            lines.extend(extra_lines)

        self.report_box.setPlainText("\n".join(lines))

    def closeEvent(self, event):
        if self.canvas.pkt and "cleanup_fn" in self.canvas.pkt:
            self.canvas.pkt["cleanup_fn"]()
        super().closeEvent(event)


# ==============================================================================
# 6. 애플리케이션 엔트리 포인트
# ==============================================================================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Malgun Gothic", 9))

    engine = CalcTechEngine()
    window = CalcTechMainWindow(engine)
    window.show()
    sys.exit(app.exec())