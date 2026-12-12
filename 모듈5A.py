import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
from fractions import Fraction
import re
import math
import os
import platform
import subprocess
import sys
from pathlib import Path
from 모듈5B import FormulaEditorWidget, load_calctech_dll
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
    QTabWidget)

try:
    import sympy as sp
    from sympy.parsing.sympy_parser import (
        parse_expr,
        standard_transformations,
        implicit_multiplication_application,
        convert_xor,
    )

    _CALC_TRANSFORMS = standard_transformations + (
        implicit_multiplication_application,
        convert_xor,
    )
    HAS_SYMPY = True
except ImportError:
    HAS_SYMPY = False
except ImportError:
    HAS_SYMPY = False

def _parse_calc_expr(expr_str: str, local_syms: dict):
    return parse_expr(expr_str.strip(), local_dict=local_syms, transformations=_CALC_TRANSFORMS)
# 1. C 구조체 및 열거형 매핑 ("CalcTech공용두꺼비집.h" 기준)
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

# 2. 무리수·초월수 기호 복원기 & π 분수 눈금 포맷터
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

def restore_exact_symbol(val: float) -> str:
    if not math.isfinite(val):
        return str(val)
    # 1. 기존 유리수/pi/sqrt/e 복원 먼저 시도
    base = restore_symbolic_irrational(val)
    # 소수점 문자열로 그냥 떨어졌을 경우 분수형 e, e^2 조합 추가 탐색
    if re.fullmatch(r"-?\d+\.\d+", base):
        for denom in range(2, 13):
            scaled = val * denom
            for name, c in [("e", math.e), ("e^2", math.e ** 2), ("π", math.pi)]:
                for p in range(-8, 9):
                    if p == 0:
                        continue
                    q = round(scaled - p * c)
                    if abs((p * c + q) / denom - val) < 1e-7:
                        term = name if p == 1 else (f"-{name}" if p == -1 else f"{p}{name}")
                        num_str = term if q == 0 else (f"{term} + {q}" if q > 0 else f"{term} - {abs(q)}")
                        return f"({num_str})/{denom}"
    return base

def evaluate_calculator_input(raw_expr: str, ref_meta: dict | None = None):
    s = raw_expr.strip()
    local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log}

    # 1. 정적분: int(a, b, integrand, dx)
    m_int = re.fullmatch(r"int\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*(.+?)\s*,\s*d?([a-zA-Z])\s*\)", s)
    if m_int:
        a_val = float(sp.N(_parse_calc_expr(m_int.group(1), local_syms)))
        b_val = float(sp.N(_parse_calc_expr(m_int.group(2), local_syms)))
        integrand_raw = m_int.group(3).strip()
        var_name = m_int.group(4)

        var_sym = sp.Symbol(var_name)
        expr_sym = _parse_calc_expr(integrand_raw, {**local_syms, var_name: var_sym})
        exact_val = float(sp.N(sp.integrate(expr_sym, (var_sym, a_val, b_val)), 15))
        return {
            "kind": "integral",
            "numeric": exact_val,
            "symbolic": restore_exact_symbol(exact_val),
            "plot_expr": f"{integrand_raw}",
            "indep_var": var_name,
            "int_bounds": (a_val, b_val),
        }

    # 2. 급수 합/곱: sum(expr, var, a, b) / prod(expr, var, a, b)
    m_ser = re.fullmatch(r"(sum|prod)\(\s*(.+?)\s*,\s*([a-zA-Z])\s*,\s*([^,]+)\s*,\s*([^)]+)\s*\)", s)
    if m_ser:
        op, body_raw, vname, a_raw, b_raw = m_ser.groups()
        vsym = sp.Symbol(vname)
        a_i = int(sp.N(_parse_calc_expr(a_raw, local_syms)))
        b_i = int(sp.N(_parse_calc_expr(b_raw, local_syms)))
        body_sym = _parse_calc_expr(body_raw, {**local_syms, vname: vsym})
        res_sym = sp.summation(body_sym, (vsym, a_i, b_i)) if op == "sum" else sp.product(body_sym, (vsym, a_i, b_i))
        num_val = float(sp.N(res_sym, 15))
        return {"kind": "scalar", "numeric": num_val, "symbolic": restore_exact_symbol(num_val)}

    # 3. 미분계수: diff(expr, var, pt) 또는 f'(pt)
    m_diff = re.fullmatch(r"diff\(\s*(.+?)\s*,\s*([a-zA-Z])\s*,\s*([^)]+)\s*\)", s)
    if m_diff:
        body_raw, vname, pt_raw = m_diff.groups()
        vsym = sp.Symbol(vname)
        pt_val = float(sp.N(_parse_calc_expr(pt_raw, local_syms)))
        body_sym = _parse_calc_expr(body_raw, {**local_syms, vname: vsym})
        d_val = float(sp.N(sp.diff(body_sym, vsym).subs(vsym, pt_val), 15))
        return {"kind": "scalar", "numeric": d_val, "symbolic": restore_exact_symbol(d_val)}

    m_prime = re.fullmatch(r"([a-zA-Z])'\(\s*([^)]+)\s*\)", s)
    if m_prime and ref_meta is not None:
        pt_val = float(sp.N(_parse_calc_expr(m_prime.group(2), local_syms)))
        vsym = sp.Symbol(ref_meta["indep_var"])
        body_sym = _parse_calc_expr(ref_meta["rhs_display"], {**local_syms, ref_meta["indep_var"]: vsym})
        d_val = float(sp.N(sp.diff(body_sym, vsym).subs(vsym, pt_val), 15))
        return {"kind": "scalar", "numeric": d_val, "symbolic": restore_exact_symbol(d_val)}

    # 4. 등호 없는 순수 수치식 판별 (예: e - 1, 2pi, sin(pi/3) + 1/2)
    if "=" not in s:
        tokens = re.findall(r"\b[a-zA-Z]+\b", s)
        unknown_vars = [t for t in tokens if t not in RESERVED_TOKENS]
        if not unknown_vars:
            num_val = float(sp.N(_parse_calc_expr(s, local_syms), 15))
            return {"kind": "scalar", "numeric": num_val, "symbolic": restore_exact_symbol(num_val)}

    return None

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

# 3. CalcTech 통합 백엔드 엔진 (C DLL 우선 + SymPy 폴백 + AST 메모리 유지)

# x = f(t)형식으로 입력해도 독립,종속변수 함수명을 자동으로 분리, 축에 들어갈 문자의 종류는 함수 1이 결정
RESERVED_TOKENS = {
    "e", "pi", "sin", "cos", "tan", "asin", "acos", "atan",
    "sinh", "cosh", "tanh", "ln", "log", "sqrt", "abs", "exp"
}

def parse_equation_meta(raw_expr: str, default_func="f", locked_indep=None, locked_dep=None):
    parts = [p.strip() for p in raw_expr.split("=") if p.strip()]
    rhs = parts[-1] if parts else ""
    lhs_list = parts[:-1]

    dep_var = None
    indep_var = None
    func_label = None

    for lhs in lhs_list:
        m_fn = re.fullmatch(r"([a-zA-Z])\s*\(\s*([a-zA-Z])\s*\)", lhs)
        if m_fn:
            func_label = f"{m_fn.group(1)}({m_fn.group(2)})"
            indep_var = m_fn.group(2)
        elif re.fullmatch(r"[a-zA-Z]", lhs):
            dep_var = lhs

    # 우변(rhs)에서 예약어(sin, pi 등)를 제외한 단일 알파벳 변수 추출
    tokens = re.findall(r"\b[a-zA-Z]+\b", rhs)
    rhs_vars = list(dict.fromkeys(t for t in tokens if len(t) == 1 and t not in RESERVED_TOKENS))

    # [보조함수 검증 모드] 주함수(함수 1)가 이미 축 변수를 확정한 경우
    if locked_indep is not None and locked_dep is not None:
        if dep_var and dep_var != locked_dep:
            raise ValueError(f"보조함수의 세로축 변수는 주함수와 동일한 '{locked_dep}'여야 합니다. (입력됨: '{dep_var}')")
        if indep_var and indep_var != locked_indep:
            raise ValueError(f"보조함수의 가로축 변수는 주함수와 동일한 '{locked_indep}'여야 합니다. (입력됨: '{indep_var}')")
        # 우변에 상수(예: y = 0)가 아닌 다른 변수가 들어온 경우 차단
        invalid_vars = [v for v in rhs_vars if v != locked_indep]
        if invalid_vars:
            raise ValueError(f"보조함수에는 가로축 변수 '{locked_indep}'만 사용할 수 있습니다. (허용되지 않은 변수: {', '.join(invalid_vars)})")

        indep_var = locked_indep
        dep_var = locked_dep
    else:
        # [주함수 모드] 함수 1에서 축 변수 결정
        if not indep_var:
            indep_var = rhs_vars[0] if rhs_vars else "x"
        if not dep_var:
            dep_var = "y" if indep_var != "y" else "x"

    # 함수 이름이 생략되었으면 자동으로 f(변수) 또는 g(변수) 부여
    if not func_label:
        func_label = f"{default_func}({indep_var})"

    # C 엔진(모듈 1A~4) 연산용으로 독립변수를 'x'로 치환
    c_rhs = re.sub(rf"\b{re.escape(indep_var)}\b", "x", rhs) if indep_var != "x" else rhs

    return {
        "c_expr": c_rhs,
        "rhs_display": rhs,
        "indep_var": indep_var,
        "dep_var": dep_var,
        "func_label": func_label,
    }

def format_clean_expr(expr: str) -> str:
    # (x)^(2) -> x^2, (x) -> x 등 단일 토큰 불필요 괄호 정리
    s = re.sub(r"\(([a-zA-Z0-9.]+)\)\^\(([a-zA-Z0-9.-]+)\)", r"\1^\2", expr)
    s = re.sub(r"\(([a-zA-Z0-9.]+)\)\^([a-zA-Z0-9.-]+)", r"\1^\2", s)
    s = re.sub(r"([a-zA-Z0-9.]+)\^\(([a-zA-Z0-9.-]+)\)", r"\1^\2", s)
    s = re.sub(r"(?<![a-zA-Z])\(([a-zA-Z0-9.]+)\)", r"\1", s)
    return s

def format_deriv_label(func_label: str) -> str:
    # f(x) -> f'(x), f(t) -> f'(t)
    m = re.fullmatch(r"([a-zA-Z])\(([^)]+)\)", func_label)
    return f"{m.group(1)}'({m.group(2)})" if m else f"{func_label}'"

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
        scale_target=0
    ):
        if not f_expr:
            raise ValueError("주함수 f(x) 수식을 입력해주세요.")
        if self.lib is not None:
            return self._run_with_c(f_expr, g_expr, x_range, num_points, canvas_width_px, pi_mode, scale_target)
        return self._run_with_sympy(f_expr, g_expr, x_range, num_points, pi_mode)

    def _extract_single_func_meta(self, root, expr_str, x_min, x_max, canvas_width_px, num_points, c_dbl_p):
        # 1. 주기 탐지
        period_buf = ctypes.create_string_buffer(64)
        period_val = self.lib.detect_function_period(root, abs(x_max - x_min) * 2.0, period_buf, 64)
        period_label = period_buf.value.decode("utf-8", errors="replace")
        if math.isfinite(period_val) and period_val > 1e-6:
            period_label = restore_exact_symbol(period_val)

        # 2. 7대 특징점 (단독 추출: g_root=None)
        MAX_KP = 64
        kp_buf = (GraphKeyPoint * MAX_KP)()
        kp_cnt = self.lib.extract_graph_keypoints(root, None, x_min, x_max, kp_buf, MAX_KP)
        keypoints = []
        for i in range(kp_cnt):
            kx = float(kp_buf[i].x)
            kp_type = int(kp_buf[i].type)
            if not math.isfinite(kx):
                continue
            ky = float(kp_buf[i].y) if kp_type == 6 else float(self.lib.eval_ast(root, kx))
            if not math.isfinite(ky):
                continue
            if kp_type == 0 and abs(ky) > 1e-4:
                continue
            if any(abs(kx - p["x"]) < 1e-4 and abs(ky - p["y"]) < 1e-4 for p in keypoints):
                continue
            keypoints.append({
                "type": kp_type if 0 <= kp_type <= 6 else 0,
                "x": kx,
                "y": ky,
                "label": f"({restore_exact_symbol(kx)}, {restore_exact_symbol(ky)})",
            })

        # 3. 점근선 추출
        vert_cands, nv_exprs, nv_types = extract_rational_asymptote_candidates(expr_str)
        vert_xs = [v["x_val"] for v in vert_cands]
        c_vert_arr = (c_double * len(vert_xs))(*vert_xs) if vert_xs else None
        c_nv_exprs = (c_char_p * len(nv_exprs))(*[e.encode("utf-8") for e in nv_exprs]) if nv_exprs else None
        c_nv_types = (c_int * len(nv_types))(*nv_types) if nv_types else None

        MAX_ASYMP = 32
        asymp_buf = (GAsymp * MAX_ASYMP)()
        asymp_cnt = self.lib.calctech_analyze_asymptotes(
            root, x_min, x_max, canvas_width_px,
            c_vert_arr, len(vert_xs), c_nv_exprs, c_nv_types, len(nv_exprs),
            asymp_buf, MAX_ASYMP,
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
                        cand_ast, x_min, x_max, num_points,
                        None, curve_y.ctypes.data_as(c_dbl_p), None, None, None
                    )
                    self.lib.free_ast(cand_ast)
            asymptotes.append({
                "type": a_type,
                "value": asymp_buf[i].value,
                "confirmed": asymp_buf[i].is_confirmed,
                "equation": eq_str,
                "curve_y": curve_y,
            })

        return keypoints, asymptotes, period_val, period_label
    
    def _run_with_c(self, f_expr, g_expr, x_range, num_points, canvas_width_px, pi_mode, scale_target):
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

        yg_arr, dyg_arr = None, None
        if g_root:
            yg_arr = np.zeros(num_points, dtype=np.float64)
            dyg_arr = np.zeros(num_points, dtype=np.float64)
            self.lib.sample_calculus_arrays(
                g_root, x_min, x_max, num_points,
                None, yg_arr.ctypes.data_as(c_dbl_p), dyg_arr.ctypes.data_as(c_dbl_p), None, None,
            )

        kp_f, asymp_f, per_val_f, per_lbl_f = self._extract_single_func_meta(
            f_root, f_expr, x_min, x_max, canvas_width_px, num_points, c_dbl_p
        )
        kp_g, asymp_g, per_val_g, per_lbl_g = ([], [], float("nan"), "None")
        intersections = []
        diff_root = None
        if g_root:
            kp_g, asymp_g, per_val_g, per_lbl_g = self._extract_single_func_meta(
                g_root, g_expr, x_min, x_max, canvas_width_px, num_points, c_dbl_p
            )

            def _add_intersection(cand_x: float):
                if not math.isfinite(cand_x) or not (x_min <= cand_x <= x_max):
                    return
                snap = round(cand_x * 10.0) / 10.0
                if abs(cand_x - snap) < 1e-5:
                    cand_x = snap
                fy = float(self.lib.eval_ast(f_root, cand_x))
                gy = float(self.lib.eval_ast(g_root, cand_x))
                if math.isfinite(fy) and math.isfinite(gy) and abs(fy - gy) < 1e-4:
                    if not any(abs(cand_x - p["x"]) < 1e-4 for p in intersections):
                        intersections.append({
                            "type": 5,
                            "x": cand_x,
                            "y": fy,
                            "label": f"({restore_exact_symbol(cand_x)}, {restore_exact_symbol(fy)})",
                        })

            # 1) 1,600샘플 차배열(y_arr - yg_arr) 부호 반전 및 경계 영점 탐색 + C eval_ast 이분법 보정
            diff_arr = y_arr - yg_arr
            for i in range(num_points - 1):
                d1, d2 = float(diff_arr[i]), float(diff_arr[i + 1])
                if not (math.isfinite(d1) and math.isfinite(d2)):
                    continue
                if abs(d1) < 1e-9:
                    _add_intersection(float(x_arr[i]))
                elif d1 * d2 <= 0.0 and abs(d1 - d2) < 50.0:
                    lo, hi = float(x_arr[i]), float(x_arr[i + 1])
                    flo = d1
                    for _ in range(50):
                        mid = 0.5 * (lo + hi)
                        fmid = float(self.lib.eval_ast(f_root, mid)) - float(self.lib.eval_ast(g_root, mid))
                        if not math.isfinite(fmid):
                            break
                        if flo * fmid <= 0.0:
                            hi = mid
                        else:
                            lo = mid
                            flo = fmid
                    _add_intersection(0.5 * (lo + hi))

            # 2) 접점(부호 반전 없이 스치는 경우) 보완: 차함수 AST의 극값 중 h(x) ≈ 0인 점 추출
            # 차함수 h(x) = f(x) - g(x) AST 생성 및 영점(교점·접점) 추출
            diff_expr = f"({f_expr}) - ({g_expr})"
            diff_root = self.lib.calctech_parse_formula(diff_expr.encode("utf-8"))
            if diff_root:
                MAX_KP = 64
                dx_buf = (GraphKeyPoint * MAX_KP)()
                dx_cnt = self.lib.extract_graph_keypoints(diff_root, None, x_min, x_max, dx_buf, MAX_KP)
                for i in range(dx_cnt):
                    k_type = int(dx_buf[i].type)
                    # 차함수의 X절편(0) 또는 차함수의 극대/극소(2, 3) 중 함숫값 차이가 0인 접점
                    if k_type in (0, 2, 3):
                        kx = float(dx_buf[i].x)
                        if not math.isfinite(kx):
                            continue
                        h_val = float(self.lib.eval_ast(diff_root, kx))
                        fy = float(self.lib.eval_ast(f_root, kx))
                        gy = float(self.lib.eval_ast(g_root, kx))
                        if math.isfinite(h_val) and math.isfinite(fy) and math.isfinite(gy):
                            if abs(h_val) < 1e-4 and abs(fy - gy) < 1e-4:
                                if not any(abs(kx - p["x"]) < 1e-4 for p in intersections):
                                    intersections.append({
                                        "type": 5,
                                        "x": kx,
                                        "y": fy,
                                        "label": f"({restore_exact_symbol(kx)}, {restore_exact_symbol(fy)})",
                                    })
                           
        # 콤보박스 인덱스(0:주함수, 1:보조함수, 2:1:1) -> C 열거형(1:FOLLOW_F, 2:FOLLOW_G, 3:LOCK_1TO1)
        if scale_target == 1 and g_root is None:
            effective_target = 1  # 보조함수가 없으면 주함수 기준으로 폴백
        else:
            effective_target = scale_target + 1

        opt = ScaleOption(
            x_unit_mode=0,  # 0: 자동 판별 (삼각함수 선형 인자면 π 눈금, 2πx면 10진 눈금)
            scale_target=effective_target,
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
        if scale_target == 2:
            y_mid = 0.5 * (scale.y_min + scale.y_max)
            plot_w = max(canvas_width_px - 96, 100)
            plot_h = max(int(canvas_width_px * 0.56) - 92, 100)
            half_y = 0.5 * (scale.x_max - scale.x_min) * (plot_h / plot_w)
            scale.y_min = y_mid - half_y
            scale.y_max = y_mid + half_y
            scale.y_tick_step = scale.x_tick_step
            scale.is_1to1_locked = 1

        def c_eval(xv):
            return self.lib.eval_ast(f_root, float(xv))

        def c_eval_g(xv):
            if not g_root:
                return float("nan")
            return self.lib.eval_ast(g_root, float(xv))

        def c_eval_df(xv):
            h = 1e-6
            y_p = self.lib.eval_ast(f_root, float(xv) + h)
            y_m = self.lib.eval_ast(f_root, float(xv) - h)
            if not (math.isfinite(y_p) and math.isfinite(y_m)):
                return float("nan")
            return (y_p - y_m) / (2.0 * h)

        def c_simpson_integrate(a, b):
            return self.lib.num_integrate(f_root, float(a), float(b), 1000)

        def c_simpson_integrate_g(a, b):
            if not g_root:
                return float("nan")
            return self.lib.num_integrate(g_root, float(a), float(b), 1000)
        
        def c_sample_interval(lo, hi, n=300):
            xs = np.zeros(n, dtype=np.float64)
            ys = np.zeros(n, dtype=np.float64)
            self.lib.sample_calculus_arrays(
                f_root, float(lo), float(hi), n,
                xs.ctypes.data_as(c_dbl_p), ys.ctypes.data_as(c_dbl_p),
                None, None, None,
            )
            return xs, ys

        def cleanup():
            if f_root: self.lib.free_ast(f_root)
            if g_root: self.lib.free_ast(g_root)
            if diff_root: self.lib.free_ast(diff_root)
        
        return {
            "engine": "C DLL 네이티브 커널",
            "f_latex": f_latex,
            "x": x_arr,
            "y": y_arr,
            "dy": dy_arr,
            "d2y": d2y_arr,
            "int_y": int_arr,
            "yg": yg_arr,
            "scale": scale,
            "keypoints": kp_f,
            "asymptotes": asymp_f,
            "period_val": per_val_f,
            "period_label": per_lbl_f,
            "eval_fn": c_eval,
            "eval_g_fn": c_eval_g,
            "eval_df_fn": c_eval_df,
            "integrate_fn": c_simpson_integrate,
            "integrate_g_fn": c_simpson_integrate_g,
            "sample_interval_fn": c_sample_interval,
            "cleanup_fn": cleanup,
            "f_expr": f_expr,
            "g_expr": g_expr,
            "dyg": dyg_arr,
            "keypoints_f": kp_f,
            "asymptotes_f": asymp_f,
            "period_val_f": per_val_f,
            "period_label_f": per_lbl_f,
            "keypoints_g": kp_g,
            "asymptotes_g": asymp_g,
            "period_val_g": per_val_g,
            "period_label_g": per_lbl_g,
            "intersections": intersections,
            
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

        def py_integrate_g(a, b):
            if g_expr is None or not g_expr.strip():
                return float("nan")
            xs = np.linspace(a, b, 500)
            ys = safe_vec(sp.lambdify(x_sym, g_sym, "numpy"), xs)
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
            "integrate_g_fn": py_integrate_g,
            "sample_interval_fn": py_sample_interval,
            "cleanup_fn": lambda: None,
            "eval_g_fn": lambda _: float("nan"), 
            "dyg": None, 
            "keypoints_f": keypoints, 
            "asymptotes_f": asymptotes, 
            "period_val_f": 0.0, 
            "period_label_f": "None", 
            "keypoints_g": [], 
            "asymptotes_g": [], 
            "period_val_g": 0.0, 
            "period_label_g": "None", 
            "intersections": []
        }

# 4. PyQt6 통합 벡터 캔버스 (마우스 줌/팬/클릭 + 레이어 토글 + PIP 서브캔버스)
class DraggablePIPWidget(QWidget):
    """프로토타입 계승: 메인 캔버스 위에 떠서 드래그 이동 가능한 플로팅 PIP 미니 창"""

    def __init__(self, parent, title: str, on_close=None, on_inner_click=None):
        super().__init__(parent)
        self.setFixedSize(330, 225)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self.title = title
        self.badge_text = ""
        self.on_close = on_close
        self.on_inner_click = on_inner_click
        self.ys2 = np.array([])       # 보조 비교 곡선 (MVT 평균변화율, 현의 길이 등)
        self.discrete_steps = False   # True면 이산 스텝 꺾은선 + 점 마커 렌더링

        # 데이터 버퍼 (회색 점선 가이드 곡선 & 현재 t 위치)
        self.xs = np.array([])
        self.ys = np.array([])
        self.curr_t = 0.0
        self.curr_val = float("nan")
        self.y_label = ""

        # 드래그 상태
        self._dragging = False
        self._drag_offset = QPointF()
        self._press_pos = QPointF()

        # 우측 상단 닫기 버튼 [×]
        self.btn_close = QPushButton("×", self)
        self.btn_close.setGeometry(self.width() - 26, 4, 20, 20)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setStyleSheet(
            "QPushButton { background: transparent; color: #9ca3af; border: none; font-size: 14px; font-weight: bold; }"
            "QPushButton:hover { color: #ef4444; background: rgba(239,68,68,0.15); border-radius: 3px; }"
        )
        self.btn_close.clicked.connect(self._handle_close)

    def _handle_close(self):
        self.hide()
        if self.on_close:
            self.on_close(self)

    def update_data(self, xs, ys, curr_t: float, curr_val: float, badge_text: str = "", y_label: str = "", ys2=None, discrete_steps: bool = False):
        self.xs = np.asarray(xs, dtype=float)
        self.ys = np.asarray(ys, dtype=float)
        self.ys2 = np.asarray(ys2, dtype=float) if ys2 is not None else np.array([])
        self.discrete_steps = discrete_steps
        self.curr_t = curr_t
        self.curr_val = curr_val
        self.badge_text = badge_text
        self.y_label = y_label
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = event.position()
            self._press_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.raise_()

    def mouseMoveEvent(self, event):
        if self._dragging and self.parentWidget():
            new_pos = self.mapToParent(event.position().toPoint()) - self._drag_offset.toPoint()
            pw, ph = self.parentWidget().width(), self.parentWidget().height()
            nx = max(8, min(pw - self.width() - 8, new_pos.x()))
            ny = max(8, min(ph - self.height() - 8, new_pos.y()))
            self.move(nx, ny)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            # 드래그가 아닌 제자리 클릭이면 연쇄 트리거 실행 (예: f' 클릭 -> f'' PIP 생성)
            if (event.position() - self._press_pos).manhattanLength() < 4 and self.on_inner_click:
                self.on_inner_click()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. 반투명 다크 배경 & 테두리
        p.setBrush(QBrush(QColor(22, 25, 32, 242)))
        p.setPen(QPen(QColor("#4b5563"), 1.3))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)

        # 2. 상단 타이틀 & 수치 배지
        p.setPen(QColor("#e5e7eb"))
        p.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        header = f"{self.title}  [{self.badge_text}]" if self.badge_text else self.title
        p.drawText(QRectF(10, 4, self.width() - 38, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, header)

        plot = QRectF(36, 30, self.width() - 48, self.height() - 50)
        p.setPen(QPen(QColor("#374151"), 1.0))
        p.drawRect(plot)

        if len(self.xs) < 2:
            return

        valid_y = self.ys[np.isfinite(self.ys)]
        if len(valid_y) == 0:
            return

        x_min, x_max = float(self.xs[0]), float(self.xs[-1])
        y_lo, y_hi = float(np.percentile(valid_y, 2)), float(np.percentile(valid_y, 98))
        if abs(y_hi - y_lo) < 1e-6:
            y_lo -= 1.0
            y_hi += 1.0
        pad = (y_hi - y_lo) * 0.18
        y_min, y_max = y_lo - pad, y_hi + pad

        def to_pt(xv, yv):
            sx = plot.left() + (xv - x_min) / max(x_max - x_min, 1e-9) * plot.width()
            sy = plot.bottom() - (yv - y_min) / max(y_max - y_min, 1e-9) * plot.height()
            return QPointF(sx, sy)

        # 3. 0 기준축
        p.save()
        p.setClipRect(plot)
        if y_min <= 0 <= y_max:
            y0 = to_pt(x_min, 0).y()
            p.setPen(QPen(QColor("#4b5563"), 1.0))
            p.drawLine(QPointF(plot.left(), y0), QPointF(plot.right(), y0))

        # 4. 회색 점선 가이드 곡선 (전체 구간 미리보기)
        guide_path = QPainterPath()
        pen_down = False
        for xv, yv in zip(self.xs, self.ys):
            if not math.isfinite(yv) or abs(yv) > max(abs(y_min), abs(y_max)) * 5:
                pen_down = False
                continue
            pt = to_pt(xv, yv)
            if not pen_down:
                guide_path.moveTo(pt)
                pen_down = True
            else:
                guide_path.lineTo(pt)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#9ca3af"), 1.6, Qt.PenStyle.DotLine))
        p.drawPath(guide_path)

        # 4-1. 보조 비교 곡선(ys2)이 있으면 보라색 파선으로 표시
        if len(self.ys2) == len(self.xs):
            aux_path = QPainterPath()
            pen_down = False
            for xv, yv in zip(self.xs, self.ys2):
                if not math.isfinite(yv) or abs(yv) > max(abs(y_min), abs(y_max)) * 5:
                    pen_down = False
                    continue
                pt = to_pt(xv, yv)
                if not pen_down:
                    aux_path.moveTo(pt)
                    pen_down = True
                else:
                    aux_path.lineTo(pt)
            p.setPen(QPen(QColor("#a855f7"), 1.4, Qt.PenStyle.DashLine))
            p.drawPath(aux_path)

        # 4-2. 이산 스텝 모드(뉴턴-랩슨 등)면 반복 지점마다 파란 원 마커 표시
        if self.discrete_steps:
            p.setBrush(QBrush(QColor("#60a5fa")))
            p.setPen(Qt.PenStyle.NoPen)
            for xv, yv in zip(self.xs, self.ys):
                if math.isfinite(yv):
                    p.drawEllipse(to_pt(xv, yv), 3.0, 3.0)

        # 5. 현재 기준점 t 십자 점선 + 형광 녹색 실시간 점 (#22c55e)
        if x_min <= self.curr_t <= x_max and math.isfinite(self.curr_val):
            cpt = to_pt(self.curr_t, self.curr_val)
            p.setPen(QPen(QColor("#6b7280"), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(cpt.x(), plot.top()), QPointF(cpt.x(), plot.bottom()))
            p.drawLine(QPointF(plot.left(), cpt.y()), QPointF(plot.right(), cpt.y()))

            p.setBrush(QBrush(QColor("#22c55e")))
            p.setPen(QPen(QColor("#ffffff"), 1.3))
            p.drawEllipse(cpt, 5.0, 5.0)
        p.restore()

        # 6. 축 눈금 라벨
        p.setPen(QColor("#9ca3af"))
        p.setFont(QFont("Consolas", 7))
        p.drawText(QRectF(2, plot.top() - 4, 32, 14), Qt.AlignmentFlag.AlignRight, f"{y_max:.2g}")
        p.drawText(QRectF(2, plot.bottom() - 10, 32, 14), Qt.AlignmentFlag.AlignRight, f"{y_min:.2g}")
        p.drawText(QRectF(plot.left(), plot.bottom() + 2, 50, 14), Qt.AlignmentFlag.AlignLeft, f"{x_min:.2g}")
        p.drawText(QRectF(plot.right() - 50, plot.bottom() + 2, 50, 14), Qt.AlignmentFlag.AlignRight, f"{x_max:.2g}")

class PIPModeMension:
    """파생함수 1종당 클릭·계산·PIP갱신·메인오버레이를 모두 책임지는 독립 저택"""
    mension_id: int = -1
    label: str = ""
    needs_n: bool = False      # 하단 차수/스텝(n) 슬라이더 표시 여부
    auto_1to1: bool = False    # 선택 시 눈금 1:1 등비율 자동 보정 여부

    def on_canvas_click(self, canvas, dx: float, dy: float) -> bool:
        """True 반환 시 기본 동작(기준점 t 이동 + PIP1 오픈)을 생략"""
        return False

    def on_pip1_click(self, canvas):
        """PIP 1 내부 클릭 시 동작 (예: 연쇄 PIP 2 오픈)"""
        pass

    def update_pip(self, canvas, ctx: dict):
        """플로팅 PIP 창 데이터 갱신"""
        pass

    def render_overlay(self, canvas, painter: QPainter, rect: QRectF, sc: AScale, y_span: float, ctx: dict):
        """메인 캔버스 위 기하 오버레이 렌더링"""
        pass

# [저택 1] 연쇄 도함수 f -> f' -> f''
class ChainDerivativeMension(PIPModeMension):
    mension_id = 1
    label = "I. 연쇄 도함수 (f → f' → f'')"

    def on_pip1_click(self, canvas):
        canvas.pip_cascade_2nd = True
        p1 = canvas.pip_win1.pos()
        canvas.pip_win2.move(max(12, p1.x() - canvas.pip_win2.width() - 12), p1.y())
        canvas.pip_win2.show()
        canvas.pip_win2.raise_()
        canvas._refresh_floating_pips()

    def update_pip(self, canvas, ctx: dict):
        x, dy, d2y, t, dft, d2ft = ctx["x"], ctx["dy"], ctx["d2y"], ctx["t"], ctx["dft"], ctx["d2ft"]
        canvas.pip_win1.title = "PIP 1: f'(x) (클릭 시 f'' 열림)"
        canvas.pip_win1.update_data(x, dy, t, dft, f"Slope = {dft:.3f}" if math.isfinite(dft) else "NaN")
        if canvas.pip_cascade_2nd and canvas.pip_win2.isVisible():
            canvas.pip_win2.title = "PIP 2: f''(x) 곡률 변화"
            canvas.pip_win2.update_data(x, d2y, t, d2ft, f"f''(t) = {d2ft:.3f}" if math.isfinite(d2ft) else "NaN")

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)

# [저택 2] 접선 영역 넓이 S(t)
class TangentAreaMension(PIPModeMension):
    mension_id = 2
    label = "II. 접선 영역 넓이 S(t)"

    def on_canvas_click(self, canvas, dx: float, dy: float) -> bool:
        if not canvas.pip_active:
            return False
        ft = canvas.pkt["eval_fn"](canvas.param_t)
        dft = canvas.pkt["eval_df_fn"](canvas.param_t)
        if math.isfinite(ft) and math.isfinite(dft):
            tan_y = dft * (dx - canvas.param_t) + ft
            fy = canvas.pkt["eval_fn"](dx)
            lo_ft, hi_ft = sorted((fy, tan_y))
            canvas.selected_area_rule = "func_tan" if (lo_ft <= dy <= hi_ft) else "tan_axes"
            canvas._refresh_floating_pips()
            canvas.update()
            return True
        return False

    def _calc_area(self, pkt, t: float, rule: str) -> float:
        ft, dft = pkt["eval_fn"](t), pkt["eval_df_fn"](t)
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return float("nan")
        if rule == "tan_axes":
            if abs(dft) < 1e-6:
                return float("nan")
            area = 0.5 * abs((t - ft / dft) * (ft - t * dft))
            return area if area < 1e4 else float("nan")

        xs = pkt["x"]
        diff = pkt["y"] - (dft * (xs - t) + ft)
        roots = []
        for i in range(len(xs) - 1):
            d1, d2 = float(diff[i]), float(diff[i + 1])
            if math.isfinite(d1) and math.isfinite(d2) and d1 * d2 <= 0.0 and abs(d1 - d2) < 50.0:
                rx = 0.5 * (float(xs[i]) + float(xs[i + 1]))
                if abs(rx - t) > 0.08 and all(abs(rx - r) > 0.05 for r in roots):
                    roots.append(rx)
        if not roots:
            return float("nan")
        x_other = min(roots, key=lambda r: abs(r - t))
        lo, hi = sorted((t, x_other))
        s_xs = np.linspace(lo, hi, 120)
        s_ys = np.array([abs(pkt["eval_fn"](float(v)) - (dft * (float(v) - t) + ft)) for v in s_xs])
        if not np.all(np.isfinite(s_ys)):
            return float("nan")
        return float(np.trapezoid(s_ys, s_xs) if hasattr(np, "trapezoid") else np.trapz(s_ys, s_xs))

    def update_pip(self, canvas, ctx: dict):
        sc, t = ctx["sc"], ctx["t"]
        t_grid = np.linspace(sc.x_min + 0.15, sc.x_max - 0.15, 70)
        s_arr = np.array([self._calc_area(canvas.pkt, float(ti), canvas.selected_area_rule) for ti in t_grid])
        curr_s = self._calc_area(canvas.pkt, t, canvas.selected_area_rule)
        rule_txt = "곡선-접선" if canvas.selected_area_rule == "func_tan" else "접선-축"
        canvas.pip_win1.title = f"PIP: 접선 영역 넓이 S(t) [{rule_txt}]"
        canvas.pip_win1.update_data(
            t_grid, s_arr, t, curr_s,
            f"Area = {restore_exact_symbol(curr_s)}" if math.isfinite(curr_s) else "영역 없음"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)

# [저택 3] 접선 절편 및 축 직각삼각형 넓이
class TangentTriangleMension(PIPModeMension):
    mension_id = 3
    label = "III. 접선 절편 · 축 삼각형 넓이"

    def update_pip(self, canvas, ctx: dict):
        x, y, dy, t, idx_t = ctx["x"], ctx["y"], ctx["dy"], ctx["t"], ctx["idx_t"]
        with np.errstate(divide="ignore", invalid="ignore"):
            tri_areas = 0.5 * np.abs((x - y / dy) * (y - x * dy))
            tri_areas[tri_areas > 500.0] = np.nan
        curr_area = float(tri_areas[idx_t]) if math.isfinite(tri_areas[idx_t]) else float("nan")
        canvas.pip_win1.title = "PIP: 접선-축 직각삼각형 넓이"
        canvas.pip_win1.update_data(
            x, tri_areas, t, curr_area,
            f"Area = {restore_exact_symbol(curr_area)}" if math.isfinite(curr_area) else "발산/없음"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        if math.isfinite(ft) and math.isfinite(dft) and abs(dft) > 1e-6:
            p_o = canvas._data_to_screen(0, 0, rect, sc)
            p_x = canvas._data_to_screen(t - ft / dft, 0, rect, sc)
            p_y = canvas._data_to_screen(0, ft - t * dft, rect, sc)
            fill = QColor("#10b981")
            fill.setAlpha(45)
            painter.setBrush(QBrush(fill))
            painter.setPen(QPen(QColor("#10b981"), 1.3))
            painter.drawPolygon(QPolygonF([p_o, p_x, p_y]))
            painter.setBrush(Qt.BrushStyle.NoBrush)

# [저택 4] 정적분 변화량 G(x) = ∫_a^x f(u) du
class IntegralVariationMension(PIPModeMension):
    mension_id = 4
    label = "IV. 정적분 변화량 G(x)"

    def update_pip(self, canvas, ctx: dict):
        x, y, sc, t, idx_t = ctx["x"], ctx["y"], ctx["sc"], ctx["t"], ctx["idx_t"]
        a_ref = canvas.int_a
        idx_a = int(np.clip(round((a_ref - sc.x_min) / max(sc.x_max - sc.x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
        int_arr = canvas.pkt.get("int_y")
        if int_arr is not None and len(int_arr) == len(x):
            g_arr = int_arr - float(int_arr[idx_a])
        else:
            cum = np.cumsum(np.nan_to_num(y, nan=0.0)) * (x[1] - x[0])
            g_arr = cum - float(cum[idx_a])
        curr_g = float(g_arr[idx_t]) if math.isfinite(g_arr[idx_t]) else float("nan")
        canvas.pip_win1.title = f"PIP: 정적분 변화량 ∫_({a_ref:.2f})^x f(u)du"
        canvas.pip_win1.update_data(
            x, g_arr, t, curr_g,
            f"G({t:.2f}) = {restore_exact_symbol(curr_g)}" if math.isfinite(curr_g) else "NaN"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        pa = canvas._data_to_screen(canvas.int_a, 0, rect, sc)
        pt = canvas._data_to_screen(ctx["t"], 0, rect, sc)
        painter.setPen(QPen(QColor("#22c55e"), 1.5, Qt.PenStyle.DashDotLine))
        painter.drawLine(QPointF(pa.x(), rect.top()), QPointF(pa.x(), rect.bottom()))
        painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))

# [저택 5] 테일러 급수 근사 P_n(x) & 잔여 오차 |R_n(x)|
class TaylorSeriesMension(PIPModeMension):
    mension_id = 5
    label = "V. 테일러 급수 근사 P_n(x)"
    needs_n = True

    def _eval_taylor(self, pkt, x_arr, a: float, degree: int):
        ft = pkt["eval_fn"](a)
        if not math.isfinite(ft):
            return np.full_like(x_arr, np.nan)
        h = max((pkt["scale"].x_max - pkt["scale"].x_min) / 160.0, 2e-2)
        coeffs = [ft]
        for k in range(1, min(degree, 8) + 1):
            dk = 0.0
            ok = True
            for j in range(k + 1):
                vj = pkt["eval_fn"](a + (k / 2.0 - j) * h)
                if not math.isfinite(vj):
                    ok = False
                    break
                dk += (-1.0 if j % 2 else 1.0) * math.comb(k, j) * vj
            if not ok:
                break
            coeffs.append((dk / (h ** k)) / math.factorial(k))
        dx = x_arr - a
        out = np.zeros_like(x_arr)
        for ck in reversed(coeffs):
            out = out * dx + ck
        return out

    def update_pip(self, canvas, ctx: dict):
        x, y, t = ctx["x"], ctx["y"], ctx["t"]
        err_arr = np.abs(y - self._eval_taylor(canvas.pkt, x, t, canvas.param_n))
        err_arr[err_arr > 500.0] = np.nan
        canvas.pip_win1.title = f"PIP: 테일러 잔여 오차 |R_{canvas.param_n}(x)|"
        canvas.pip_win1.update_data(x, err_arr, t, 0.0, f"중심 a={t:.2f}, 차수 n={canvas.param_n}")

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        taylor_y = self._eval_taylor(canvas.pkt, ctx["x"], ctx["t"], canvas.param_n)
        canvas._draw_curve(painter, ctx["x"], taylor_y, rect, sc, y_span, "#06b6d4", 2.0, Qt.PenStyle.DashLine)

# [저택 6] 라그랑주 평균값 정리 (MVT)
class MeanValueTheoremMension(PIPModeMension):
    mension_id = 6
    label = "VI. 라그랑주 평균값 정리 (MVT)"

    def update_pip(self, canvas, ctx: dict):
        x, dy, sc, t, ft = ctx["x"], ctx["dy"], ctx["sc"], ctx["t"], ctx["ft"]
        a_mvt = canvas.int_a if abs(t - canvas.int_a) > 0.15 else sc.x_min + 0.5
        fa = canvas.pkt["eval_fn"](a_mvt)
        if not (math.isfinite(fa) and math.isfinite(ft) and abs(t - a_mvt) > 1e-6):
            return
        m_sec = (ft - fa) / (t - a_mvt)
        lo_m, hi_m = sorted((a_mvt, t))
        mask = (x >= lo_m) & (x <= hi_m) & np.isfinite(dy)
        c_val = float("nan")
        if np.any(mask):
            sub_x, sub_dy = x[mask], dy[mask]
            bi = int(np.argmin(np.abs(sub_dy - m_sec)))
            if abs(sub_dy[bi] - m_sec) < 0.25:
                c_val = float(sub_x[bi])
        canvas.pip_win1.title = "PIP: 평균값 정리 f'(c) = 평균변화율"
        canvas.pip_win1.update_data(
            x, dy, c_val if math.isfinite(c_val) else t, m_sec,
            f"c ≈ {c_val:.3f}, 기울기={m_sec:.2f}" if math.isfinite(c_val) else f"기울기={m_sec:.2f}",
            ys2=np.full_like(x, m_sec)
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        t, ft = ctx["t"], ctx["ft"]
        a_mvt = canvas.int_a if abs(t - canvas.int_a) > 0.15 else sc.x_min + 0.5
        fa = canvas.pkt["eval_fn"](a_mvt)
        if math.isfinite(fa) and math.isfinite(ft) and abs(t - a_mvt) > 1e-6:
            m_sec = (ft - fa) / (t - a_mvt)
            canvas._draw_curve(painter, ctx["x"], m_sec * (ctx["x"] - a_mvt) + fa, rect, sc, y_span, "#a855f7", 1.7, Qt.PenStyle.DashDotLine)

# [저택 7] 뉴턴-랩슨법 근 수렴 궤적
class NewtonRaphsonMension(PIPModeMension):
    mension_id = 7
    label = "VII. 뉴턴-랩슨 교점(근) 수렴 궤적"
    needs_n = True

    def _trace_steps(self, pkt, x0: float, max_iter: int = 10):
        xk = x0
        ks, xs_h, ys_h = [0.0], [x0], [pkt["eval_fn"](x0)]
        for k in range(1, max_iter + 1):
            fx, dfx = pkt["eval_fn"](xk), pkt["eval_df_fn"](xk)
            if not (math.isfinite(fx) and math.isfinite(dfx)) or abs(dfx) < 1e-8:
                break
            nx = xk - fx / dfx
            if not math.isfinite(nx) or abs(nx) > 1e5:
                break
            ks.append(float(k))
            xs_h.append(nx)
            ys_h.append(pkt["eval_fn"](nx))
            xk = nx
            if abs(fx) < 1e-9:
                break
        return np.array(ks), np.array(xs_h), np.array(ys_h)

    def update_pip(self, canvas, ctx: dict):
        t = ctx["t"]
        ks, xs_nr, _ = self._trace_steps(canvas.pkt, t, max_iter=max(canvas.param_n + 4, 6))
        kc = min(canvas.param_n, len(ks) - 1)
        canvas.pip_win1.title = f"PIP: 뉴턴-랩슨 수렴 궤적 (x0={t:.2f})"
        canvas.pip_win1.update_data(
            ks, xs_nr, float(kc), float(xs_nr[kc]),
            f"x_{kc} = {xs_nr[kc]:.5f}", discrete_steps=True
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        _, xs_nr, ys_nr = self._trace_steps(canvas.pkt, ctx["t"], max_iter=max(canvas.param_n + 4, 6))
        painter.setPen(QPen(QColor("#f59e0b"), 1.4, Qt.PenStyle.DotLine))
        for i in range(len(xs_nr) - 1):
            p1 = canvas._data_to_screen(xs_nr[i], ys_nr[i], rect, sc)
            p2 = canvas._data_to_screen(xs_nr[i + 1], 0.0, rect, sc)
            p3 = canvas._data_to_screen(xs_nr[i + 1], ys_nr[i + 1], rect, sc)
            painter.drawLine(p1, p2)
            painter.drawLine(p2, p3)

# [저택 8] 곡선 길이 s(x) vs 현(직선 거리)
class ArcLengthMension(PIPModeMension):
    mension_id = 8
    label = "VIII. 곡선 길이 s(x) vs 현"

    def update_pip(self, canvas, ctx: dict):
        x, y, dy, sc, t, idx_t = ctx["x"], ctx["y"], ctx["dy"], ctx["sc"], ctx["t"], ctx["idx_t"]
        a_ref = canvas.int_a
        idx_a = int(np.clip(round((a_ref - sc.x_min) / max(sc.x_max - sc.x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
        dx = x[1] - x[0]
        arc_cum = np.cumsum(np.sqrt(1.0 + np.nan_to_num(dy, nan=0.0) ** 2)) * dx
        arc_arr = np.abs(arc_cum - float(arc_cum[idx_a]))
        chord_arr = np.sqrt((x - a_ref) ** 2 + (y - float(y[idx_a])) ** 2)
        curr_s = float(arc_arr[idx_t]) if math.isfinite(arc_arr[idx_t]) else float("nan")
        curr_c = float(chord_arr[idx_t]) if math.isfinite(chord_arr[idx_t]) else float("nan")
        canvas.pip_win1.title = f"PIP: 곡선 길이 s(x) (보라색: 현)"
        canvas.pip_win1.update_data(
            x, arc_arr, t, curr_s,
            f"호={curr_s:.3f}, 현={curr_c:.3f}" if math.isfinite(curr_s) else "NaN",
            ys2=chord_arr
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        a_ref = canvas.int_a
        fa = canvas.pkt["eval_fn"](a_ref)
        ft = ctx["ft"]
        if math.isfinite(fa) and math.isfinite(ft):
            pa = canvas._data_to_screen(a_ref, fa, rect, sc)
            pt = canvas._data_to_screen(ctx["t"], ft, rect, sc)
            painter.setPen(QPen(QColor("#a855f7"), 1.8, Qt.PenStyle.DashLine))
            painter.drawLine(pa, pt)
            painter.setBrush(QBrush(QColor("#a855f7")))
            painter.drawEllipse(pa, 4.5, 4.5)

# [저택 9] 역함수 y=x 대칭 투영 & 곡률·접촉원
class InverseCurvatureMension(PIPModeMension):
    mension_id = 9
    label = "IX. 역함수 투영 & 곡률 · 접촉원"
    auto_1to1 = True

    def update_pip(self, canvas, ctx: dict):
        x, dy, d2y, t, dft, d2ft = ctx["x"], ctx["dy"], ctx["d2y"], ctx["t"], ctx["dft"], ctx["d2ft"]
        kappa_arr = np.abs(d2y) / ((1.0 + dy ** 2) ** 1.5)
        kt = abs(d2ft) / ((1.0 + dft ** 2) ** 1.5) if (math.isfinite(dft) and math.isfinite(d2ft)) else float("nan")
        r_str = f"R={1.0/kt:.2f}" if (math.isfinite(kt) and kt > 1e-4) else "R=∞"
        canvas.pip_win1.title = "PIP: 곡률 κ(x) & 접촉원 반경"
        canvas.pip_win1.update_data(x, kappa_arr, t, kt, f"κ={kt:.3f}, {r_str}" if math.isfinite(kt) else "NaN")

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        # 1) y = x 대칭선 및 역함수 곡선 (y, x) 투영
        x_span = max(abs(sc.x_max - sc.x_min), 1.0)
        canvas._draw_curve(painter, ctx["y"], ctx["x"], rect, sc, x_span, "#14b8a6", 1.7, Qt.PenStyle.DotLine)
        diag = np.linspace(min(sc.x_min, sc.y_min), max(sc.x_max, sc.y_max), 50)
        canvas._draw_curve(painter, diag, diag, rect, sc, y_span, "#6b7280", 1.0, Qt.PenStyle.DashLine)

        # 2) 접촉원 (Osculating Circle)
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        h = 1e-4
        fp, fm = canvas.pkt["eval_fn"](t + h), canvas.pkt["eval_fn"](t - h)
        d2ft = (fp - 2.0 * ft + fm) / (h * h) if (math.isfinite(fp) and math.isfinite(fm)) else float("nan")
        if math.isfinite(ft) and math.isfinite(dft) and math.isfinite(d2ft) and abs(d2ft) > 1e-6:
            nf = 1.0 + dft ** 2
            R = (nf ** 1.5) / abs(d2ft)
            cx, cy = t - (dft * nf) / d2ft, ft + nf / d2ft
            c_pt = canvas._data_to_screen(cx, cy, rect, sc)
            p_pt = canvas._data_to_screen(t, ft, rect, sc)
            rx = R / max(sc.x_max - sc.x_min, 1e-9) * rect.width()
            ry = R / max(sc.y_max - sc.y_min, 1e-9) * rect.height()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#22c55e"), 1.8))
            painter.drawEllipse(c_pt, rx, ry)
            painter.setPen(QPen(QColor("#22c55e"), 1.1, Qt.PenStyle.DotLine))
            painter.drawLine(p_pt, c_pt)

# [저택 10] 합성함수 f(g(x)) 개형 & 연쇄법칙 (보조함수 없으면 f(f(x)) 자동 자기합성)
class CompositeFuncMension(PIPModeMension):
    mension_id = 10
    label = "X. 합성함수 f(g(x)) 개형"

    def update_pip(self, canvas, ctx: dict):
        x, y, t = ctx["x"], ctx["y"], ctx["t"]
        yg = canvas.pkt.get("yg")
        inner = yg if yg is not None else y
        tag = "f(g(x))" if yg is not None else "f(f(x))"
        comp_y = np.array([canvas.pkt["eval_fn"](float(v)) if math.isfinite(v) else np.nan for v in inner])
        gt = canvas.pkt["eval_g_fn"](t) if yg is not None else ctx["ft"]
        curr_c = canvas.pkt["eval_fn"](gt) if math.isfinite(gt) else float("nan")
        canvas.pip_win1.title = f"PIP: 합성함수 {tag} 개형"
        canvas.pip_win1.update_data(
            x, comp_y, t, curr_c,
            f"{tag}|_t = {curr_c:.3f}" if math.isfinite(curr_c) else "정의역 이탈"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        t = ctx["t"]
        yg = canvas.pkt.get("yg")
        gt = canvas.pkt["eval_g_fn"](t) if yg is not None else ctx["ft"]
        fgt = canvas.pkt["eval_fn"](gt) if math.isfinite(gt) else float("nan")
        if math.isfinite(gt) and math.isfinite(fgt):
            p1 = canvas._data_to_screen(t, gt, rect, sc)
            p2 = canvas._data_to_screen(gt, gt, rect, sc)
            p3 = canvas._data_to_screen(gt, fgt, rect, sc)
            painter.setPen(QPen(QColor("#ec4899"), 1.4, Qt.PenStyle.DashLine))
            painter.drawLine(p1, p2)
            painter.drawLine(p2, p3)
            painter.setBrush(QBrush(QColor("#ec4899")))
            painter.drawEllipse(p1, 4.5, 4.5)
            painter.drawEllipse(p3, 5.0, 5.0)

# 10대 파생함수 저택 입주 명부 (순서 = 하단 콤보박스 표시 순서)
PIP_MANSIONS: list[PIPModeMension] = [
    ChainDerivativeMension(),
    TangentAreaMension(),
    TangentTriangleMension(),
    IntegralVariationMension(),
    TaylorSeriesMension(),
    MeanValueTheoremMension(),
    NewtonRaphsonMension(),
    ArcLengthMension(),
    InverseCurvatureMension(),
    CompositeFuncMension(),
]
PIP_MANSION_MAP: dict[int, PIPModeMension] = {m.mension_id: m for m in PIP_MANSIONS}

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

        # 플로팅 PIP 인스턴스 관리 (최대 2개: 주 PIP + 연쇄 2차 PIP)
        self.pip_win1 = DraggablePIPWidget(self, "PIP 1", on_close=self._on_pip_closed, on_inner_click=self._on_pip1_clicked)
        self.pip_win2 = DraggablePIPWidget(self, "PIP 2", on_close=self._on_pip_closed)
        self.pip_win1.hide()
        self.pip_win2.hide()

        self.pip_active = False          # 직접 클릭 트리거로 PIP가 열린 상태인지
        self.pip_cascade_2nd = False     # 4번 모드에서 PIP 1 클릭 시 f''(x) 연쇄 오픈 여부
        self.selected_area_rule = "func_tan"  # 1A번 모드에서 선택된 영역 유형 ("func_tan" | "tan_axes")

        # 레이어 표시 토글 상태
        self.show_f = True
        self.show_g = True
        self.analyze_f = True
        self.analyze_g = False  # 보조함수는 필요 시 [분석] 버튼으로 켜도록 기본 False 
        self.show_derivative = True
        self.show_asymptotes = True
        self.show_keypoints = True
        self.show_integral = True
        self.show_pip = True
        self.dark_mode = True
        self.symlog_y = False

        # 마우스 상태
        self.hovered_pocket = None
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
        # 마우스 상태
        self.hover_pos = None
        self.is_panning = False
        self.pan_start_pos = None
        self.pan_start_range = None  # (x_min, x_max, y_min, y_max)
        self.hovered_pocket = None

        # 개별 함수 분석 토글 상태
        self.analyze_f = True
        self.analyze_g = False

    def set_packet(self, pkt, init_a, init_b):
        if self.pkt and "cleanup_fn" in self.pkt:
            self.pkt["cleanup_fn"]()
        self.pkt = pkt
        self.hovered_pocket = None
        self.update_integral_bounds(init_a, init_b)
        self._refresh_floating_pips()
        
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

    # 마우스 인터랙션
    def mouseMoveEvent(self, event):
        self.hover_pos = event.position()
        if self.is_panning and self.pkt and self.pan_start_pos is not None and self.pan_start_range is not None:
            rect = self._plot_rect()
            x0, x1, y0, y1 = self.pan_start_range

            dx_px = event.position().x() - self.pan_start_pos.x()
            dy_px = event.position().y() - self.pan_start_pos.y()

            dx_data = -dx_px / rect.width() * (x1 - x0)

            ty0, ty1 = self._transform_y(y0), self._transform_y(y1)
            dty_data = dy_px / rect.height() * (ty1 - ty0)
            new_ymin = self._inv_transform_y(ty0 + dty_data)
            new_ymax = self._inv_transform_y(ty1 + dty_data)

            if self.on_view_changed:
                self.on_view_changed(x0 + dx_data, x1 + dx_data, new_ymin, new_ymax, False)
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
        dx, dy = self._screen_to_data(pos, rect, sc)
        mods = event.modifiers()

        # Shift+클릭 또는 PIP 분석 모드 활성 상태에서 곡선/영역 클릭 시 트리거 발동
        if event.button() == Qt.MouseButton.LeftButton and (mods & Qt.KeyboardModifier.ShiftModifier):
            self._trigger_pip_at(dx, dy)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_start_pos = pos
            self.is_panning = True
            self.pan_start_pos = pos
            self.pan_start_range = (sc.x_min, sc.x_max, sc.y_min, sc.y_max)
            
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.is_panning:
            self.is_panning = False
            moved = (event.position() - getattr(self, "_click_start_pos", event.position())).manhattanLength()
            if moved < 4 and self.show_pip and self.pkt:
                rect = self._plot_rect()
                dx, dy = self._screen_to_data(event.position(), rect, self.pkt["scale"])
                self._trigger_pip_at(dx, dy)
                return
            if self.pkt and self.on_view_changed:
                sc = self.pkt["scale"]
                self.on_view_changed(sc.x_min, sc.x_max, sc.y_min, sc.y_max, True)

    def wheelEvent(self, event):
        if not self.pkt:
            return
        rect = self._plot_rect()
        pos = event.position()
        if not rect.contains(pos):
            return

        sc = self.pkt["scale"]
        cx, cy = self._screen_to_data(pos, rect, sc)
        factor = 0.85 if event.angleDelta().y() > 0 else 1.18

        new_xmin = cx - (cx - sc.x_min) * factor
        new_xmax = cx + (sc.x_max - cx) * factor

        ty_min, ty_max = self._y_bounds(sc)
        cty = self._transform_y(cy)
        new_ymin = self._inv_transform_y(cty - (cty - ty_min) * factor)
        new_ymax = self._inv_transform_y(cty + (ty_max - cty) * factor)

        if (new_xmax - new_xmin) > 1e-4 and (new_ymax - new_ymin) > 1e-4 and self.on_view_changed:
            self.on_view_changed(new_xmin, new_xmax, new_ymin, new_ymax, True)

    #10대 파생함수 파이프라인
    def _build_pip_context(self) -> dict:
        x, y, dy, d2y = self.pkt["x"], self.pkt["y"], self.pkt["dy"], self.pkt["d2y"]
        sc, t = self.pkt["scale"], self.param_t
        idx_t = int(np.clip(round((t - sc.x_min) / max(sc.x_max - sc.x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
        return {
            "x": x, "y": y, "dy": dy, "d2y": d2y, "sc": sc, "t": t, "idx_t": idx_t,
            "ft": float(y[idx_t]) if math.isfinite(y[idx_t]) else float("nan"),
            "dft": float(dy[idx_t]) if math.isfinite(dy[idx_t]) else float("nan"),
            "d2ft": float(d2y[idx_t]) if math.isfinite(d2y[idx_t]) else float("nan"),
        }

    def _draw_common_tangent(self, painter: QPainter, rect: QRectF, sc: AScale, y_span: float, ctx: dict):
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        if math.isfinite(ft) and math.isfinite(dft):
            self._draw_curve(painter, ctx["x"], dft * (ctx["x"] - t) + ft, rect, sc, y_span, "#ef4444", 1.5, Qt.PenStyle.DashLine)
            pt = self._data_to_screen(t, ft, rect, sc)
            painter.setBrush(QBrush(QColor("#ef4444")))
            painter.setPen(QPen(QColor("#ffffff"), 1.2))
            painter.drawEllipse(pt, 5.5, 5.5)

    def _trigger_pip_at(self, dx: float, dy: float):
        mension = PIP_MANSION_MAP.get(self.pip_mode_idx)
        if mension and mension.on_canvas_click(self, dx, dy):
            return
        self.pip_active = True
        if not self.pip_win1.isVisible():
            rect = self._plot_rect()
            self.pip_win1.move(int(rect.right() - self.pip_win1.width() - 18), int(rect.bottom() - self.pip_win1.height() - 18))
            self.pip_win1.show()
            self.pip_win1.raise_()
        if self.on_point_picked:
            self.on_point_picked("t", dx)
        self._refresh_floating_pips()
        self.update()

    def _on_pip1_clicked(self):
        mension = PIP_MANSION_MAP.get(self.pip_mode_idx)
        if mension and self.pkt:
            mension.on_pip1_click(self)

    def _on_pip_closed(self, widget):
        if widget is self.pip_win1:
            self.pip_active = False
            self.pip_cascade_2nd = False
            self.pip_win2.hide()
            self.update()
        elif widget is self.pip_win2:
            self.pip_cascade_2nd = False

    def _refresh_floating_pips(self):
        if not self.pkt or not self.show_pip or not self.pip_active:
            self.pip_win1.hide()
            self.pip_win2.hide()
            return
        mension = PIP_MANSION_MAP.get(self.pip_mode_idx)
        if mension:
            mension.update_pip(self, self._build_pip_context())

    def _render_active_pip_mode(self, painter: QPainter, main_rect: QRectF, sc: AScale, y_span):
        if not self.pip_active:
            return
        mension = PIP_MANSION_MAP.get(self.pip_mode_idx)
        if mension:
            mension.render_overlay(self, painter, main_rect, sc, y_span, self._build_pip_context())
    # 메인 페인팅 파이프라인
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

        # 1. 좌표축 및 그리드 렌더링
        self._draw_grid_and_axes(painter, rect, sc)

        painter.save()
        painter.setClipRect(rect)

        # 2. 정적분 영역 채우기
        if self.show_integral and len(self.int_xs) > 1:
            self._draw_integral_area(painter, rect, sc, y_span)

        # 3. 점근선 레이어 (활성화된 함수별 분리 렌더링)
        if self.show_asymptotes:
            if self.show_f and self.analyze_f:
                self._draw_asymptotes(painter, rect, sc, y_span, self.pkt.get("asymptotes_f", self.pkt["asymptotes"]), "#d62728")
            if self.show_g and self.analyze_g and self.pkt["yg"] is not None:
                self._draw_asymptotes(painter, rect, sc, y_span, self.pkt.get("asymptotes_g", []), "#00897b")
        
        # 3-1. 두 곡선 사이 닫힌 영역 마우스 호버 하이라이트
        if self.show_f and self.show_g and self.pkt.get("yg") is not None:
            self._update_and_draw_hovered_pocket(painter, rect, sc)
        
        # 4. 함수 곡선 f(x), g(x) 및 활성화된 도함수
        if self.show_f:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["y"], rect, sc, y_span, "#2196f3", 2.5, Qt.PenStyle.SolidLine
            )
            if self.show_derivative and self.analyze_f:
                self._draw_curve(
                    painter, self.pkt["x"], self.pkt["dy"], rect, sc, y_span, "#ff9800", 1.6, Qt.PenStyle.DashLine
                )
        if self.show_g and self.pkt["yg"] is not None:
            self._draw_curve(
                painter, self.pkt["x"], self.pkt["yg"], rect, sc, y_span, "#ab47bc", 2.0, Qt.PenStyle.DashDotLine
            )
            if self.show_derivative and self.analyze_g and self.pkt.get("dyg") is not None:
                self._draw_curve(
                    painter, self.pkt["x"], self.pkt["dyg"], rect, sc, y_span, "#00acc1", 1.6, Qt.PenStyle.DashLine
                )

        # 5. 심화정보 오버레이 (주기/진폭 하이라이트 + 특징점·교점)
        if self.show_keypoints:
            if self.show_f and self.analyze_f:
                self._draw_period_and_envelope_overlay(painter, rect, sc, y_span, target="f")
            if self.show_g and self.analyze_g and self.pkt["yg"] is not None:
                self._draw_period_and_envelope_overlay(painter, rect, sc, y_span, target="g")

            active_kps = []
            if self.show_f and self.analyze_f:
                active_kps.extend(self.pkt.get("keypoints_f", self.pkt["keypoints"]))
            if self.show_g and self.analyze_g and self.pkt["yg"] is not None:
                active_kps.extend(self.pkt.get("keypoints_g", []))
            if self.show_f and self.show_g and self.pkt["yg"] is not None and (self.analyze_f or self.analyze_g):
                active_kps.extend(self.pkt.get("intersections", []))

            self._draw_keypoints(painter, rect, sc, active_kps)

        # 6. 10대 파생함수 메인 캔버스 기하 오버레이
        if self.show_pip:
            self._render_active_pip_mode(painter, rect, sc, y_span)

        painter.restore()

        # 7. 외곽 테두리, HUD, 범례, 하단 도움말/좌표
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
          "조작: 드래그(상하좌우 이동) | 휠(줌) | Shift+클릭(기준점 t)", )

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
        
        m1 = self.pkt.get("meta1")
        iv = m1["indep_var"] if m1 else "x"
        dv = m1["dep_var"] if m1 else "y"
        painter.setPen(axis_col)
        painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        painter.drawText(QRectF(rect.right() + 6, rect.bottom() - 10, 20, 20), Qt.AlignmentFlag.AlignLeft, iv)
        painter.drawText(QRectF(rect.left() - 24, rect.top() - 20, 20, 18), Qt.AlignmentFlag.AlignRight, dv)

    def _draw_curve(self, painter: QPainter, xs, ys, rect: QRectF, sc: AScale, jump_span, color_hex, width, style):
        painter.setBrush(Qt.BrushStyle.NoBrush)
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
            painter.setBrush(Qt.BrushStyle.NoBrush)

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

    def _update_and_draw_hovered_pocket(self, painter: QPainter, rect: QRectF, sc: AScale):
        if not self.hover_pos or not rect.contains(self.hover_pos) or self.is_panning:
            self.hovered_pocket = None
            return

        ix_list = sorted(self.pkt.get("intersections", []), key=lambda p: p["x"])
        if len(ix_list) < 2:
            self.hovered_pocket = None
            return

        hx, hy = self._screen_to_data(self.hover_pos, rect, sc)

        # 1. 커서 X좌표가 속한 인접 교점 구간 [x0, x1] 탐색
        target_bounds = None
        for k in range(len(ix_list) - 1):
            x0, x1 = ix_list[k]["x"], ix_list[k + 1]["x"]
            if (x1 - x0) > 1e-5 and x0 <= hx <= x1:
                target_bounds = (x0, x1)
                break

        if target_bounds is None:
            self.hovered_pocket = None
            return

        # 2. 커서 Y좌표가 실제로 두 곡선 f(hx)와 g(hx) 사이에 있는지 판정
        fy = self.pkt["eval_fn"](hx)
        gy = self.pkt["eval_g_fn"](hx)
        if not (math.isfinite(fy) and math.isfinite(gy)):
            self.hovered_pocket = None
            return

        lo_y, hi_y = (fy, gy) if fy <= gy else (gy, fy)
        if not (lo_y <= hy <= hi_y):
            self.hovered_pocket = None
            return

        x0, x1 = target_bounds

        # 3. 구간 내부에 수직 점근선(불연속점)이 끼어 있으면 닫힌 영역이 아니므로 제외
        for asymp in self.pkt.get("asymptotes_f", []) + self.pkt.get("asymptotes_g", []):
            if asymp["confirmed"] and asymp["type"] == 0:
                if x0 < asymp["value"] < x1:
                    self.hovered_pocket = None
                    return

        # 4. 캐시 미스 시에만 C 심프슨 1/3 적분 및 샘플링 수행
        if self.hovered_pocket is None or self.hovered_pocket["bounds"] != target_bounds:
            int_f = self.pkt["integrate_fn"](x0, x1)
            int_g = self.pkt["integrate_g_fn"](x0, x1)
            if not (math.isfinite(int_f) and math.isfinite(int_g)):
                self.hovered_pocket = None
                return

            area = abs(int_f - int_g)
            
            self.hovered_pocket = {
                "bounds": target_bounds,
                "area": area,
                "sym": restore_exact_symbol(area),
                "x0_sym": restore_exact_symbol(x0),
                "x1_sym": restore_exact_symbol(x1),
            }

        hp = self.hovered_pocket

        # 5. 커서 근처 플로팅 넓이 배지 출력
        area_val = hp["area"]
        sym_str = hp["sym"]
        range_line = f"정적분 구간: [{hp['x0_sym']}, {hp['x1_sym']}]"
        area_line = (
            f"∫ |f - g| dx = {sym_str}  (≈ {area_val:.6f})"
            if not re.fullmatch(r"-?\d+\.\d+", sym_str)
            else f"∫ |f - g| dx = {area_val:.6f}"
        )
        badge_w = max(len(area_line) * 7.5 + 24, 195)
        badge_h = 46
        bx = min(self.hover_pos.x() + 16, rect.right() - badge_w - 8)
        by = max(self.hover_pos.y() - badge_h - 12, rect.top() + 8)
        badge = QRectF(bx, by, badge_w, badge_h)

        bg = QColor(24, 34, 32, 240) if self.dark_mode else QColor(255, 255, 255, 242)
        fg = QColor("#ecfdf5") if self.dark_mode else QColor("#064e3b")
        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(QColor("#10b981"), 1.4))
        painter.drawRoundedRect(badge, 6, 6)

        painter.setPen(fg)
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        painter.drawText(
            badge.adjusted(10, 5, -10, -5),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{range_line}\n{area_line}",
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)  # 다음 순서인 _draw_curve가 곡선 내부를 채우지 않도록 초기화
        
    def _compute_period_visual_meta(self, target="f"):
        if target == "g":
            T = float(self.pkt.get("period_val_g", float("nan")))
            T_lbl = self.pkt.get("period_label_g", f"{T:.3g}")
            eval_fn = self.pkt.get("eval_g_fn")
        else:
            T = float(self.pkt.get("period_val_f", self.pkt.get("period_val", float("nan"))))
            T_lbl = self.pkt.get("period_label_f", self.pkt.get("period_label", f"{T:.3g}"))
            eval_fn = self.pkt.get("eval_fn")

        if eval_fn is None or not math.isfinite(T) or T <= 1e-6:
            return None

        ts = np.linspace(0.0, T, 400)
        ys = np.array([eval_fn(float(v)) for v in ts], dtype=float)
        valid = ys[np.isfinite(ys)]
        if len(valid) < 10:
            return None

        y_max_p = float(np.max(valid))
        y_min_p = float(np.min(valid))
        y_mid = 0.5 * (y_max_p + y_min_p)

        sc = self.pkt["scale"]
        view_mid = 0.5 * (sc.x_min + sc.x_max)
        scan_x = np.linspace(view_mid - T, view_mid + T, 500)
        scan_y = np.array([eval_fn(float(v)) for v in scan_x], dtype=float)

        t0 = None
        for i in range(len(scan_x) - 1):
            d1, d2 = scan_y[i] - y_mid, scan_y[i + 1] - y_mid
            if math.isfinite(d1) and math.isfinite(d2) and d1 * d2 <= 0:
                cand = 0.5 * (scan_x[i] + scan_x[i + 1])
                snap = round(cand * 10.0) / 10.0
                if abs(cand - snap) < 1e-3:
                    cand = snap
                if sc.x_min <= cand and cand + T <= sc.x_max:
                    t0 = cand
                    break
        if t0 is None:
            t0 = max(sc.x_min, view_mid - 0.5 * T)

        return {
            "T": T,
            "T_label": T_lbl,
            "t0": t0,
            "t1": t0 + T,
            "y_max": y_max_p,
            "y_min": y_min_p,
            "y_mid": y_mid,
            "eval_fn": eval_fn,
        }

    def _draw_period_and_envelope_overlay(self, painter: QPainter, rect: QRectF, sc: AScale, y_span, target="f"):
        pmeta = self._compute_period_visual_meta(target)
        if not pmeta:
            return

        y_max_p, y_min_p, y_mid = pmeta["y_max"], pmeta["y_min"], pmeta["y_mid"]
        t0, t1 = pmeta["t0"], pmeta["t1"]

        for yv, col_hex, style in (
            (y_max_p, "#ef4444", Qt.PenStyle.DotLine),
            (y_mid,   "#6b7280", Qt.PenStyle.DashLine),
            (y_min_p, "#22c55e", Qt.PenStyle.DotLine),
        ):
            if sc.y_min <= yv <= sc.y_max:
                py = self._data_to_screen(0, yv, rect, sc).y()
                painter.setPen(QPen(QColor(col_hex), 1.3, style))
                painter.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))

        hx = np.linspace(t0, t1, 320)
        hy = np.array([pmeta["eval_fn"](float(v)) for v in hx], dtype=float)
        hi_color = "#ff5722" if target == "f" else "#e91e63"
        self._draw_curve(painter, hx, hy, rect, sc, y_span, hi_color, 3.8, Qt.PenStyle.SolidLine)

        p_start = self._data_to_screen(t0, y_mid, rect, sc)
        p_end = self._data_to_screen(t1, y_mid, rect, sc)
        purple = QColor("#a855f7") if self.dark_mode else QColor("#8b008b")

        painter.setPen(QPen(purple, 1.3, Qt.PenStyle.DashLine))
        painter.drawLine(p_start, QPointF(p_start.x(), rect.bottom()))
        painter.drawLine(p_end, QPointF(p_end.x(), rect.bottom()))

        painter.setPen(QPen(purple, 2.2))
        painter.drawLine(p_start, p_end)
        for tip_x, dir_s in ((p_start.x(), 1), (p_end.x(), -1)):
            painter.drawPolygon(QPolygonF([
                QPointF(tip_x, p_start.y()),
                QPointF(tip_x + dir_s * 8, p_start.y() - 4),
                QPointF(tip_x + dir_s * 8, p_start.y() + 4),
            ]))
        painter.setBrush(QBrush(purple))
        painter.drawEllipse(p_start, 4.5, 4.5)
        painter.drawEllipse(p_end, 4.5, 4.5)

        mid_x = 0.5 * (p_start.x() + p_end.x())
        badge = QRectF(mid_x - 62, p_start.y() - 28, 124, 22)
        painter.setBrush(QBrush(QColor("#1e1e24") if self.dark_mode else QColor("#ffffff")))
        painter.setPen(QPen(purple, 1.5))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        prefix = "g" if target == "g" else "f"
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"T({prefix}) = {pmeta['T_label']}")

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
        
    def _draw_asymptotes(self, painter: QPainter, rect: QRectF, sc: AScale, y_span, asymp_list, v_color="#d62728"):
        painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        for asymp in asymp_list:
            if not asymp["confirmed"]:
                continue
            a_type = asymp["type"]
            eq_lbl = asymp["equation"]
            if a_type == 0:
                pt = self._data_to_screen(asymp["value"], 0, rect, sc)
                if rect.left() <= pt.x() <= rect.right():
                    painter.setPen(QPen(QColor(v_color), 1.5, Qt.PenStyle.DotLine))
                    painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))
                    painter.drawText(QRectF(pt.x() + 4, rect.top() + 8, 95, 16), Qt.AlignmentFlag.AlignLeft, eq_lbl)
            elif a_type == 1:
                pt = self._data_to_screen(0, asymp["value"], rect, sc)
                if rect.top() <= pt.y() <= rect.bottom():
                    painter.setPen(QPen(QColor("#8c564b"), 1.5, Qt.PenStyle.DotLine))
                    painter.drawLine(QPointF(rect.left(), pt.y()), QPointF(rect.right(), pt.y()))
                    painter.drawText(QRectF(rect.left() + 8, pt.y() - 18, 105, 16), Qt.AlignmentFlag.AlignLeft, eq_lbl)
            elif asymp["curve_y"] is not None:
                self._draw_curve(
                    painter, self.pkt["x"], asymp["curve_y"], rect, sc, y_span, "#8c564b", 1.5, Qt.PenStyle.DotLine
                )

    def _draw_keypoints(self, painter: QPainter, rect: QRectF, sc: AScale, kp_list):
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        r = 5.2
        placed_boxes = []
        p0 = self._data_to_screen(0, 0, rect, sc)

        for kp in kp_list:
            pt = self._data_to_screen(kp["x"], kp["y"], rect, sc)
            if not rect.contains(pt):
                continue

            kp_type = kp["type"]
            t_name, color_hex, shape = KP_TYPE_STYLES.get(kp_type, ("특징점", "#000000", "circle"))
            color = QColor(color_hex)

            if kp_type in (2, 3, 4, 5):
                drop_col = QColor(color)
                drop_col.setAlpha(110)
                painter.setPen(QPen(drop_col, 1.0, Qt.PenStyle.DotLine))
                if sc.y_min <= 0 <= sc.y_max:
                    painter.drawLine(pt, QPointF(pt.x(), p0.y()))
                if sc.x_min <= 0 <= sc.x_max:
                    painter.drawLine(pt, QPointF(p0.x(), pt.y()))

            if shape == "hole":
                painter.setBrush(QBrush(QColor("#181a1f") if self.dark_mode else QColor("#ffffff")))
                painter.setPen(QPen(color, 2.2))
                painter.drawEllipse(pt, r, r)
            else:
                painter.setBrush(QBrush(color))
                painter.setPen(QPen(QColor("#ffffff"), 1.1))
                if shape == "square":
                    painter.drawRect(QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2))
                elif shape == "triangle_up":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.35),
                        QPointF(pt.x() - r * 1.15, pt.y() + r),
                        QPointF(pt.x() + r * 1.15, pt.y() + r),
                    ]))
                elif shape == "triangle_down":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() + r * 1.35),
                        QPointF(pt.x() - r * 1.15, pt.y() - r),
                        QPointF(pt.x() + r * 1.15, pt.y() - r),
                    ]))
                elif shape == "diamond":
                    painter.drawPolygon(QPolygonF([
                        QPointF(pt.x(), pt.y() - r * 1.35),
                        QPointF(pt.x() + r * 1.35, pt.y()),
                        QPointF(pt.x(), pt.y() + r * 1.35),
                        QPointF(pt.x() - r * 1.35, pt.y()),
                    ]))
                elif shape == "star":
                    star_pts = []
                    for k in range(10):
                        ang = -math.pi / 2 + k * (math.pi / 5)
                        rad = (r * 1.45) if (k % 2 == 0) else (r * 0.62)
                        star_pts.append(QPointF(pt.x() + rad * math.cos(ang), pt.y() + rad * math.sin(ang)))
                    painter.drawPolygon(QPolygonF(star_pts))
                else:
                    painter.drawEllipse(pt, r, r)

            lbl = f"{t_name} {kp['label']}" if kp_type in (2, 3, 4, 5, 6) else kp["label"]
            lbl_w = max(len(lbl) * 6.8 + 10, 52)
            offsets = [(8, -20), (8, 6), (-lbl_w - 6, -20), (-lbl_w - 6, 6), (8, -36), (8, 22)]
            chosen_rect = QRectF(pt.x() + 8, pt.y() - 20, lbl_w, 17)
            for ox, oy in offsets:
                cand = QRectF(pt.x() + ox, pt.y() + oy, lbl_w, 17)
                if rect.contains(cand) and not any(cand.intersects(b) for b in placed_boxes):
                    chosen_rect = cand
                    break
            placed_boxes.append(chosen_rect)

            pill_bg = QColor(24, 26, 31, 205) if self.dark_mode else QColor(255, 255, 255, 215)
            painter.setBrush(QBrush(pill_bg))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(chosen_rect.adjusted(-2, 0, 2, 0), 3, 3)

            painter.setPen(color)
            painter.drawText(chosen_rect, Qt.AlignmentFlag.AlignCenter, lbl)

    def _draw_legend_box(self, painter: QPainter, rect: QRectF):
        m1 = self.pkt.get("meta1")
        m2 = self.pkt.get("meta2")
        f_disp = format_clean_expr(m1["rhs_display"]) if m1 else format_clean_expr(self.pkt["f_expr"])
        f_lbl = m1["func_label"] if m1 else "f(x)"
        g_disp = format_clean_expr(m2["rhs_display"]) if m2 else format_clean_expr(self.pkt["g_expr"])
        g_lbl = m2["func_label"] if m2 else "g(x)"

        items = []
        if self.show_f:
            items.append(("#2196f3", f"{f_lbl} = {f_disp}"))
            if self.show_derivative and self.analyze_f:
                items.append(("#ff9800", f"도함수 {format_deriv_label(f_lbl)}"))

        if self.show_g and self.pkt["yg"] is not None:
            items.append(("#ab47bc", f"{g_lbl} = {g_disp}"))
            if self.show_derivative and self.analyze_g and self.pkt.get("dyg") is not None:
                items.append(("#00acc1", f"도함수 {format_deriv_label(g_lbl)}"))

        if self.show_keypoints:
            for tgt, is_on, hi_col in (("f", self.show_f and self.analyze_f, "#ff5722"), ("g", self.show_g and self.analyze_g and self.pkt["yg"] is not None, "#e91e63")):
                if is_on:
                    pmeta = self._compute_period_visual_meta(tgt)
                    if pmeta:
                        items.append((hi_col, f"Period({tgt}) T = {pmeta['T_label']}"))
                        items.append(("#6b7280", f"Center({tgt}) y = {restore_exact_symbol(pmeta['y_mid'])}"))

        if self.show_asymptotes:
            if self.show_f and self.analyze_f:
                for a in self.pkt.get("asymptotes_f", self.pkt["asymptotes"]):
                    if a["confirmed"]:
                        items.append(("#8c564b", f"점근선({f_lbl}): {a['equation']}"))
            if self.show_g and self.analyze_g and self.pkt["yg"] is not None:
                for a in self.pkt.get("asymptotes_g", []):
                    if a["confirmed"]:
                        items.append(("#00897b", f"점근선({g_lbl}): {a['equation']}"))

        if not items:
            return

        box_h = 14 + len(items) * 19
        box_w = 250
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

# 5. PyQt6 통합 메인 윈도우
class CalcTechMainWindow(QMainWindow):

    def __init__(self, engine: CalcTechEngine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("CalcTech 통합 미적분·점근선·파생함수 분석 워크벤치 (PyQt6)")
        self.resize(1400, 860)
        self.dark_mode = True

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
        
        editor_dll = load_calctech_dll()
        self.editor1 = FormulaEditorWidget(editor_dll, curve_color="#2196f3", default_analysis=True)
        self.editor2 = FormulaEditorWidget(editor_dll, curve_color="#ab47bc", default_analysis=False)


        # 1. 상단 통합 컨트롤 바 (가로축 범위 + 4대 기능 블록 + 수식창 접기/펼치기)
        top_container = QVBoxLayout()
        top_container.setSpacing(4)

        range_row = QHBoxLayout()
        range_row.setSpacing(8)

        self.lbl_range = QLabel("x 범위:")
        self.edit_xmin = QLineEdit("-5.0")
        self.edit_xmin.setMaximumWidth(58)
        self.edit_xmax = QLineEdit("6.0")
        self.edit_xmax.setMaximumWidth(58)

        range_row.addWidget(self.lbl_range)
        range_row.addWidget(self.edit_xmin)
        range_row.addWidget(QLabel("~"))
        range_row.addWidget(self.edit_xmax)

        def _make_sep():
            sep = QLabel("|")
            sep.setStyleSheet("color: #4b5563; padding: 0 2px;")
            return sep

        # [블록 I] 기하·미적분 분석 레이어 (핵심만 기본 ON)
        range_row.addWidget(_make_sep())
        self.chk_kp = QCheckBox("심화정보")
        self.chk_kp.setChecked(True)
        self.chk_asymp = QCheckBox("점근선")
        self.chk_asymp.setChecked(True)
        self.chk_deriv = QCheckBox("도함수")
        self.chk_deriv.setChecked(False)
        for chk in (self.chk_kp, self.chk_asymp, self.chk_deriv):
            chk.toggled.connect(self._on_toggle_options)
            range_row.addWidget(chk)

        # [블록 II] 인터랙티브 도구 모드 (필요 시 활성화)
        range_row.addWidget(_make_sep())
        self.chk_int = QCheckBox("정적분 영역")
        self.chk_int.setChecked(False)
        self.chk_pip = QCheckBox("PIP 분석")
        self.chk_pip.setChecked(False)
        for chk in (self.chk_int, self.chk_pip):
            chk.toggled.connect(self._on_toggle_options)
            range_row.addWidget(chk)

        # [블록 III] 눈금 단위 보정 기준 (주함수 / 보조함수 / 1:1 등비율) + SymLog
        range_row.addWidget(_make_sep())
        self.combo_scale_target = QComboBox()
        self.combo_scale_target.addItems([
            "눈금: 주함수 기준",
            "눈금: 보조함수 기준",
            "눈금: 1:1 보정",
        ])
        self.combo_scale_target.setStyleSheet(
            "QComboBox { background: #2b2b2b; color: #e5e7eb; border: 1px solid #4b5563; "
            "border-radius: 4px; padding: 2px 8px; font-size: 11px; }"
        )
        self.combo_scale_target.currentIndexChanged.connect(
            lambda _: self.analyze_formula() if self.canvas.pkt else None
        )
        range_row.addWidget(self.combo_scale_target)

        self.chk_symlog = QCheckBox("SymLog")
        self.chk_symlog.setChecked(False)
        self.chk_symlog.toggled.connect(self._on_toggle_options)
        range_row.addWidget(self.chk_symlog)

        self.btn_toggle_editors = QPushButton("▲ 수식창 접기")
        self.btn_toggle_editors.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_toggle_editors.setStyleSheet(
            "QPushButton { background: #2b2b2b; color: #d1d5db; border: 1px solid #4b5563; "
            "border-radius: 4px; padding: 3px 10px; font-size: 11px; }"
            "QPushButton:hover { background: #374151; }"
        )
        range_row.addWidget(self.btn_toggle_editors)
        top_container.addLayout(range_row)

        self.editors_widget = QWidget()
        editors_row = QHBoxLayout(self.editors_widget)
        editors_row.setContentsMargins(0, 0, 0, 0)
        editors_row.setSpacing(10)

        def _sync_editors_height(_=None):
            h = max(self.editor1.canvas_frame.height(), self.editor2.canvas_frame.height())
            self.editor1.canvas_frame.setFixedHeight(h)
            self.editor2.canvas_frame.setFixedHeight(h)

        def _toggle_editors():
            will_show = not self.editors_widget.isVisible()
            self.editors_widget.setVisible(will_show)
            self.btn_toggle_editors.setText("▲ 수식창 접기" if will_show else "▼ 수식창 펼치기")
            if will_show:
                self.editor1.setFocus()

        self.btn_toggle_editors.clicked.connect(_toggle_editors)

        self.editor1.heightChanged.connect(_sync_editors_height)
        self.editor2.heightChanged.connect(_sync_editors_height)
        self.editor1.tabPressed.connect(self.editor2.setFocus)
        self.editor2.tabPressed.connect(self.editor1.setFocus)

        self.editor1.visibilityToggled.connect(lambda v: (setattr(self.canvas, "show_f", v), self.canvas.update()))
        self.editor2.visibilityToggled.connect(lambda v: (setattr(self.canvas, "show_g", v), self.canvas.update()))

        self.editor1.analysisToggled.connect(lambda v: (setattr(self.canvas, "analyze_f", v), self.canvas.update()))
        self.editor2.analysisToggled.connect(lambda v: (setattr(self.canvas, "analyze_g", v), self.canvas.update()))

        self.editor1.formulaConfirmed.connect(lambda _: self.analyze_formula())
        self.editor2.formulaConfirmed.connect(lambda _: self.analyze_formula())

        editors_row.addWidget(self.editor1, stretch=1)
        editors_row.addWidget(self.editor2, stretch=1)

        top_container.addWidget(self.editors_widget)
        root_layout.addLayout(top_container)

        # 2. 중앙 스플리터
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

        self.pip_timeline_bar = QWidget()
        self.pip_timeline_bar.setStyleSheet("background: #181a1f; border-top: 1px solid #374151;")
        tl_row = QHBoxLayout(self.pip_timeline_bar)
        tl_row.setContentsMargins(10, 5, 10, 5)
        tl_row.setSpacing(10)

        self.combo_pip_bottom = QComboBox()
        self.combo_pip_bottom.addItems([m.label for m in PIP_MANSIONS])
        self.combo_pip_bottom.setStyleSheet(
            "QComboBox { background: #262932; color: #f3f4f6; border: 1px solid #4b5563; border-radius: 4px; padding: 3px 8px; }"
        )
        tl_row.addWidget(self.combo_pip_bottom)

        self.lbl_pip_t = QLabel("t = 1.00 (곡선을 클릭해 PIP 열기 / 창 드래그 이동)")
        self.lbl_pip_t.setStyleSheet("color: #d1d5db; font-family: Consolas, 'Malgun Gothic'; font-size: 11px;")
        tl_row.addWidget(self.lbl_pip_t)

        self.slider_pip_t = QSlider(Qt.Orientation.Horizontal)
        self.slider_pip_t.setRange(0, 1000)
        self.slider_pip_t.setValue(500)
        tl_row.addWidget(self.slider_pip_t, stretch=1)

        self.lbl_pip_n = QLabel("n = 4")
        self.lbl_pip_n.setStyleSheet("color: #67e8f9; font-family: Consolas; font-size: 11px;")
        self.slider_pip_n = QSlider(Qt.Orientation.Horizontal)
        self.slider_pip_n.setRange(0, 10)
        self.slider_pip_n.setValue(4)
        self.slider_pip_n.setMaximumWidth(130)
        tl_row.addWidget(self.lbl_pip_n)
        tl_row.addWidget(self.slider_pip_n)
        self.lbl_pip_n.hide()
        self.slider_pip_n.hide()

        root_layout.addWidget(self.pip_timeline_bar)
        self.pip_timeline_bar.hide()

        self.combo_pip_bottom.currentIndexChanged.connect(lambda idx: (
            self.combo_scale_target.setCurrentIndex(2) if PIP_MANSIONS[idx].auto_1to1 else None,
            self._on_slider_changed()
        ))
        self.slider_pip_t.valueChanged.connect(self._on_slider_changed)
        self.slider_pip_n.valueChanged.connect(self._on_slider_changed)

        side_panel.hide()
        
    def _clear_workspace(self):
        self.canvas.clear_canvas()
        self.report_box.setPlainText("캔버스가 초기화되었습니다. [수식 분석 및 렌더링] 버튼을 눌러주세요.")

    def _val_to_slider(self, val: float) -> int:
        ratio = (val - self.x_min) / max(self.x_max - self.x_min, 1e-9)
        return int(round(max(0.0, min(1.0, ratio)) * 1000))

    def _slider_to_x(self, slider_val: int) -> float:
        return self.x_min + (self.x_max - self.x_min) * (slider_val / 1000.0)

    def analyze_formula(self, init_a=None, init_b=None, preserve_y=None):
        try:
            raw1 = self.editor1.get_plain_expr().strip()
            raw2 = self.editor2.get_plain_expr().strip()
            if not raw1 and not raw2:
                raise ValueError("수식을 입력해주세요.")

            calc1 = evaluate_calculator_input(raw1) if raw1 else None
            self.editor1.set_calc_result(calc1["symbolic"], calc1["numeric"]) if calc1 else self.editor1.clear_calc_result()

            # 1) 왼쪽 입력창이 int(...) 정적분이면 피적분함수를 그래프로 그리고 적분 구간 음영 활성화
            if calc1 and calc1["kind"] == "integral":
                a_b, b_b = calc1["int_bounds"]
                lo, hi = min(a_b, b_b), max(a_b, b_b)
                pad = max(1.0, (hi - lo) * 0.35)
                self.edit_xmin.setText(f"{lo - pad:.4g}")
                self.edit_xmax.setText(f"{hi + pad:.4g}")
                meta1 = parse_equation_meta(calc1["plot_expr"], default_func="f")
                meta1["indep_var"] = calc1["indep_var"]
                meta1["func_label"] = f"f({calc1['indep_var']})"
                init_a, init_b = a_b, b_b
                self.chk_int.setChecked(True)
            elif calc1 and calc1["kind"] == "scalar":
                # 순수 계산기 모드 (예: e - 1) -> 결과 배지만 표시하고 종료
                return
            else:
                meta1 = parse_equation_meta(raw1, default_func="f")

            # 2) 오른쪽 입력창 판별 (계산기 식이면 결과 배지만 띄우고 보조곡선에서는 제외)
            calc2 = evaluate_calculator_input(raw2, ref_meta=meta1) if raw2 else None
            self.editor2.set_calc_result(calc2["symbolic"], calc2["numeric"]) if calc2 else self.editor2.clear_calc_result()

            meta2 = None
            if raw2 and calc2 is None:
                meta2 = parse_equation_meta(
                    raw2,
                    default_func="g",
                    locked_indep=meta1["indep_var"],
                    locked_dep=meta1["dep_var"],
                )
            x_min = float(self.edit_xmin.text())
            x_max = float(self.edit_xmax.text())
            if x_max <= x_min:
                raise ValueError("범위 최댓값이 최솟값보다 커야 합니다.")
        except ValueError as e:
            QMessageBox.warning(self, "입력 오류", str(e))
            return

        try:
            pkt = self.engine.run_pipeline(
                f_expr=meta1["c_expr"],
                g_expr=meta2["c_expr"] if meta2 else None,
                x_range=(x_min, x_max),
                canvas_width_px=max(self.canvas.width(), 800),
                pi_mode=False,
                scale_target=self.combo_scale_target.currentIndex(),
            )
        except Exception as e:
            QMessageBox.critical(self, "수식 분석 오류", str(e))
            return
        
        pkt["meta1"] = meta1
        pkt["meta2"] = meta2
        self.lbl_range.setText(f"{meta1['indep_var']} 범위:")
        self.chk_deriv.setText(f"도함수 {format_deriv_label(meta1['func_label'])}")
        self.combo_scale_target.setItemText(0, f"눈금: {meta1['func_label']} 기준")
        self.combo_scale_target.setItemText(1, f"눈금: {meta2['func_label']} 기준" if meta2 else "눈금: 보조함수 기준")

        sc = pkt["scale"]
        if preserve_y is not None:
            sc.y_min, sc.y_max = preserve_y
            if not sc.is_1to1_locked:
                sc.y_tick_step = max((sc.y_max - sc.y_min) / 8.0, 1e-6)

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
        mension = PIP_MANSIONS[self.combo_pip_bottom.currentIndex()]
        t = self._slider_to_x(self.slider_pip_t.value())
        n = self.slider_pip_n.value()
        a = self._slider_to_x(self.slider_a.value())
        b = self._slider_to_x(self.slider_b.value())

        self.lbl_pip_n.setVisible(mension.needs_n)
        self.slider_pip_n.setVisible(mension.needs_n)
        self.lbl_pip_n.setText(f"차수 n={n}" if mension.mension_id == 5 else f"스텝 k={n}")
        self.lbl_pip_t.setText(f"t = {t:.3f}  (PIP 창 드래그 이동 가능)")

        self.lbl_a.setText(f"시작점 a = {a:.2f}")
        self.lbl_b.setText(f"끝점 b = {b:.2f}")

        self.canvas.set_params(mension.mension_id, t, n, a, b)
        self.canvas._refresh_floating_pips()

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
        self.pip_timeline_bar.setVisible(self.chk_pip.isChecked())
        self.canvas._refresh_floating_pips()
        self.canvas.update()

    def _on_canvas_view_changed(self, new_xmin: float, new_xmax: float, new_ymin: float, new_ymax: float, reanalyze: bool):
        self.x_min, self.x_max = new_xmin, new_xmax
        self.edit_xmin.setText(f"{new_xmin:.3f}")
        self.edit_xmax.setText(f"{new_xmax:.3f}")
        if reanalyze:
            cur_a = self._slider_to_x(self.slider_a.value())
            cur_b = self._slider_to_x(self.slider_b.value())
            self.analyze_formula(init_a=cur_a, init_b=cur_b, preserve_y=(new_ymin, new_ymax))
        elif self.canvas.pkt:
            sc = self.canvas.pkt["scale"]
            sc.x_min, sc.x_max = new_xmin, new_xmax
            sc.y_min, sc.y_max = new_ymin, new_ymax
            if not sc.is_1to1_locked:
                sc.y_tick_step = max((new_ymax - new_ymin) / 8.0, 1e-6)
            self.canvas.update()
    
    def _on_canvas_point_picked(self, kind: str, payload):
        if kind == "t":
            self.slider_t.setValue(self._val_to_slider(payload))
            self.slider_pip_t.blockSignals(True)
            self.slider_pip_t.setValue(self._val_to_slider(payload))
            self.slider_pip_t.blockSignals(False)
            self.lbl_pip_t.setText(f"t = {payload:.3f}  (PIP 창을 드래그해서 위치를 옮겨보세요)")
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

# 6. 애플리케이션 엔트리 포인트
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Malgun Gothic", 9))

    engine = CalcTechEngine()
    window = CalcTechMainWindow(engine)
    window.show()
    sys.exit(app.exec())
