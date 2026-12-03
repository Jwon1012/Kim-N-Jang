# region 0. 라이브러리 선언부
import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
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
#endregion

# region 1. C 구조체 매핑 ("CalcTech공용두꺼비집.h" 호환)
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
        ("x", c_double),
        ("y", c_double),
        ("type", c_int), # 0:X절편, 1:Y절편, 2:극대, 3:극소, 4:변곡, 5:교점, 6:Hole
        ("source_func", c_int),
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

KP_STYLE = {
    0: ("X절편", QColor("#2ca02c")),
    1: ("Y절편", QColor("#9467bd")),
    2: ("극대", QColor("#d62728")),
    3: ("극소", QColor("#1f77b4")),
    4: ("변곡점", QColor("#ff7f0e")),
    5: ("교점", QColor("#e377c2")),
    6: ("특이점(Hole)", QColor("#666666")),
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
#endregion

# region 2. 무리수·초월수 기호 복원기 (모듈 III format_symbolic_or_decimal 확장)
def restore_symbolic_irrational(val: float, eps: float = 1e-7) -> str:
    if val is None or math.isnan(val) or math.isinf(val):
        return "NaN"
    if abs(val) < eps:
        return "0"

    # 1) 정수
    r_int = round(val)
    if abs(val - r_int) < eps:
        return f"{int(r_int)}"

    # 2) 기약분수 p/q (q <= 100)
    for q in range(2, 101):
        p_dbl = round(val * q)
        if abs(val - p_dbl / q) < eps:
            p = int(p_dbl)
            g = math.gcd(p, q)
            p //= g
            rq = q // g
            return f"{p}" if rq == 1 else f"{p}/{rq}"

    # 3) π 유리수배 (p*π/q)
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
            return (
                f"π/{rq}"
                if p == 1
                else (f"-π/{rq}" if p == -1 else f"{p}π/{rq}")
            )

    # 4) 단순 제곱근 ±√(d)
    sq = val * val
    r_sq = round(sq)
    if 2 <= r_sq <= 200 and abs(sq - r_sq) < eps:
        d = int(r_sq)
        if math.isqrt(d) ** 2 != d:
            return f"{'-' if val < 0 else ''}√({d})"

    # 5) 이차방정식 근의 공식 형태 (p ± √(d)) / q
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

    # 6) 자연상수 e 선형결합 및 ±ln(n)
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
#endregion

# region 3. 분수함수 분모=0 지점 및 비수직 점근선 1차 후보 추출기 (모듈 IV 연동)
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

        # 1) 분모 = 0 해 -> 수직 점근선 후보 x좌표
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

        # 2) 유리함수 다항식 나눗셈 -> 비수직 점근선 1차 후보
        if sym_expr.is_rational_function(x) and den != 1:
            q, r = sp.div(sp.Poly(sp.expand(num), x), sp.Poly(sp.expand(den), x))
            q_expr = sp.simplify(q.as_expr())
            if r != 0 and sp.simplify(q_expr - sym_expr) != 0:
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
# endregion

# region 4. CalcTech 백엔드 엔진 (모듈 I~IV C DLL 우선 로드 + SymPy 자동 폴백)
class CalcTechBackend:

    def __init__(self):
        self.lib = None
        self._try_load_c_library()

    def _try_load_c_library(self):
        c_sources = ["모듈I.c", "모듈II.c", "모듈III.c", "모듈IV.c"]
        is_win = platform.system() == "Windows"
        lib_name = "CalctechCProject.dll" if is_win else "./libcalctech.so"

        try:
            if not os.path.exists(lib_name) and all(os.path.exists(s) for s in c_sources):
                cmd = ["gcc", "-O2", "-shared", "-fPIC", *c_sources, "-o", lib_name]
                if not is_win:
                    cmd.append("-lm")
                subprocess.run(cmd, check=True)

            if os.path.exists(lib_name):
                self.lib = ctypes.CDLL(os.path.abspath(lib_name))
                self._bind_c_functions()
        except Exception as e:
            print(f"[안내] C 공유 라이브러리 로드 생략(Python/SymPy 엔진으로 동작): {e}")
            self.lib = None

    def _bind_c_functions(self):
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

    def analyze(self, f_expr: str, g_expr: str, x_min: float, x_max: float, num_pts: int = 1200):
        # C 엔진이 로드된 경우 모듈 I~IV 전체 파이프라인 실행
        if self.lib is not None:
            return self._analyze_with_c(f_expr, g_expr, x_min, x_max, num_pts)
        return self._analyze_with_sympy(f_expr, g_expr, x_min, x_max, num_pts)

    def _analyze_with_c(self, f_expr, g_expr, x_min, x_max, num_pts):
        f_root = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
        if not f_root:
            raise ValueError(f"모듈 I 수식 파싱 실패: {f_expr}")
        g_root = (
            self.lib.calctech_parse_formula(g_expr.encode("utf-8"))
            if g_expr.strip()
            else None
        )

        latex_buf = ctypes.create_string_buffer(512)
        self.lib.ast_to_latex(f_root, latex_buf, 512)
        f_latex = latex_buf.value.decode("utf-8", errors="replace")

        try:
            c_dbl_p = POINTER(c_double)
            x_arr = np.zeros(num_pts, dtype=np.float64)
            y_arr = np.zeros(num_pts, dtype=np.float64)
            dy_arr = np.zeros(num_pts, dtype=np.float64)
            d2y_arr = np.zeros(num_pts, dtype=np.float64)
            int_arr = np.zeros(num_pts, dtype=np.float64)

            self.lib.sample_calculus_arrays(
                f_root,
                x_min,
                x_max,
                num_pts,
                x_arr.ctypes.data_as(c_dbl_p),
                y_arr.ctypes.data_as(c_dbl_p),
                dy_arr.ctypes.data_as(c_dbl_p),
                d2y_arr.ctypes.data_as(c_dbl_p),
                int_arr.ctypes.data_as(c_dbl_p),
            )

            yg_arr = None
            if g_root:
                yg_arr = np.zeros(num_pts, dtype=np.float64)
                self.lib.sample_calculus_arrays(
                    g_root,
                    x_min,
                    x_max,
                    num_pts,
                    None,
                    yg_arr.ctypes.data_as(c_dbl_p),
                    None,
                    None,
                    None,
                )

            opt = ScaleOption(0, 0, True, 8)
            sc = self.lib.compute_dynamic_axis_scale(
                f_root,
                g_root,
                x_min,
                x_max,
                y_arr.ctypes.data_as(c_dbl_p),
                yg_arr.ctypes.data_as(c_dbl_p) if yg_arr is not None else None,
                num_pts,
                ctypes.byref(opt),
            )

            p_buf = ctypes.create_string_buffer(64)
            self.lib.detect_function_period(f_root, abs(x_max - x_min) * 2.0, p_buf, 64)
            period_label = p_buf.value.decode("utf-8", errors="replace")

            kp_buf = (GraphKeyPoint * 64)()
            kp_cnt = self.lib.extract_graph_keypoints(f_root, g_root, x_min, x_max, kp_buf, 64)
            keypoints = [
                {
                    "type": kp_buf[i].type,
                    "x": kp_buf[i].x,
                    "y": kp_buf[i].y,
                    "label": kp_buf[i].label.decode("utf-8", errors="replace"),
                }
                for i in range(kp_cnt)
            ]

            vert_cands, nv_rhs, nv_types = extract_rational_asymptote_candidates(f_expr)
            vert_xs = [v["x_val"] for v in vert_cands]
            c_vert = (c_double * len(vert_xs))(*vert_xs) if vert_xs else None
            c_nv_e = (c_char_p * len(nv_rhs))(*[s.encode("utf-8") for s in nv_rhs]) if nv_rhs else None
            c_nv_t = (c_int * len(nv_types))(*nv_types) if nv_types else None

            asymp_buf = (GAsymp * 32)()
            a_cnt = self.lib.calctech_analyze_asymptotes(
                f_root,
                x_min,
                x_max,
                1000,
                c_vert,
                len(vert_xs),
                c_nv_e,
                c_nv_t,
                len(nv_rhs),
                asymp_buf,
                32,
            )

            asymptotes = []
            for i in range(a_cnt):
                eq_str = asymp_buf[i].equation.decode("utf-8", errors="replace")
                a_type = asymp_buf[i].type
                curve_y = None
                if a_type in (2, 3) and "=" in eq_str:
                    rhs = eq_str.split("=", 1)[1].strip()
                    c_ast = self.lib.calctech_parse_formula(rhs.encode("utf-8"))
                    if c_ast:
                        curve_y = np.array(
                            [self.lib.eval_ast(c_ast, float(xv)) for xv in x_arr], dtype=float
                        )
                        self.lib.free_ast(c_ast)
                asymptotes.append({
                    "type": a_type,
                    "value": asymp_buf[i].value,
                    "confirmed": asymp_buf[i].is_confirmed,
                    "equation": eq_str,
                    "curve_y": curve_y,
                })

            def eval_fn(xv):
                ft = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
                if not ft:
                    return float("nan")
                v = self.lib.eval_ast(ft, float(xv))
                self.lib.free_ast(ft)
                return v

            def int_fn(a, b):
                ft = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
                if not ft:
                    return float("nan")
                v = self.lib.num_integrate(ft, float(a), float(b), 1000)
                self.lib.free_ast(ft)
                return v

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
                "y_min": sc.y_min,
                "y_max": sc.y_max,
                "period_label": period_label,
                "keypoints": keypoints,
                "asymptotes": asymptotes,
                "eval_fn": eval_fn,
                "int_fn": int_fn,
            }
        finally:
            self.lib.free_ast(f_root)
            if g_root:
                self.lib.free_ast(g_root)

    def _analyze_with_sympy(self, f_expr, g_expr, x_min, x_max, num_pts):
        if not HAS_SYMPY:
            raise RuntimeError("C DLL이 없고 SymPy도 설치되어 있지 않습니다.")

        x_sym = sp.Symbol("x", real=True)
        f_sym = sp.sympify(f_expr.replace("^", "**"))
        df_sym = sp.diff(f_sym, x_sym)
        d2f_sym = sp.diff(df_sym, x_sym)

        f_np = sp.lambdify(x_sym, f_sym, "numpy")
        df_np = sp.lambdify(x_sym, df_sym, "numpy")
        d2f_np = sp.lambdify(x_sym, d2f_sym, "numpy")

        x_arr = np.linspace(x_min, x_max, num_pts)

        def safe_vec(fn, arr):
            with np.errstate(all="ignore"):
                out = np.asarray(fn(arr), dtype=float)
                if out.ndim == 0:
                    out = np.full_like(arr, float(out))
                out[~np.isfinite(out)] = np.nan
                out[np.abs(out) > 1e4] = np.nan
                return out

        y_arr = safe_vec(f_np, x_arr)
        dy_arr = safe_vec(df_np, x_arr)
        d2y_arr = safe_vec(d2f_np, x_arr)

        yg_arr = None
        g_sym = None
        if g_expr.strip():
            g_sym = sp.sympify(g_expr.replace("^", "**"))
            yg_arr = safe_vec(sp.lambdify(x_sym, g_sym, "numpy"), x_arr)

        valid_y = y_arr[np.isfinite(y_arr)]
        if len(valid_y) > 0:
            lo, hi = np.percentile(valid_y, [3, 97])
            pad = max((hi - lo) * 0.25, 2.0)
            y_min, y_max = float(lo - pad), float(hi + pad)
        else:
            y_min, y_max = -5.0, 5.0

        # 특징점 추출 및 기호 복원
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

        for idx in range(num_pts - 1):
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

        # 점근선 후보 추출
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

        def eval_fn(xv):
            try:
                v = float(f_np(xv))
                return v if math.isfinite(v) else float("nan")
            except Exception:
                return float("nan")

        def int_fn(a, b):
            xs = np.linspace(a, b, 400)
            ys = safe_vec(f_np, xs)
            ys = np.nan_to_num(ys, nan=0.0)
            return float(np.trapezoid(ys, xs) if hasattr(np, "trapezoid") else np.trapz(ys, xs))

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
            "y_min": y_min,
            "y_max": y_max,
            "period_label": "None",
            "keypoints": keypoints,
            "asymptotes": asymptotes,
            "eval_fn": eval_fn,
            "int_fn": int_fn,
        }
# endregion

# region 5. 순수 PyQt6 네이티브 벡터 그래프 & PIP 서브캔버스 위젯
class CalcTechQtCanvas(QWidget):
    """
    Matplotlib 없이 PyQt6 QPainter만으로 메인 좌표평면 + 10대 파생함수 PIP 서브캔버스를
    60fps급 반응속도로 직접 렌더링하는 커스텀 위젯.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(820, 620)
        self.pkt = None
        self.pip_mode_idx = 0
        self.param_t = 1.0
        self.param_n = 4
        self.int_a = -1.5
        self.int_b = 2.0

        # 드래그 가능한 PIP 위치 상태
        self.pip_offset = None          # None이면 우상단 기본 위치
        self.pip_rect_cache = QRectF()
        self.is_dragging_pip = False
        self.drag_start_pos = QPointF()
        self.drag_start_offset = QPointF()

    def set_data(self, pkt):
        self.pkt = pkt
        self.update()

    def set_params(self, mode_idx: int, t: float, n: int, a: float, b: float):
        self.pip_mode_idx = mode_idx
        self.param_t = t
        self.param_n = n
        self.int_a = a
        self.int_b = b
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.pip_rect_cache.contains(event.position()):
            self.is_dragging_pip = True
            self.drag_start_pos = event.position()
            self.drag_start_offset = QPointF(self.pip_rect_cache.topLeft())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.is_dragging_pip:
            delta = event.position() - self.drag_start_pos
            self.pip_offset = self.drag_start_offset + delta
            self.update()
        elif self.pip_rect_cache.contains(event.position()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.is_dragging_pip:
            self.is_dragging_pip = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    @staticmethod
    def _to_screen(x, y, x_min, x_max, y_min, y_max, rect: QRectF) -> QPointF:
        sx = rect.left() + (x - x_min) / (x_max - x_min) * rect.width()
        sy = rect.bottom() - (y - y_min) / (y_max - y_min) * rect.height()
        return QPointF(sx, sy)

    def _draw_curve(self, painter: QPainter, xs, ys, x_min, x_max, y_min, y_max, rect: QRectF, pen: QPen):
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        path = QPainterPath()
        started = False
        y_span = y_max - y_min

        for i in range(len(xs)):
            xv, yv = float(xs[i]), float(ys[i])
            if not math.isfinite(yv) or abs(yv - 0.5 * (y_min + y_max)) > y_span * 4.0:
                started = False
                continue
            pt = self._to_screen(xv, yv, x_min, x_max, y_min, y_max, rect)
            if not started:
                path.moveTo(pt)
                started = True
            else:
                # 수직 점근선 불연속 튐 방지
                if abs(pt.y() - path.currentPosition().y()) > rect.height() * 0.65:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
        painter.drawPath(path)

    def _draw_grid_and_axes(self, painter: QPainter, x_min, x_max, y_min, y_max, rect: QRectF, is_pip=False):
        painter.save()
        painter.fillRect(rect, QColor("#ffffff" if not is_pip else "#fafcff"))
        painter.setPen(QPen(QColor("#b0b8c4"), 1.2 if not is_pip else 1.5))
        painter.drawRect(rect)
        painter.setClipRect(rect)

        # 격자선 (8등분)
        grid_pen = QPen(QColor("#e8ecf2"), 1.0, Qt.PenStyle.DotLine)
        painter.setPen(grid_pen)
        for k in range(1, 8):
            gx = rect.left() + rect.width() * (k / 8.0)
            gy = rect.top() + rect.height() * (k / 8.0)
            painter.drawLine(QPointF(gx, rect.top()), QPointF(gx, rect.bottom()))
            painter.drawLine(QPointF(rect.left(), gy), QPointF(rect.right(), gy))

        # X축, Y축
        axis_pen = QPen(QColor("#222222"), 1.2)
        painter.setPen(axis_pen)
        if y_min <= 0.0 <= y_max:
            p0 = self._to_screen(x_min, 0.0, x_min, x_max, y_min, y_max, rect)
            p1 = self._to_screen(x_max, 0.0, x_min, x_max, y_min, y_max, rect)
            painter.drawLine(p0, p1)
        if x_min <= 0.0 <= x_max:
            p0 = self._to_screen(0.0, y_min, x_min, x_max, y_min, y_max, rect)
            p1 = self._to_screen(0.0, y_max, x_min, x_max, y_min, y_max, rect)
            painter.drawLine(p0, p1)

        # 눈금 숫자
        if not is_pip:
            painter.setPen(QColor("#555555"))
            painter.setFont(QFont("Malgun Gothic", 8))
            for k in range(0, 9, 2):
                xv = x_min + (x_max - x_min) * (k / 8.0)
                sx = rect.left() + rect.width() * (k / 8.0)
                painter.drawText(QPointF(sx - 12, rect.bottom() - 4), f"{xv:.1f}")

                yv = y_min + (y_max - y_min) * (k / 8.0)
                sy = rect.bottom() - rect.height() * (k / 8.0)
                painter.drawText(QPointF(rect.left() + 4, sy - 2), f"{yv:.1f}")

        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#f2f4f8"))

        if self.pkt is None:
            return

        w, h = self.width(), self.height()
        main_rect = QRectF(24, 44, w - 48, h - 64)
        pip_w = min(360.0, main_rect.width() * 0.36)
        pip_h = min(240.0, main_rect.height() * 0.36)

        if self.pip_offset is None:
            px = main_rect.right() - pip_w - 14
            py = main_rect.top() + 14
        else:
            px = max(main_rect.left() + 6, min(self.pip_offset.x(), main_rect.right() - pip_w - 6))
            py = max(main_rect.top() + 6, min(self.pip_offset.y(), main_rect.bottom() - pip_h - 6))
        pip_rect = QRectF(px, py, pip_w, pip_h)
        self.pip_rect_cache = pip_rect
        x = self.pkt["x"]
        y = self.pkt["y"]
        dy = self.pkt["dy"]
        d2y = self.pkt["d2y"]
        yg = self.pkt["yg"]
        x_min, x_max = float(x[0]), float(x[-1])
        y_min, y_max = self.pkt["y_min"], self.pkt["y_max"]

        # 상단 타이틀 바
        painter.setPen(QColor("#111111"))
        painter.setFont(QFont("Malgun Gothic", 11, QFont.Weight.Bold))
        title = (
            f"[{self.pkt['engine']}]  f(x) = {self.pkt['f_expr']}   |   "
            f"LaTeX: {self.pkt['f_latex']}   |   주기: {self.pkt['period_label']}"
        )
        painter.drawText(QPointF(26, 28), title)

        # 1. 메인 좌표평면 배경 및 축
        self._draw_grid_and_axes(painter, x_min, x_max, y_min, y_max, main_rect, is_pip=False)
        painter.save()
        painter.setClipRect(main_rect)

        # 2. 정적분 영역 [a, b] 반투명 폴리곤 채우기 (점근선·불연속 구간 자동 분할)
        a, b = self.int_a, self.int_b
        lo, hi = (a, b) if a <= b else (b, a)
        mask = (x >= lo) & (x <= hi) & np.isfinite(y) & (np.abs(y) < (y_max - y_min) * 3.5)
        indices = np.where(mask)[0]
        if len(indices) > 1:
            fill_col = QColor(44, 160, 44, 65) if a <= b else QColor(214, 39, 40, 65)
            painter.setBrush(QBrush(fill_col))
            painter.setPen(Qt.PenStyle.NoPen)

            splits = [0]
            for k in range(1, len(indices)):
                i_prev, i_curr = indices[k - 1], indices[k]
                if i_curr - i_prev > 1 or (
                    y[i_prev] * y[i_curr] < 0 and abs(y[i_curr] - y[i_prev]) > (y_max - y_min)
                ):
                    splits.append(k)
            splits.append(len(indices))

            for s in range(len(splits) - 1):
                seg = indices[splits[s]:splits[s + 1]]
                if len(seg) < 2:
                    continue
                poly = QPolygonF()
                poly.append(self._to_screen(float(x[seg[0]]), 0.0, x_min, x_max, y_min, y_max, main_rect))
                for idx_i in seg:
                    poly.append(self._to_screen(float(x[idx_i]), float(y[idx_i]), x_min, x_max, y_min, y_max, main_rect))
                poly.append(self._to_screen(float(x[seg[-1]]), 0.0, x_min, x_max, y_min, y_max, main_rect))
                painter.drawPolygon(poly)

        # 3. 점근선 점선 렌더링 (모듈 IV 검증 결과)
        asymp_pen = QPen(QColor("#d62728"), 1.5, Qt.PenStyle.DashDotLine)
        for asymp in self.pkt["asymptotes"]:
            if not asymp["confirmed"]:
                continue
            painter.setPen(asymp_pen)
            if asymp["type"] == 0 and x_min <= asymp["value"] <= x_max:
                p0 = self._to_screen(asymp["value"], y_min, x_min, x_max, y_min, y_max, main_rect)
                p1 = self._to_screen(asymp["value"], y_max, x_min, x_max, y_min, y_max, main_rect)
                painter.drawLine(p0, p1)
            elif asymp["type"] == 1 and y_min <= asymp["value"] <= y_max:
                p0 = self._to_screen(x_min, asymp["value"], x_min, x_max, y_min, y_max, main_rect)
                p1 = self._to_screen(x_max, asymp["value"], x_min, x_max, y_min, y_max, main_rect)
                painter.drawLine(p0, p1)
            elif asymp["curve_y"] is not None:
                self._draw_curve(painter, x, asymp["curve_y"], x_min, x_max, y_min, y_max, main_rect, asymp_pen)

        # 4. 주함수 f(x), 도함수 f'(x), 보조함수 g(x)
        self._draw_curve(painter, x, y, x_min, x_max, y_min, y_max, main_rect, QPen(QColor("#1f77b4"), 2.5))
        self._draw_curve(
            painter, x, dy, x_min, x_max, y_min, y_max, main_rect,
            QPen(QColor("#ff7f0e"), 1.5, Qt.PenStyle.DashLine)
        )
        if yg is not None:
            self._draw_curve(
                painter, x, yg, x_min, x_max, y_min, y_max, main_rect,
                QPen(QColor("#9467bd"), 2.0, Qt.PenStyle.DashDotLine)
            )

        # 5. 특징점 마커 및 기호 라벨 렌더링
        painter.setFont(QFont("Malgun Gothic", 9, QFont.Weight.Bold))
        for kp in self.pkt["keypoints"]:
            kx, ky = kp["x"], kp["y"]
            if not (x_min <= kx <= x_max and y_min <= ky <= y_max):
                continue
            _, col = KP_STYLE.get(kp["type"], ("특징점", QColor("#000000")))
            pt = self._to_screen(kx, ky, x_min, x_max, y_min, y_max, main_rect)
            painter.setPen(QPen(col, 2.0))
            painter.setBrush(QBrush(QColor("#ffffff") if kp["type"] == 6 else col))
            painter.drawEllipse(pt, 4.5, 4.5)
            painter.drawText(QPointF(pt.x() + 7, pt.y() - 5), kp["label"])

        # 6. 좌측 상단 정적분 HUD 박스
        int_val = self.pkt["int_fn"](a, b)
        hud_rect = QRectF(main_rect.left() + 14, main_rect.top() + 14, 240, 54)
        painter.setBrush(QBrush(QColor(240, 249, 240, 235)))
        painter.setPen(QPen(QColor("#2ca02c"), 1.3))
        painter.drawRoundedRect(hud_rect, 6, 6)
        painter.setPen(QColor("#1b5e20"))
        painter.setFont(QFont("Malgun Gothic", 10, QFont.Weight.Bold))
        painter.drawText(
            hud_rect.adjusted(10, 6, -10, -6),
            f"정적분 구간: [{a:.2f}, {b:.2f}]\n심프슨 1/3 결과: {int_val:.6f}",
        )

        # 7. 메인 캔버스 위 파생함수 오버레이 (접선 / 접촉원 등) & PIP 서브캔버스 렌더링
        self._render_pip_and_overlay(painter, main_rect, pip_rect, x, y, dy, d2y, yg, x_min, x_max, y_min, y_max)
        painter.restore()

    def _render_pip_and_overlay(
        self, painter: QPainter, main_rect: QRectF, pip_rect: QRectF,
        x, y, dy, d2y, yg, x_min, x_max, y_min, y_max
    ):
        t = self.param_t
        n = self.param_n
        idx_t = int(np.clip(round((t - x_min) / (x_max - x_min) * (len(x) - 1)), 0, len(x) - 1))
        ft = float(y[idx_t]) if math.isfinite(y[idx_t]) else 0.0
        dft = float(dy[idx_t]) if math.isfinite(dy[idx_t]) else 0.0
        d2ft = float(d2y[idx_t]) if math.isfinite(d2y[idx_t]) else 0.0
        mode = self.pip_mode_idx

        # 메인 캔버스 기준점 t 및 접선 표시
        if math.isfinite(ft):
            tan_y = dft * (x - t) + ft
            self._draw_curve(
                painter, x, tan_y, x_min, x_max, y_min, y_max, main_rect,
                QPen(QColor("#d62728"), 1.4, Qt.PenStyle.DashLine)
            )
            pt_t = self._to_screen(t, ft, x_min, x_max, y_min, y_max, main_rect)
            painter.setBrush(QBrush(QColor("#d62728")))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(pt_t, 5.0, 5.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        # PIP 서브캔버스 데이터 계산
        pip_x = x
        pip_y = dy
        pip_y2 = None
        pip_title = DERIVATIVE_MODES[mode]

        if mode == 0:  # I. 접선 영역 넓이 S(t)
            t_grid = np.linspace(x_min + 0.1, x_max - 0.1, 60)
            s_vals = []
            y_clean = np.where(np.isfinite(y) & (np.abs(y) < 200.0), y, np.nan)
            for ti in t_grid:
                ii = int(np.clip(round((ti - x_min) / (x_max - x_min) * (len(x) - 1)), 0, len(x) - 1))
                fti, dfti = float(y_clean[ii]), float(dy[ii])
                if not math.isfinite(fti) or not math.isfinite(dfti) or abs(dfti) > 100.0:
                    s_vals.append(np.nan)
                    continue
                xs = np.linspace(0.0, ti, 40)
                ys_i = np.interp(xs, x, np.nan_to_num(y_clean, nan=0.0))
                ts_i = dfti * (xs - ti) + fti
                area = np.trapezoid(np.abs(ys_i - ts_i), xs) if hasattr(np, "trapezoid") else np.trapz(np.abs(ys_i - ts_i), xs)
                val_a = abs(float(area))
                s_vals.append(val_a if val_a < 500.0 else np.nan)
            pip_x, pip_y = t_grid, np.array(s_vals)
            t_grid = np.linspace(x_min + 0.1, x_max - 0.1, 60)
            s_vals = []
            for ti in t_grid:
                ii = int(np.clip(round((ti - x_min) / (x_max - x_min) * (len(x) - 1)), 0, len(x) - 1))
                fti, dfti = float(y[ii]), float(dy[ii])
                xs = np.linspace(0.0, ti, 40)
                ys_i = np.interp(xs, x, np.nan_to_num(y, nan=0.0))
                ts_i = dfti * (xs - ti) + fti
                area = np.trapezoid(np.abs(ys_i - ts_i), xs) if hasattr(np, "trapezoid") else np.trapz(np.abs(ys_i - ts_i), xs)
                s_vals.append(abs(float(area)))
            pip_x, pip_y = t_grid, np.array(s_vals)    
        elif mode == 1:  # II. 정적분 변화량 g(x) = ∫_t^x f(u)du
            dx = x[1] - x[0]
            cum = np.cumsum(np.nan_to_num(y, nan=0.0)) * dx
            pip_y = cum - cum[idx_t]  
        elif mode == 2:  # III. 접선과 좌표축 삼각형 넓이
            with np.errstate(divide="ignore", invalid="ignore"):
                xi = x - y / dy
                yi = y - x * dy
                pip_y = 0.5 * np.abs(xi * yi)
                pip_y[pip_y > 300] = np.nan
        elif mode == 3:  # IV. 합성함수 f(g(x))
            if yg is not None:
                pip_y = np.interp(yg, x, np.nan_to_num(y, nan=0.0))
        elif mode == 4:  # V. 연쇄 도함수 f' & f''
            pip_y = dy
            pip_y2 = d2y
        elif mode == 5:  # VI. 평균값 정리 할선 & 경사하강법
            pip_y = y
        elif mode == 6:  # VII. 누적 호의 길이 s(x) vs 현 d(x)
            dx = x[1] - x[0]
            s_cum = np.cumsum(np.sqrt(1.0 + np.nan_to_num(dy, nan=0.0) ** 2)) * dx
            pip_y = np.abs(s_cum - s_cum[idx_t])
            pip_y2 = np.sqrt((x - t) ** 2 + (y - ft) ** 2)
        elif mode == 7:  # VIII. 뉴턴-랩슨 궤적
            pip_y = y
        elif mode == 8:  # IX. 테일러 근사 잔여 오차 (n차)
            # 호너(Horner) 다항식 근사 시뮬레이션
            pip_y = np.abs(y - (ft + dft * (x - t) + 0.5 * d2ft * (x - t) ** 2))
        elif mode == 9:  # X. 역함수 대칭 투영 & 곡률 κ(x) + 메인 접촉원
            denom = (1.0 + dft ** 2) ** 1.5
            kappa_t = abs(d2ft) / denom if denom > 1e-8 else 0.0
            if kappa_t > 1e-4:
                R = 1.0 / kappa_t
                cx = t - (dft * (1.0 + dft ** 2)) / d2ft
                cy = ft + (1.0 + dft ** 2) / d2ft
                c_pt = self._to_screen(cx, cy, x_min, x_max, y_min, y_max, main_rect)
                rx = R / (x_max - x_min) * main_rect.width()
                ry = R / (y_max - y_min) * main_rect.height()
                painter.setPen(QPen(QColor("#2ca02c"), 1.8))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(c_pt, rx, ry)
            pip_y = np.abs(d2y) / ((1.0 + dy ** 2) ** 1.5)

        # PIP 서브캔버스 프레임 및 곡선 그리기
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
        self._draw_grid_and_axes(painter, px_min, px_max, py_min, py_max, pip_rect, is_pip=True)

        painter.save()
        painter.setClipRect(pip_rect)
        pip_y = np.where(np.isfinite(pip_y) & (np.abs(pip_y) < 1e4), pip_y, np.nan)
        self._draw_curve(painter, pip_x, pip_y, px_min, px_max, py_min, py_max, pip_rect, QPen(QColor("#2ca02c"), 2.0))
        if pip_y2 is not None:
            self._draw_curve(
                painter, pip_x, pip_y2, px_min, px_max, py_min, py_max, pip_rect,
                QPen(QColor("#9467bd"), 1.6, Qt.PenStyle.DashLine)
            )
        if px_min <= t <= px_max:
            tx = self._to_screen(t, py_min, px_min, px_max, py_min, py_max, pip_rect).x()
            painter.setPen(QPen(QColor("#d62728"), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(tx, pip_rect.top()), QPointF(tx, pip_rect.bottom()))

        # PIP 타이틀 배지
        painter.setPen(QColor("#1a237e"))
        painter.setFont(QFont("Malgun Gothic", 9, QFont.Weight.Bold))
        painter.drawText(QPointF(pip_rect.left() + 8, pip_rect.top() + 18), f"PIP: {pip_title}")
        painter.restore()
#endregion

# region 6. PyQt6 메인 윈도우 (수식 입력 + 10대 파생함수 메뉴 + 실시간 슬라이더)
class CalcTechMainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("CalcTech 모듈 V — PyQt6 통합 미적분 시각화 워크벤치")
        self.resize(1380, 840)

        self.backend = CalcTechBackend()
        self.x_min = -5.0
        self.x_max = 6.0

        self._init_ui()
        self._run_analysis()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)

        # [상단 컨트롤 바] 수식 f(x), g(x), 범위, 실행 버튼
        top_bar = QHBoxLayout()
        self.edit_f = QLineEdit("(x^2 - 2*x + 2) / (x - 1)")
        self.edit_g = QLineEdit("x + 1")
        self.edit_xmin = QLineEdit("-5.0")
        self.edit_xmax = QLineEdit("6.0")
        self.edit_xmin.setMaximumWidth(65)
        self.edit_xmax.setMaximumWidth(65)

        btn_run = QPushButton("수식 분석 및 렌더링")
        btn_run.setStyleSheet("background-color: #1f77b4; color: white; font-weight: bold; padding: 6px 14px;")
        btn_run.clicked.connect(self._run_analysis)

        top_bar.addWidget(QLabel("주함수 f(x):"))
        top_bar.addWidget(self.edit_f, stretch=2)
        top_bar.addWidget(QLabel("보조함수 g(x):"))
        top_bar.addWidget(self.edit_g, stretch=1)
        top_bar.addWidget(QLabel("x 범위:"))
        top_bar.addWidget(self.edit_xmin)
        top_bar.addWidget(QLabel("~"))
        top_bar.addWidget(self.edit_xmax)
        top_bar.addWidget(btn_run)
        root_layout.addLayout(top_bar)

        # [중앙 스플리터] 좌측 PyQt6 벡터 캔버스 + 우측 분석 리포트 & 제어 패널
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.canvas = CalcTechQtCanvas()
        splitter.addWidget(self.canvas)

        side_panel = QWidget()
        side_panel.setMaximumWidth(360)
        side_layout = QVBoxLayout(side_panel)

        # 10대 파생함수 PIP 선택
        grp_pip = QGroupBox("10대 파생함수 PIP 서브캔버스")
        pip_form = QFormLayout(grp_pip)
        self.combo_pip = QComboBox()
        self.combo_pip.addItems(DERIVATIVE_MODES)
        self.combo_pip.currentIndexChanged.connect(self._on_slider_changed)
        pip_form.addRow("파생함수 모드:", self.combo_pip)

        self.slider_t = QSlider(Qt.Orientation.Horizontal)
        self.slider_t.setRange(0, 1000)
        self.slider_t.setValue(650)
        self.lbl_t = QLabel("기준점 t = 2.15")
        self.slider_t.valueChanged.connect(self._on_slider_changed)
        pip_form.addRow(self.lbl_t, self.slider_t)

        self.slider_n = QSlider(Qt.Orientation.Horizontal)
        self.slider_n.setRange(1, 12)
        self.slider_n.setValue(4)
        self.lbl_n = QLabel("차수/배율 n = 4")
        self.slider_n.valueChanged.connect(self._on_slider_changed)
        pip_form.addRow(self.lbl_n, self.slider_n)
        side_layout.addWidget(grp_pip)

        # 정적분 [a, b] 실시간 제어 슬라이더
        grp_int = QGroupBox("정적분 구간 [a, b] 실시간 제어")
        int_form = QFormLayout(grp_int)
        self.slider_a = QSlider(Qt.Orientation.Horizontal)
        self.slider_a.setRange(0, 1000)
        self.slider_a.setValue(600)
        self.lbl_a = QLabel("시작점 a = 1.60")
        self.slider_a.valueChanged.connect(self._on_slider_changed)
        int_form.addRow(self.lbl_a, self.slider_a)

        self.slider_b = QSlider(Qt.Orientation.Horizontal)
        self.slider_b.setRange(0, 1000)
        self.slider_b.setValue(850)
        self.lbl_b = QLabel("끝점 b = 4.35")
        self.slider_b.valueChanged.connect(self._on_slider_changed)
        int_form.addRow(self.lbl_b, self.slider_b)
        side_layout.addWidget(grp_int)

        # 특징점 & 점근선 분석 리포트창
        grp_report = QGroupBox("특징점 · 점근선 기호 분석 리포트")
        rep_layout = QVBoxLayout(grp_report)
        self.report_box = QTextEdit()
        self.report_box.setReadOnly(True)
        rep_layout.addWidget(self.report_box)
        side_layout.addWidget(grp_report, stretch=1)

        splitter.addWidget(side_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        root_layout.addWidget(splitter, stretch=1)

    def _slider_to_x(self, slider_val: int) -> float:
        return self.x_min + (self.x_max - self.x_min) * (slider_val / 1000.0)

    def _run_analysis(self):
        try:
            self.x_min = float(self.edit_xmin.text())
            self.x_max = float(self.edit_xmax.text())
            if self.x_max <= self.x_min:
                raise ValueError("x 최댓값이 최솟값보다 커야 합니다.")

            pkt = self.backend.analyze(
                self.edit_f.text().strip(),
                self.edit_g.text().strip(),
                self.x_min,
                self.x_max,
            )
            self.canvas.set_data(pkt)
            self._update_report(pkt)
            self._on_slider_changed()
        except Exception as e:
            QMessageBox.critical(self, "수식 분석 오류", str(e))

    def _on_slider_changed(self):
        t = self._slider_to_x(self.slider_t.value())
        n = self.slider_n.value()
        a = self._slider_to_x(self.slider_a.value())
        b = self._slider_to_x(self.slider_b.value())

        self.lbl_t.setText(f"기준점 t = {t:.2f}")
        self.lbl_n.setText(f"차수/배율 n = {n}")
        self.lbl_a.setText(f"시작점 a = {a:.2f}")
        self.lbl_b.setText(f"끝점 b = {b:.2f}")

        self.canvas.set_params(self.combo_pip.currentIndex(), t, n, a, b)

    def _update_report(self, pkt):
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
            t_name, _ = KP_STYLE.get(kp["type"], ("특징점", None))
            lines.append(f"  - {t_name}: {kp['label']}")

        self.report_box.setPlainText("\n".join(lines))
if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = CalcTechMainWindow()
    win.show()
    sys.exit(app.exec())
#endregion
