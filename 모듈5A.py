import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
from fractions import Fraction
import re
import math
import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field
from 모듈5B import FormulaEditorWidget, load_calctech_dll
import numpy as np
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QEvent, QTimer
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QKeyEvent,
    QPainter, QPainterPath, QPen, QPolygonF,)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QSlider, QSplitter, QTextEdit, QVBoxLayout, QWidget,
    QSizePolicy, QSpinBox, QDoubleSpinBox)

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

def _parse_calc_expr(expr_str: str, local_syms: dict):
    merged_locals = {
        "frac": lambda a, b: a / b,
        "root": lambda n, x: x ** (sp.Integer(1) / n),
        "logbase": lambda base, val: sp.log(val, base),
        "int": lambda a, b, body, var: sp.integrate(body, (var, a, b)),
        "indef_int": lambda body, var: sp.integrate(body, var),
        "diff": lambda body, var, order=1: sp.diff(body, var, int(order)),
        "sum": lambda var, start, end, body: sp.summation(body, (var, start, end)),
        "prod": lambda var, start, end, body: sp.product(body, (var, start, end)),
        **local_syms,
    }
    return parse_expr(
        expr_str.strip(),
        local_dict=merged_locals,
        transformations=_CALC_TRANSFORMS,
    )
def _safe_sym_to_float(val_sym) -> float:
    try:
        # Fresnel/특수함수 또는 이상적분 결과도 수치 적분으로 한 번 더 시도
        num_expr = sp.N(val_sym, 15)
        if num_expr.is_real and num_expr.is_number:
            return float(num_expr)
        return float("nan")
    except (TypeError, ValueError):
        return float("nan")
def _limit_to_float(val_sym) -> float:
    if val_sym == sp.oo:
        return float("inf")
    if val_sym == -sp.oo:
        return float("-inf")
    if val_sym.is_finite:
        return _safe_sym_to_float(sp.N(val_sym, 15))
    return float("nan")
def _format_envelope_expr(expr) -> str:
    s = str(expr)
    # 1. SymPy의 자연로그 log(...) -> ln(...) 변환
    s = re.sub(r'\blog\(', 'ln(', s)
    # 2. Abs(...) -> |...| 변환 (단일 인자 기준)
    s = re.sub(r'\bAbs\(([^()]+(?:\([^()]*\)[^()]*)*)\)', r'|\1|', s)
    return s

# region 1. C 구조체 및 열거형 매핑 ("CalcTech공용두꺼비집.h" 기준)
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
        ("x", c_double),
        ("y", c_double),
        ("type", c_int),  # 0:X절편, 1:Y절편, 2:극대, 3:극소, 4:변곡, 5:교점, 6:Hole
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

# endregion

# region 2. 무리수.초월수 기호 복원기 & π 분수 눈금 포맷터
def restore_symbolic_irrational(val: float, eps: float = 1e-7) -> str:
    if val is None or math.isnan(val) or math.isinf(val):
        return "NaN"
    if abs(val) < eps:
        return "0"

    # 1. 정수 판별
    r_int = round(val)
    if abs(val - r_int) < eps:
        return f"{int(r_int)}"

    # 2. π의 유리수 배수 판별 (분모 100 유리수 근사보다 우선)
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

    # 3. 순수 제곱근 √(d) 판별 (제곱 시 오차 2√d 배 증폭 보정)
    sq = val * val
    r_sq = round(sq)
    if 2 <= r_sq <= 200 and abs(sq - r_sq) < eps * 3.0:
        d = int(r_sq)
        if math.isqrt(d) ** 2 != d:
            return f"{'-' if val < 0 else ''}√({d})"

    # 4. 일반 유리수 판별 (무리수 오탐 방지를 위해 오차 상한 1e-6 제한)
    rat_eps = min(eps, 1e-6)
    for q in range(2, 101):
        p_dbl = round(val * q)
        if abs(val - p_dbl / q) < rat_eps:
            p = int(p_dbl)
            g = math.gcd(p, q)
            p //= g
            rq = q // g
            return f"{p}" if rq == 1 else f"{p}/{rq}"

    # 5. 기호 복원 불가 시 소수점 문자열 반환 (restore_exact_symbol의 e, π 조합 탐색과 연계)
    return f"{val:.6f}"
def _split_top_level_eq(s: str) -> list[str]:
    """괄호 밖(최상위 레벨)의 단일 '='를 기준으로 식을 분리해 리스트로 반환합니다."""
    if not s or not s.strip():
        return []
    parts: list[str] = []
    depth = 0
    start = 0
    n = len(s)

    for i, ch in enumerate(s):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0:
            prev_ch = s[i - 1] if i > 0 else ""
            next_ch = s[i + 1] if i + 1 < n else ""
            if prev_ch in "=!<>:" or next_ch == "=":
                continue
            parts.append(s[start:i].strip())
            start = i + 1

    parts.append(s[start:].strip())
    return parts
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
def _parse_calc_func_def(raw_expr: str) -> tuple[str, str, str] | None:
    """예: 'f(x) = x^2 + 1' 또는 's(t) = sin(t) + 2t' -> ('f', 'x', 'x^2 + 1')"""
    s = _normalize_constants(raw_expr.strip())
    parts = _split_top_level_eq(s)
    if len(parts) != 2:
        return None
    lhs, rhs = parts[0].strip(), parts[1].strip()
    m = re.fullmatch(r"([a-zA-Z])\s*\(\s*([a-zA-Z])\s*\)", lhs)
    if not m or not rhs:
        return None
    fname, param = m.group(1), m.group(2)
    if fname in RESERVED_TOKENS or param in RESERVED_TOKENS:
        return None
    return fname, param, rhs
def _expand_user_funcs(expr_str: str, func_defs: dict[str, tuple[str, str]], local_syms: dict) -> str:
    """수식 내 f(arg), f'(arg) 호출을 정의된 함수식으로 치환 (예: f(k) -> ((k)^2 + 1))"""
    if not func_defs:
        return expr_str

    s = expr_str
    for _ in range(4):  # 중첩 호출 f(g(x)) 지원
        changed = False
        for fname, (param, body) in func_defs.items():
            # 1) 도함수 호출 f'(arg) 치환
            pat_prime = re.compile(rf"\b{re.escape(fname)}'\s*\(")
            m_p = pat_prime.search(s)
            if m_p:
                open_idx = m_p.end() - 1
                depth, close_idx = 0, -1
                for idx in range(open_idx, len(s)):
                    if s[idx] == "(":
                        depth += 1
                    elif s[idx] == ")":
                        depth -= 1
                        if depth == 0:
                            close_idx = idx
                            break
                if close_idx != -1:
                    arg_str = s[open_idx + 1:close_idx].strip()
                    p_sym = sp.Symbol(param)
                    d_sym = sp.diff(_parse_calc_expr(body.replace("^", "**"), {**local_syms, param: p_sym}), p_sym)
                    d_body = str(d_sym).replace("**", "^")
                    sub_body = re.sub(rf"\b{re.escape(param)}\b", f"({arg_str})", d_body)
                    s = s[:m_p.start()] + f"({sub_body})" + s[close_idx + 1:]
                    changed = True
                    break

            # 2) 일반 함수 호출 f(arg) 치환
            pat_fn = re.compile(rf"\b{re.escape(fname)}\s*\(")
            m_f = pat_fn.search(s)
            if m_f:
                open_idx = m_f.end() - 1
                depth, close_idx = 0, -1
                for idx in range(open_idx, len(s)):
                    if s[idx] == "(":
                        depth += 1
                    elif s[idx] == ")":
                        depth -= 1
                        if depth == 0:
                            close_idx = idx
                            break
                if close_idx != -1:
                    arg_str = s[open_idx + 1:close_idx].strip()
                    sub_body = re.sub(rf"\b{re.escape(param)}\b", f"({arg_str})", body)
                    s = s[:m_f.start()] + f"({sub_body})" + s[close_idx + 1:]
                    changed = True
                    break
        if not changed:
            break
    return s
def _strip_outer_parens(expr: str) -> str:
    s = expr.strip()
    while len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        depth = 0
        valid = True
        for i, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(s) - 1:
                    valid = False
                    break
        if valid and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s
def evaluate_calculator_input(
    raw_expr: str,
    ref_meta: dict | None = None,
    func_defs: dict[str, tuple[str, str]] | None = None,
):
    try:
        local_syms = {
            "e": sp.E,
            "pi": sp.pi,
            "ln": sp.log,
            "exp": sp.exp,
            "oo": sp.oo,
            "inf": sp.oo,
            "infty": sp.oo,
        }
        s = raw_expr.strip().replace("∞", "oo").replace(r"\infty", "oo")
        s = _normalize_constants(s)
        s = _strip_outer_parens(s)
        s = _expand_user_funcs(s, func_defs or {}, local_syms)
        s = _strip_outer_parens(s).replace("^", "**")
        # 1. 정적분 / 이상적분: int(a, b, integrand, dx)
        m_int = re.fullmatch(
            r"int\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*(.+?)\s*,\s*d?([a-zA-Z])\s*\)", s
        )
        if m_int:
            a_sym = _parse_calc_expr(m_int.group(1), local_syms)
            b_sym = _parse_calc_expr(m_int.group(2), local_syms)
            integrand_raw = m_int.group(3).strip()
            var_name = m_int.group(4)

            var_sym = sp.Symbol(var_name, real=True)
            expr_sym = _parse_calc_expr(integrand_raw, {**local_syms, var_name: var_sym})

            res_sym = sp.integrate(expr_sym, (var_sym, a_sym, b_sym), meijerg=False)
            if res_sym == sp.oo:
                sym_str, exact_val = "∞", float("inf")
            elif res_sym == -sp.oo:
                sym_str, exact_val = "-∞", float("-inf")
            elif res_sym in (sp.zoo, sp.nan):
                sym_str, exact_val = "발산/정의되지 않음", float("nan")
            elif res_sym.has(sp.Integral) or res_sym.has(sp.meijerg, sp.hyper):
                a_f, b_f = _safe_sym_to_float(a_sym), _safe_sym_to_float(b_sym)
                if math.isfinite(a_f) and math.isfinite(b_f):
                    f_num = sp.lambdify(var_sym, expr_sym, "numpy")
                    gl_x, gl_w = np.polynomial.legendre.leggauss(64)
                    mid, half = 0.5 * (a_f + b_f), 0.5 * (b_f - a_f)
                    pts = mid + half * gl_x
                    with np.errstate(all="ignore"):
                        ys = np.broadcast_to(np.asarray(f_num(pts), dtype=float), pts.shape)
                    exact_val = float(half * np.dot(gl_w, ys)) if np.all(np.isfinite(ys)) else float("nan")
                    sym_str = f"{exact_val:.10g}" if math.isfinite(exact_val) else "닫힌 해 없음"
                else:
                    exact_val = _safe_sym_to_float(res_sym)  # 1회만 평가
                    sym_str = f"{exact_val:.10g}" if math.isfinite(exact_val) else "닫힌 해 없음"
            else:
                exact_val = _safe_sym_to_float(res_sym)
                sym_str = str(sp.simplify(res_sym)).replace("**", "^")
                sym_str = re.sub(r"\bpi\b", "π", sym_str)
                sym_str = re.sub(r"\bsqrt\b", "√", sym_str)
                sym_str = re.sub(r"\bE\b", "e", sym_str)
            return {
                "kind": "integral",
                "numeric": exact_val,
                "symbolic": sym_str,
                "plot_expr": f"{integrand_raw}",
                "indep_var": var_name,
                "int_bounds": (_safe_sym_to_float(a_sym), _safe_sym_to_float(b_sym)),
            }
        # 2. 급수 합/곱: sum(var, a, b, body) 및 sum(body, var, a, b) 호환
        def _parse_bound(raw: str, loc: dict):
            b_sym = _parse_calc_expr(raw, loc)
            if b_sym in (sp.oo, -sp.oo):
                return b_sym
            return int(sp.N(b_sym))

        def _unwrap_top_call(expr: str, names: tuple[str, ...]) -> tuple[str, str] | None:
            for nm in names:
                prefix = f"{nm}("
                if expr.startswith(prefix) and expr.endswith(")"):
                    depth = 0
                    for i in range(len(nm), len(expr)):
                        if expr[i] == "(":
                            depth += 1
                        elif expr[i] == ")":
                            depth -= 1
                            if depth == 0:
                                return (nm, expr[len(prefix):-1]) if i == len(expr) - 1 else None
            return None

        ser_call = _unwrap_top_call(s, ("sum", "prod"))
        if ser_call is not None:
            op, inner = ser_call
            args = _split_top_level_args(inner)
            if len(args) == 4:
                a0, a1, a2, a3 = [a.strip() for a in args]
                if re.fullmatch(r"[a-zA-Z]", a0) and not re.fullmatch(r"[a-zA-Z]", a1):
                    # 모듈5B 직렬화 · _parse_calc_expr 순서: (var, a, b, body)
                    vname, a_raw, b_raw, body_raw = a0, a1, a2, a3
                elif re.fullmatch(r"[a-zA-Z]", a1):
                    # 수동 입력 호환 순서: (body, var, a, b)
                    body_raw, vname, a_raw, b_raw = a0, a1, a2, a3
                else:
                    raise ValueError(f"{op} 인자 형식이 올바르지 않습니다: {inner}")

                vsym = sp.Symbol(vname)
                a_i = _parse_bound(a_raw, local_syms)
                b_i = _parse_bound(b_raw, local_syms)
                body_sym = _parse_calc_expr(body_raw, {**local_syms, vname: vsym})
                res_sym = (
                    sp.summation(body_sym, (vsym, a_i, b_i))
                    if op == "sum"
                    else sp.product(body_sym, (vsym, a_i, b_i))
                )
                num_val = _safe_sym_to_float(res_sym)
                if res_sym == sp.oo:
                    sym_str, num_val = "∞", float("inf")
                elif res_sym == -sp.oo:
                    sym_str, num_val = "-∞", float("-inf")
                else:
                    sym_str = str(sp.simplify(res_sym)).replace("**", "^")
                    sym_str = re.sub(r"\bpi\b", "π", sym_str)
                    sym_str = re.sub(r"\bsqrt\b", "√", sym_str)
                    sym_str = re.sub(r"\bE\b", "e", sym_str)
                return {"kind": "scalar", "numeric": num_val, "symbolic": sym_str}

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
        ext_res = _eval_calc_extended(raw_expr, func_defs)
        if ext_res is not None: return ext_res
        # 4. 등호 없는 순수 수치식 판별
        if "=" not in s:
            tokens = re.findall(r"\b[a-zA-Z]+\b", s)
            unknown_vars = [t for t in tokens if t not in RESERVED_TOKENS]
            if not unknown_vars:
                num_val = float(sp.N(_parse_calc_expr(s, local_syms), 15))
                return {"kind": "scalar", "numeric": num_val, "symbolic": restore_exact_symbol(num_val)}
        return None
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"수식 계산 오류: {e}")

# === 이사함수의 꼭짓점 & 무리함수의 시작점 ====
def _eval_real(expr, x, val):
    """실수 범위 내 유한값이면 float 반환, 허수/발산/에러면 None"""
    try:
        v = complex(expr.subs(x, val).evalf())
        if math.isfinite(v.real) and math.isfinite(v.imag) and abs(v.imag) < 1e-7:
            return v.real
    except Exception:
        pass
    return None
def find_radical_endpoints(expr, x, eps=1e-4):
    """짝수 제곱근의 한쪽 정의역 경계점(시작점) 목록 반환"""
    candidates = set()
    for p in expr.atoms(sp.Pow):
        base, exp = p.as_base_exp()
        # 짝수 분모 + 양의 지수만 대상 (예: 1/2, 3/2, 1/4)
        # exp < 0 (예: 1/sqrt(x-2))은 시작점이 아니라 점근선이므로 제외
        if exp.is_Rational and exp > 0 and exp.q % 2 == 0:
            try:
                roots = sp.solveset(base, x, domain=sp.S.Reals)
                if isinstance(roots, sp.FiniteSet):
                    for r in roots:
                        if r.is_real:
                            candidates.add(round(float(r.evalf()), 9))
            except Exception:
                pass

    results = []
    for x0 in sorted(candidates):
        y0 = _eval_real(expr, x, x0)
        if y0 is None:
            continue
        # 한쪽 근방만 실수로 정의되는 진짜 경계점인지 확인
        left_ok = _eval_real(expr, x, x0 - eps) is not None
        right_ok = _eval_real(expr, x, x0 + eps) is not None
        if left_ok != right_ok:
            side = "우측" if right_ok else "좌측"
            results.append((x0, y0, f"시작점 ({side} 정의)"))
    return results
# =========================================

def _eval_calc_extended(raw_expr: str, func_defs: dict[str, tuple[str, str]] | None = None):
    if not HAS_SYMPY:
        return None
    local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, "oo": sp.oo, "inf": sp.oo}
    s = _strip_outer_parens(_normalize_constants(raw_expr.strip()))
    s = _strip_outer_parens(_expand_user_funcs(s, func_defs or {}, local_syms)).replace("^", "**")

    # A. 극한: lim(var, pt, expr) 또는 lim(var, pt, expr, +/-)
    if s.startswith("lim(") and s.endswith(")"):
        args = _split_top_level_args(s[4:-1])
        if len(args) in (3, 4):
            vname, pt_raw, body_raw = [a.strip() for a in args[:3]]
            dir_arg = args[3].strip() if len(args) == 4 else None
            vsym = sp.Symbol(vname, real=True)
            pt_sym = _parse_calc_expr(pt_raw, {**local_syms, vname: vsym})
            body_sym = _parse_calc_expr(body_raw, {**local_syms, vname: vsym})

            if dir_arg in ("+", "-"):
                val_sym = sp.limit(body_sym, vsym, pt_sym, dir=dir_arg)
                num_v = _limit_to_float(val_sym)
                sym_s = "∞" if val_sym == sp.oo else ("-∞" if val_sym == -sp.oo else sp.pretty(val_sym))
                return {"kind": "scalar", "numeric": num_v, "symbolic": f"{vname}->{pt_raw}{dir_arg}: {sym_s}"}

            # ±∞ 극한은 단측 극한만 평가
            if pt_sym == sp.oo or pt_sym == -sp.oo:
                d = "-" if pt_sym == sp.oo else "+"
                val_sym = sp.limit(body_sym, vsym, pt_sym, dir=d)
                num_v = _limit_to_float(val_sym)
                sym_s = "∞" if val_sym == sp.oo else ("-∞" if val_sym == -sp.oo else str(val_sym).replace("**", "^").replace("pi", "π").replace("E", "e"))
                return {"kind": "scalar", "numeric": num_v, "symbolic": sym_s}

            left_sym = sp.limit(body_sym, vsym, pt_sym, dir="-")
            right_sym = sp.limit(body_sym, vsym, pt_sym, dir="+")
            try:
                is_same = (left_sym == right_sym) or (
                    left_sym.is_finite and right_sym.is_finite and sp.simplify(left_sym - right_sym) == 0
                )
            except Exception:
                is_same = (left_sym == right_sym)
            if is_same:
                num_v = _limit_to_float(right_sym)
                sym_s = "∞" if right_sym == sp.oo else ("-∞" if right_sym == -sp.oo else str(right_sym).replace("**", "^").replace("pi", "π").replace("E", "e"))
                return {"kind": "scalar", "numeric": num_v, "symbolic": sym_s}
            return {
                "kind": "scalar",
                "numeric": float("nan"),
                "symbolic": f"극한 없음 (좌극한(-): {left_sym}, 우극한(+): {right_sym})",
            }
    
    # B. 방정식(=) 및 부등식(<, <=, >, >=) 풀이
    m_ineq = re.split(r"\s*(<=|>=|<|>)\s*", s)
    if len(m_ineq) == 3:
        lhs_s, op_s, rhs_s = m_ineq
        # 미지수 자동 탐색
        toks = re.findall(r"\b[a-zA-Z]\b", f"{lhs_s} {rhs_s}")
        unk = [t for t in dict.fromkeys(toks) if t not in ("e",)]
        if len(unk) == 1:
            xsym = sp.Symbol(unk[0], real=True)
            l_e = _parse_calc_expr(lhs_s, {**local_syms, unk[0]: xsym})
            r_e = _parse_calc_expr(rhs_s, {**local_syms, unk[0]: xsym})
            rel_map = {"<": sp.Lt, "<=": sp.Le, ">": sp.Gt, ">=": sp.Ge}
            sol = sp.solve(rel_map[op_s](l_e, r_e), xsym, domain=sp.S.Reals)
            return {"kind": "scalar", "numeric": float("nan"), "symbolic": f"{unk[0]} ∈ {str(sol).replace('oo', '∞')}"}

    eq_parts = _split_top_level_eq(s)
    if len(eq_parts) == 2:
        lhs_s, rhs_s = eq_parts
        toks = re.findall(r"\b[a-zA-Z]\b", f"{lhs_s} {rhs_s}")
        unk = [t for t in dict.fromkeys(toks) if t not in ("e",)]
        if len(unk) == 1:
            xsym = sp.Symbol(unk[0], real=True)
            l_e = _parse_calc_expr(lhs_s, {**local_syms, unk[0]: xsym})
            r_e = _parse_calc_expr(rhs_s, {**local_syms, unk[0]: xsym})
            sols = sp.solve(sp.Eq(l_e, r_e), xsym)
            if not sols:
                return {"kind": "scalar", "numeric": float("nan"), "symbolic": "해 없음"}
            formatted = ", ".join(
                f"{unk[0]} = {str(sp.simplify(item)).replace('**', '^').replace('pi', 'π')}"
                for item in sols
            )
            first_num = float(sp.N(sols[0], 15)) if len(sols) == 1 and sols[0].is_real else float("nan")
            return {"kind": "scalar", "numeric": first_num, "symbolic": formatted}

    return None

def parse_integral_defined_function(raw_expr: str):
    """
    예: 'int(0, x, sin(t), dt)' 또는 'F(x) = int(1, 2x, t^2 + 1, dt)' 감지
    위끝·아래끝이 모두 상수면 None 반환(기존 계산기 모드 처리), 변수가 포함되면 함수 메타 반환
    """
    s = _normalize_constants(raw_expr.strip())
    parts = _split_top_level_eq(s)
    rhs = parts[-1] if parts else ""
    lhs_list = parts[:-1]

    m = re.fullmatch(r"int\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*(.+?)\s*,\s*d?([a-zA-Z])\s*\)", rhs)
    if not m:
        return None

    low_raw, high_raw, body_raw, dummy_var = [g.strip() for g in m.groups()]
    all_tokens = re.findall(r"\b[a-zA-Z]+\b", f"{low_raw} {high_raw}")
    free_vars = [t for t in all_tokens if len(t) == 1 and t not in RESERVED_TOKENS]
    if not free_vars:
        return None  # 상수 구간 정적분은 기존 evaluate_calculator_input에서 처리

    indep_var = free_vars[0]
    dep_var = "y" if indep_var != "y" else "x"
    func_label = f"F({indep_var})"
    for lhs in lhs_list:
        m_fn = re.fullmatch(
            r"([a-zA-Z])(?:\s*\^\s*(?:\(-1\)|\{-1\}|-1))?\s*\(\s*([a-zA-Z])\s*\)",
            lhs,
        )
        if m_fn:
            has_inv = "^" in lhs
            fname, iv_tok = m_fn.group(1), m_fn.group(2)
            func_label = f"{fname}^-1({iv_tok})" if has_inv else f"{fname}({iv_tok})"
            indep_var = iv_tok
        elif re.fullmatch(r"[a-zA-Z]", lhs):
            dep_var = lhs

    return {
        "low_expr": low_raw,
        "high_expr": high_raw,
        "integrand_expr": body_raw,
        "dummy_var": dummy_var,
        "indep_var": indep_var,
        "dep_var": dep_var,
        "func_label": func_label,
        "rhs_display": f"∫_({low_raw})^({high_raw}) ({body_raw}) d{dummy_var}",
    }
def build_integral_func_packet(spec: dict, x_range=(-6.0, 6.0), num_points=1200) -> dict:
    """정적분 정의 함수 F(x) = ∫_{a(x)}^{b(x)} f(t) dt 전용 고속·고정밀 수치 패킷 생성"""
    if not HAS_SYMPY:
        raise RuntimeError("정적분 정의 함수 렌더링에는 SymPy가 필요합니다.")

    x_min, x_max = float(x_range[0]), float(x_range[1])
    iv_sym = sp.Symbol(spec["indep_var"], real=True)
    t_sym = sp.Symbol(spec["dummy_var"], real=True)
    local_syms = {
        "e": sp.E,
        "pi": sp.pi,
        "ln": sp.log,
        spec["indep_var"]: iv_sym,
        spec["dummy_var"]: t_sym,
    }

    low_sym = _parse_calc_expr(spec["low_expr"].replace("^", "**"), local_syms)
    high_sym = _parse_calc_expr(spec["high_expr"].replace("^", "**"), local_syms)
    body_sym = _parse_calc_expr(spec["integrand_expr"].replace("^", "**"), local_syms)

    # [추가] 피적분함수에 적분변수(t) 외의 변수(예: x)가 들어온 경우 방어
    extra_syms = body_sym.free_symbols - {t_sym}
    if extra_syms:
        bad_vars = ", ".join(sorted(str(s) for s in extra_syms))
        raise ValueError(
            f"피적분함수에는 적분변수 '{spec['dummy_var']}'만 사용할 수 있습니다. "
            f"(잘못 입력된 변수: {bad_vars})"
        )
    
    low_fn = sp.lambdify(iv_sym, low_sym, "numpy")
    high_fn = sp.lambdify(iv_sym, high_sym, "numpy")
    body_fn = sp.lambdify(t_sym, body_sym, "numpy")

    # 라이프니츠 미분 공식: F'(x) = f(b(x))*b'(x) - f(a(x))*a'(x)
    deriv_sym = sp.simplify(
        body_sym.subs(t_sym, high_sym) * sp.diff(high_sym, iv_sym)
        - body_sym.subs(t_sym, low_sym) * sp.diff(low_sym, iv_sym)
    )
    d2_sym = sp.simplify(sp.diff(deriv_sym, iv_sym))
    df_fn = sp.lambdify(iv_sym, deriv_sym, "numpy")
    d2f_fn = sp.lambdify(iv_sym, d2_sym, "numpy")

    x_arr = np.linspace(x_min, x_max, num_points)
    with np.errstate(all="ignore"):
        lo_arr = np.broadcast_to(np.asarray(low_fn(x_arr), dtype=float), x_arr.shape).copy()
        hi_arr = np.broadcast_to(np.asarray(high_fn(x_arr), dtype=float), x_arr.shape).copy()
        dy_arr = np.broadcast_to(np.asarray(df_fn(x_arr), dtype=float), x_arr.shape).copy()
        d2y_arr = np.broadcast_to(np.asarray(d2f_fn(x_arr), dtype=float), x_arr.shape).copy()

    # 곡선 렌더링용 O(N) 고속 누적 적분 그리드 (8,000점)
    finite_bounds = np.concatenate([lo_arr[np.isfinite(lo_arr)], hi_arr[np.isfinite(hi_arr)]])
    t_lo = float(np.min(finite_bounds)) if len(finite_bounds) else x_min
    t_hi = float(np.max(finite_bounds)) if len(finite_bounds) else x_max
    if abs(t_hi - t_lo) < 1e-6:
        t_lo, t_hi = x_min - 1.0, x_max + 1.0

    t_grid = np.linspace(t_lo, t_hi, 8000)
    with np.errstate(all="ignore"):
        f_grid = np.broadcast_to(np.asarray(body_fn(t_grid), dtype=float), t_grid.shape).copy()
    f_grid[~np.isfinite(f_grid)] = 0.0
    dt = t_grid[1] - t_grid[0]
    cum_int = np.concatenate([[0.0], np.cumsum(0.5 * (f_grid[:-1] + f_grid[1:])) * dt])

    y_arr = np.interp(hi_arr, t_grid, cum_int) - np.interp(lo_arr, t_grid, cum_int)
    dy_arr[~np.isfinite(dy_arr)] = np.nan
    d2y_arr[~np.isfinite(d2y_arr)] = np.nan

    # 32점 가우스-르장드르 구적법 기반 고정밀 단일 점 평가 (기호 복원용)
    gl_x, gl_w = np.polynomial.legendre.leggauss(32)

    def _eval_f_grid(xv: float) -> float:
        a_v, b_v = float(low_fn(xv)), float(high_fn(xv))
        if not (math.isfinite(a_v) and math.isfinite(b_v)):
            return float("nan")
        if t_lo <= a_v <= t_hi and t_lo <= b_v <= t_hi:
            return float(np.interp(b_v, t_grid, cum_int) - np.interp(a_v, t_grid, cum_int))
        ts = np.linspace(a_v, b_v, 400)
        ys = np.nan_to_num(np.asarray(body_fn(ts), dtype=float), nan=0.0)
        return float(np.trapezoid(ys, ts) if hasattr(np, "trapezoid") else np.trapz(ys, ts))

    def _eval_f_fast(xs_arr: np.ndarray) -> np.ndarray:
        with np.errstate(all="ignore"):
            lo_a = np.broadcast_to(np.asarray(low_fn(xs_arr), dtype=float), xs_arr.shape)
            hi_a = np.broadcast_to(np.asarray(high_fn(xs_arr), dtype=float), xs_arr.shape)
        in_range = (
            np.isfinite(lo_a) & np.isfinite(hi_a)
            & (lo_a >= t_lo) & (lo_a <= t_hi)
            & (hi_a >= t_lo) & (hi_a <= t_hi)
        )
        if np.all(in_range):
            return np.interp(hi_a, t_grid, cum_int) - np.interp(lo_a, t_grid, cum_int)
        return np.array([_eval_f(float(v)) for v in xs_arr], dtype=float)

    def _integrate_F(a: float, b: float) -> float:
        a_f, b_f = float(a), float(b)
        if abs(b_f - a_f) < 1e-12:
            return 0.0
        mid, half = 0.5 * (a_f + b_f), 0.5 * (b_f - a_f)
        ys = _eval_f_fast(mid + half * gl_x)
        if not np.all(np.isfinite(ys)):
            xs_fb = np.linspace(a_f, b_f, 200)
            ys_fb = np.nan_to_num(_eval_f_fast(xs_fb), nan=0.0)
            return float(np.trapezoid(ys_fb, xs_fb) if hasattr(np, "trapezoid") else np.trapz(ys_fb, xs_fb))
        return float(half * np.dot(gl_w, ys))

    def _eval_f(xv: float) -> float:
        xv = float(xv)
        try:
            a_v, b_v = float(low_fn(xv)), float(high_fn(xv))
        except Exception:
            return float("nan")
        if not (math.isfinite(a_v) and math.isfinite(b_v)):
            return float("nan")
        if abs(b_v - a_v) < 1e-14:
            return 0.0
        mid, half = 0.5 * (a_v + b_v), 0.5 * (b_v - a_v)
        pts = mid + half * gl_x
        with np.errstate(all="ignore"):
            vals = np.broadcast_to(np.asarray(body_fn(pts), dtype=float), pts.shape)
        if not np.all(np.isfinite(vals)):
            return _eval_f_grid(xv)
        return float(half * np.dot(gl_w, vals))

    def _eval_df(xv: float) -> float:
        try:
            v = float(df_fn(float(xv)))
            return v if math.isfinite(v) else float("nan")
        except Exception:
            return float("nan")

    def _eval_d2f(xv: float) -> float:
        try:
            v = float(d2f_fn(float(xv)))
            return v if math.isfinite(v) else float("nan")
        except Exception:
            return float("nan")

    # 동적 축 스케일 계산
    valid_y = y_arr[np.isfinite(y_arr)]
    y_min = float(min(np.min(valid_y) - 0.5, -0.5)) if len(valid_y) else -5.0
    y_max = float(max(np.max(valid_y) + 0.5, 0.5)) if len(valid_y) else 5.0
    scale = AScale(
        x_min=x_min,
        x_max=x_max,
        y_min=y_min,
        y_max=y_max,
        x_tick_step=(x_max - x_min) / 8.0,
        y_tick_step=(y_max - y_min) / 8.0,
        resolved_pi_x=0,
        is_1to1_locked=0,
    )

    # 이분법(36회) 정밀 근 탐색으로 π·무리수·정수 기호 복원 보장
    def _bisect_root(fn, lo: float, hi: float, f_lo: float) -> float:
        if abs(f_lo) < 1e-12:
            return lo
        for _ in range(36):
            mid = 0.5 * (lo + hi)
            f_mid = fn(mid)
            if not math.isfinite(f_mid):
                break
            if f_lo * f_mid <= 0.0:
                hi = mid
            else:
                lo, f_lo = mid, f_mid
        root = 0.5 * (lo + hi)
        return 0.0 if abs(root) < 1e-8 else root

    keypoints = []

    # 1) Y절편 (type 1)
    if x_min <= 0.0 <= x_max:
        y0 = _eval_f(0.0)
        if math.isfinite(y0):
            if abs(y0) < 1e-8:
                y0 = 0.0
            keypoints.append({
                "type": 1,
                "x": 0.0,
                "y": y0,
                "label": f"(0, {restore_exact_symbol(y0)})",
            })

    # 2) X절편 (type 0) 및 극대(2) · 극소(3)
    for i in range(num_points - 1):
        x1, x2 = float(x_arr[i]), float(x_arr[i + 1])

        # X절편: F(x) = 0
        if math.isfinite(y_arr[i]) and math.isfinite(y_arr[i + 1]) and y_arr[i] * y_arr[i + 1] <= 0.0:
            f_lo = _eval_f(x1)
            rx = _bisect_root(_eval_f, x1, x2, f_lo if math.isfinite(f_lo) else float(y_arr[i]))
            if not any(kp["type"] == 0 and abs(kp["x"] - rx) < 1e-4 for kp in keypoints):
                keypoints.append({
                    "type": 0,
                    "x": rx,
                    "y": 0.0,
                    "label": f"({restore_exact_symbol(rx)}, 0)",
                })

        # 극값: F'(x) = 0
        if math.isfinite(dy_arr[i]) and math.isfinite(dy_arr[i + 1]) and dy_arr[i] * dy_arr[i + 1] <= 0.0:
            df_lo = _eval_df(x1)
            ex = _bisect_root(_eval_df, x1, x2, df_lo if math.isfinite(df_lo) else float(dy_arr[i]))
            ey = _eval_f(ex)
            d2v = _eval_d2f(ex)
            if math.isfinite(ey) and math.isfinite(d2v) and abs(d2v) > 1e-4:
                if abs(ey) < 1e-8:
                    ey = 0.0
                if not any(kp["type"] in (2, 3) and abs(kp["x"] - ex) < 1e-4 for kp in keypoints):
                    kp_t = 2 if d2v < 0.0 else 3
                    keypoints.append({
                        "type": kp_t,
                        "x": ex,
                        "y": ey,
                        "label": f"({restore_exact_symbol(ex)}, {restore_exact_symbol(ey)})",
                    })

    spec["deriv_display"] = format_clean_expr(str(deriv_sym).replace("**", "^").replace("pi", "π"))

    packet_out = {
        "engine": "SymPy 라이프니츠 정적분 커널",
        "f_expr": spec["rhs_display"],
        "f_latex": sp.latex(sp.Integral(body_sym, (t_sym, low_sym, high_sym))),
        "g_expr": None,
        "x": x_arr,
        "y": y_arr,
        "dy": dy_arr,
        "d2y": d2y_arr,
        "yg": None,
        "dyg": None,
        "scale": scale,
        "period_val": 0.0,
        "period_label": "None",
        "keypoints": keypoints,
        "keypoints_f": keypoints,
        "keypoints_g": [],
        "asymptotes": [],
        "asymptotes_f": [],
        "asymptotes_g": [],
        "endpoints_f": [],
        "endpoints_g": [],
        "intersections": [],
        "eval_fn": _eval_f,
        "eval_g_fn": lambda _: float("nan"),
        "eval_df_fn": _eval_df,
        "integrate_fn": _integrate_F,
        "integrate_g_fn": lambda a, b: float("nan"),
        "sample_interval_fn": lambda lo, hi, n=300: (
            np.linspace(lo, hi, n),
            np.array([_eval_f(float(v)) for v in np.linspace(lo, hi, n)]),
        ),
        "cleanup_fn": lambda: None,
        "meta1": spec,
        "meta2": None,
    }
    packet_out["curves"] = {"f": packet_out, "g": None}
    return packet_out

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
# endregion

# region 3. CalcTech 통합 백엔드 엔진 (CalcTechEngine 클래스 존재)
# x = f(t)형식으로 입력해도 독립,종속변수 함수명을 자동으로 분리, 축에 들어갈 문자의 종류는 함수 1이 결정
RESERVED_TOKENS = {
    "e", "pi", "Piecewise", "Restrict",
    "sin", "cos", "tan", "sec", "csc", "cot",
    "asin", "acos", "atan", "asec", "acsc", "acot",
    "sinh", "cosh", "tanh", "asinh", "acosh", "atanh",
    "ln", "log", "logbase", "sqrt", "abs", "exp", "gamma",
}

def _normalize_constants(expr: str) -> str:
    """붙어 있는 상수 pi, e와 예약 함수 앞의 암시적 곱셈(*) 정리"""
    s = expr.replace("π", "pi")
    s = re.sub(r"\barc(sin|cos|tan|sec|csc|cot|sinh|cosh|tanh)\b", r"a\1", s)

    # 0. logbase(밑, 진수) -> ln(진수)/ln(밑) 변환
    s = re.sub(
        r"\blogbase\(\s*([^,()]+)\s*,\s*([^()]+)\s*\)",
        r"(ln(\2)/ln(\1))",
        s,
    )

    # 1. 숫자 + pi / e (예: 2pi -> 2*pi, 3e -> 3*e)
    s = re.sub(r"(\d)\s*(pi|e)\b", r"\1*\2", s)

    # 2. pi + 변수/숫자 또는 변수 + pi
    s = re.sub(r"\bpi(?=[a-zA-Z0-9])", "pi*", s)
    s = re.sub(r"(?<=[a-zA-Z0-9])pi\b", "*pi", s)

    # 3. 단독 상수 e + 단일 변수 (exp, asec 등 예약어 내부는 건드리지 않음)
    s = re.sub(r"\b(?!exp\b)e(?=[a-df-zA-Z])", "e*", s)
    s = re.sub(r"(?<=[0-9])e\b", "*e", s)

    # 4. 변수/숫자 뒤에 예약 함수가 붙은 경우만 곱셈 삽입 (단어 전체가 예약 함수면 보호)
    funcs = (
        "asinh|acosh|atanh|asin|acos|atan|asec|acsc|acot|"
        "sinh|cosh|tanh|sin|cos|tan|sec|csc|cot|"
        "sqrt|exp|abs|ln|log|gamma|"
        "Piecewise|Restrict"
    )
    def _insert_mul(m):
        prefix, fn = m.group(1), m.group(2)
        if (prefix + fn) in RESERVED_TOKENS: return m.group(0)
        return f"{prefix}*{fn}"

    s = re.sub(rf"\b([a-zA-Z0-9]+?)({funcs})(?=\s*\()", _insert_mul, s)
    s = re.sub(r"(\))\s*(?=[a-zA-Z(])", r"\1*", s)
    return s
def parse_equation_meta(raw_expr: str, default_func="f", locked_indep=None, locked_dep=None):
    raw_expr = _normalize_constants(raw_expr)
    parts = _split_top_level_eq(raw_expr)
    rhs = parts[-1] if parts else ""
    lhs_list = parts[:-1]

    dep_var = None
    indep_var = None
    func_label = None

    for lhs in lhs_list:
        m_fn = re.fullmatch(r"([a-zA-Z](?:\s*\^\s*(?:\(-1\)|\{-1\}|-1))?)\s*\(\s*([a-zA-Z])\s*\)", lhs)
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

    return {
        "rhs_display": rhs,
        "indep_var": indep_var,
        "dep_var": dep_var,
        "func_label": func_label,
    }

def _split_top_level_args(arg_str: str) -> list[str]:
    args, buf, depth = [], [], 0
    for ch in arg_str:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf.clear()
        else:
            buf.append(ch)
    if buf:
        args.append("".join(buf).strip())
    return [a for a in args if a]
def extract_piecewise_branches(raw_rhs: str) -> list[tuple[str, str | None]]:
    s = raw_rhs.strip()

    # 수식 내 최상위 Restrict(...) 또는 Piecewise(...) 탐색
    m = re.search(r"\b(Restrict|Piecewise|restrict|piecewise)\s*\(", s)
    if not m:
        return [(s, None)]

    kind = m.group(1).lower()
    open_idx = m.end() - 1
    depth = 0
    close_idx = -1
    for i in range(open_idx, len(s)):
        if s[i] == "(":
            depth += 1
        elif s[i] == ")":
            depth -= 1
            if depth == 0:
                close_idx = i
                break

    if close_idx == -1:
        return [(s, None)]

    prefix = s[:m.start()]
    suffix = s[close_idx + 1:]
    parts = _split_top_level_args(s[open_idx + 1:close_idx])

    raw_branches: list[tuple[str, str | None]] = []
    if kind == "restrict" and len(parts) == 2:
        raw_branches = [(parts[0], parts[1])]
    elif kind == "piecewise" and len(parts) >= 2 and len(parts) % 2 == 0:
        raw_branches = [(parts[i], parts[i + 1]) for i in range(0, len(parts), 2)]
    else:
        return [(s, None)]

    # 앞뒤 수식(prefix, suffix)을 각 분기 식에 결합 (중첩 Piecewise도 재귀 처리)
    expanded: list[tuple[str, str | None]] = []
    for b_expr, b_cond in raw_branches:
        combined = f"{prefix}({b_expr}){suffix}" if (prefix or suffix) else b_expr
        for sub_expr, sub_cond in extract_piecewise_branches(combined):
            if b_cond and sub_cond:
                merged_cond = f"({b_cond}) & ({sub_cond})"
            else:
                merged_cond = b_cond or sub_cond
            expanded.append((sub_expr, merged_cond))
    return expanded
def build_domain_predicate(cond_str: str | None, indep_var: str = "x"):
    if not cond_str or not cond_str.strip():
        return lambda xv: np.ones_like(xv, dtype=bool) if isinstance(xv, np.ndarray) else True

    safe_env = {
        "__builtins__": {},
        "pi": math.pi,
        "e": math.e,
        "sqrt": np.sqrt,
        "abs": np.abs,
        "frac": lambda a, b: a / b,
        "ln": np.log,
        "log": np.log,
        "exp": np.exp,
    }

    norm = _normalize_constants(cond_str).replace("^", "**")
    norm = re.sub(rf"\b{re.escape(indep_var)}\b", "x", norm) if indep_var != "x" else norm
    norm = re.sub(r"(?<![<>!=])=(?!=)", "==", norm)

    def _compile_atomic_cmp(clause: str) -> str:
        tokens = re.split(r"(<=|>=|==|!=|<|>)", clause.strip())
        if len(tokens) >= 5 and len(tokens) % 2 == 1:
            sub = [
                f"({tokens[i].strip()} {tokens[i+1]} {tokens[i+2].strip()})"
                for i in range(0, len(tokens) - 2, 2)
            ]
            return "(" + " & ".join(sub) + ")"
        return f"({clause.strip()})"

    parts_logic = re.split(r"(\&|\|)", norm)
    py_expr = " ".join(
        tok if tok in ("&", "|") else _compile_atomic_cmp(tok)
        for tok in parts_logic
        if tok.strip()
    )

    def _pred(xv):
        try:
            with np.errstate(all="ignore"):
                res = eval(py_expr, safe_env, {"x": xv})
            if isinstance(xv, np.ndarray):
                arr = np.asarray(res, dtype=bool)
                return arr if arr.shape == xv.shape else np.full(xv.shape, bool(arr), dtype=bool)
            return bool(res)
        except Exception:
            return np.zeros_like(xv, dtype=bool) if isinstance(xv, np.ndarray) else False

    return _pred
def extract_domain_endpoints(cond_str: str | None, indep_var: str = "x") -> list[tuple[float, bool]]:
    if not cond_str or not cond_str.strip():
        return []
    if HAS_SYMPY:
        try:
            v_sym = sp.Symbol(indep_var, real=True)
            local_syms = {
                "e": sp.E, "pi": sp.pi, "ln": sp.log,
                "exp": sp.exp, "abs": sp.Abs, indep_var: v_sym,
            }
            s_obj = _cond_str_to_sympy_set(cond_str, v_sym, local_syms)
            if isinstance(s_obj, (sp.Interval, sp.Union, sp.EmptySet)):
                intervals = [s_obj] if isinstance(s_obj, sp.Interval) else [
                    a for a in s_obj.args if isinstance(a, sp.Interval)
                ]
                dedup: dict[float, tuple[float, bool]] = {}
                for iv in intervals:
                    for bound, is_closed in ((iv.start, not iv.left_open), (iv.end, not iv.right_open)):
                        if bound.is_finite:
                            bval = float(sp.N(bound, 15))
                            if math.isfinite(bval):
                                k = round(bval, 9)
                                if k not in dedup or is_closed:
                                    dedup[k] = (bval, is_closed)
                return list(dedup.values())
        except Exception:
            pass

    norm = _normalize_constants(cond_str).replace("^", "**")
    norm = re.sub(rf"\b{re.escape(indep_var)}\b", "x", norm) if indep_var != "x" else norm
    safe_env = {
        "__builtins__": {}, "pi": math.pi, "e": math.e,
        "sqrt": np.sqrt, "abs": abs, "frac": lambda a, b: a / b,
    }
    term = r"[+-]?\s*(?:frac\([^()]+\)|[a-zA-Z0-9_.*+/()-]+)"
    endpoints = []
    for m in re.finditer(rf"(?=({term})\s*(<=|>=|<|>)\s*({term}))", norm):
        lhs, op, rhs = m.group(1).strip(), m.group(2), m.group(3).strip()
        bound_expr = rhs if lhs == "x" else (lhs if rhs == "x" else None)
        if bound_expr is not None:
            try:
                bval = float(eval(bound_expr, safe_env, {}))
                if math.isfinite(bval):
                    endpoints.append((bval, "=" in op))
            except Exception:
                pass
    return endpoints

def run_vertical_line_test(
    branch_pkts: list[tuple[dict, callable]],
    x_arr: np.ndarray,
    endpoints: list[dict] | None = None,
    eps: float = 1e-5,
) -> tuple[bool, float | None, list[float]]:
    """
    [수직선 판정법] 임의의 x = c 선이 그래프와 두 점 이상(서로 다른 y값)에서 만나는지 검사
    반환: (함수 성립 여부, 충돌 x좌표, 해당 x에서의 y값 목록)
    """
    extra_xs = np.array([ep["x"] for ep in endpoints], dtype=float) if endpoints else np.array([], dtype=float)
    scan_xs = np.unique(np.concatenate([x_arr, extra_xs]))

    for xv in scan_xs:
        fx = float(xv)
        hit_ys: list[float] = []
        for spkt, pred in branch_pkts:
            if pred(fx):
                yv = float(spkt["eval_fn"](fx))
                if math.isfinite(yv) and all(abs(yv - prev) > eps for prev in hit_ys):
                    hit_ys.append(yv)
        if len(hit_ys) >= 2:
            return False, fx, sorted(hit_ys)

    return True, None, []
def run_horizontal_line_test(
    x_arr: np.ndarray,
    y_arr: np.ndarray,
    discontinuity_xs: list[float] | None = None,
    num_levels: int = 150,
    jump_limit: float = 50.0,
) -> tuple[bool, float | None, list[float]]:
    """
    [수평선 판정법]
    discontinuity_xs: 수직 점근선 x좌표 + 분기 경계(endpoints_f) x좌표 목록
    """
    valid_y = y_arr[np.isfinite(y_arr)]
    if len(valid_y) < 2:
        return True, None, []

    disc_xs = sorted(discontinuity_xs) if discontinuity_xs else []
    y_lo, y_hi = float(np.percentile(valid_y, 1)), float(np.percentile(valid_y, 99))
    if abs(y_hi - y_lo) < 1e-9:
        return False, y_lo, [float(x_arr[0]), float(x_arr[-1])]

    levels = np.linspace(y_lo + (y_hi - y_lo) * 0.02, y_hi - (y_hi - y_lo) * 0.02, num_levels)
    dx_tol = abs(float(x_arr[-1]) - float(x_arr[0])) / max(len(x_arr), 1) * 2.0

    for c in levels:
        fc = float(c)
        hit_xs: list[float] = []
        for i in range(len(x_arr) - 1):
            x1, x2 = float(x_arr[i]), float(x_arr[i + 1])
            y1, y2 = float(y_arr[i]), float(y_arr[i + 1])

            # 1) 정의역 공백(NaN) 제외
            if not (math.isfinite(y1) and math.isfinite(y2)):
                continue

            # 2) 유리함수 무한 발산(점근선 폭주) 제외
            if abs(y2 - y1) > jump_limit:
                continue

            # 3) 수직 점근선 또는 좌·우극한이 다른 분기 경계를 가로지르는 격자 칸 제외
            if any(x1 <= dx <= x2 for dx in disc_xs) and abs(y2 - y1) > 1e-3:
                continue

            d1, d2 = y1 - fc, y2 - fc
            if abs(d1) < 1e-8 and abs(d2) < 1e-8:
                return False, fc, [x1, x2]

            if d1 * d2 <= 0.0:
                rx = x1 if abs(d2 - d1) < 1e-12 else x1 - d1 * (x2 - x1) / (d2 - d1)
                if all(abs(rx - prev) > dx_tol for prev in hit_xs):
                    hit_xs.append(rx)

        if len(hit_xs) >= 2:
            return False, fc, sorted(hit_xs)

    return True, None, []

# === 역함수 검증 & 생성 함수 ===
def _is_inv_shortcut(raw_expr: str) -> bool:
    if not raw_expr:
        return False
    # DLL 재컴파일 전 'inv(x)' 형태로 들어오는 경우도 함께 허용
    return bool(re.fullmatch(r"inv(?:\s*\(\s*[a-zA-Z]?\s*\))?", raw_expr.strip()))
def _cond_str_to_sympy_set(cond_str: str | None, var_sym, local_syms: dict):
    if not cond_str or not cond_str.strip():
        return sp.S.Reals
    norm = _normalize_constants(cond_str.strip()).replace("^", "**")
    norm = re.sub(r"(?<![<>!=])=(?!=)", "==", norm)
    op_map = {
        "<": sp.Lt, "<=": sp.Le, ">": sp.Gt, ">=": sp.Ge,
        "==": sp.Eq, "!=": sp.Ne,
    }

    def _parse_atomic(clause: str):
        toks = re.split(r"(<=|>=|==|!=|<|>)", clause.strip())
        if len(toks) < 3 or len(toks) % 2 == 0:
            raise ValueError(f"해석할 수 없는 조건식: {clause}")
        acc = sp.S.Reals
        for i in range(0, len(toks) - 2, 2):
            lhs = _parse_calc_expr(toks[i].strip(), {**local_syms, str(var_sym): var_sym})
            op = toks[i + 1]
            rhs = _parse_calc_expr(toks[i + 2].strip(), {**local_syms, str(var_sym): var_sym})
            if op == "!=":
                eq_set = sp.solveset(sp.Eq(lhs, rhs), var_sym, domain=sp.S.Reals)
                cur = sp.Complement(sp.S.Reals, eq_set)
            else:
                cur = sp.solveset(op_map[op](lhs, rhs), var_sym, domain=sp.S.Reals)
            acc = sp.Intersection(acc, cur)
        return acc

    union_set = sp.S.EmptySet
    for or_p in (p.strip() for p in norm.split("|") if p.strip()):
        inter_set = sp.S.Reals
        for and_p in (p.strip() for p in or_p.split("&") if p.strip()):
            inter_set = sp.Intersection(inter_set, _parse_atomic(and_p))
        union_set = sp.Union(union_set, inter_set)
    return union_set
def _replace_real_root_for_display(expr: sp.Expr) -> sp.Expr:
    """
    SymPy가 real_root(u, n)을 Piecewise로 전개하기 전에
    안전하게 심볼릭 함수 형태로 보존하기 위한 전처리.
    """
    real_root_fn = sp.Function("calctech_rroot")

    def _repl(node):
        if isinstance(node, sp.Pow) and isinstance(node.exp, sp.Rational):
            p, q = int(node.exp.p), int(node.exp.q)
            if q > 1 and (q % 2 == 1):
                if p == 1:
                    return real_root_fn(node.base, sp.Integer(q))
                return sp.Pow(real_root_fn(node.base, sp.Integer(q)), sp.Integer(p))
        return node

    return expr.replace(
        lambda e: isinstance(e, sp.Pow) and isinstance(e.exp, sp.Rational) and e.exp.q > 1 and e.exp.q % 2 == 1,
        _repl,
    )
def check_strict_monotonic_numeric(func, x_min=-5.0, x_max=5.0, n_samples=400):
    xs = np.linspace(x_min, x_max, n_samples)
    ys = np.array([func(float(x)) for x in xs], dtype=float)
    ys = ys[np.isfinite(ys)]
    if len(ys) < 10:
        return False

    dy = np.diff(ys)
    # 고정값(1e-5) 대신, 전체 y 진폭에 비례하는 상대 오차 사용
    y_span = float(np.ptp(ys))  # max - min
    if y_span < 1e-12:
        # 진짜 상수함수(y = c)인 경우에만 False
        return False

    tol = y_span * 1e-9  # 줌인해도 스케일에 맞춰 자동으로 작아짐
    is_inc = np.all(dy >= -tol)
    is_dec = np.all(dy <= tol)

    # 실제로 증가하거나 감소하는 구간이 있는지 확인
    has_variation = np.any(np.abs(dy) > tol)
    return (is_inc or is_dec) and has_variation
def _format_rroot_str(s: str, use_root_func: bool = False) -> str:
    if use_root_func:
        return re.sub(
            r"calctech_rroot\(([^,]+),\s*(\d+)\)",
            r"root(\2, \1)",
            s,
        )
    return re.sub(
        r"calctech_rroot\(([^,]+),\s*(\d+)\)",
        r"(\1)^(1/\2)",
        s,
    )
def _sympy_expr_to_calctech_str(expr) -> str:
    s = str(expr).replace("**", "^")
    s = re.sub(r"\blog\(", "ln(", s)
    s = re.sub(r"\bAbs\(", "abs(", s)
    s = re.sub(r"\bE\b", "e", s)
    s = re.sub(r"\boo\b", "inf", s)
    return _format_rroot_str(s)
def _sympy_set_to_cond_str(s_obj, var_name: str, for_display: bool = False) -> str | None:
    if s_obj is None or s_obj == sp.S.Reals or s_obj.is_EmptySet:
        return None

    def _fmt_interval(iv: sp.Interval) -> str | None:
        lo, hi = iv.start, iv.end
        lo_op = ">" if iv.left_open else ">="
        hi_op = "<" if iv.right_open else "<="
        lo_rev = "<" if iv.left_open else "<="
        if lo == -sp.oo and hi == sp.oo:
            return None
        if lo == -sp.oo:
            return f"{var_name} {hi_op} {_sympy_expr_to_calctech_str(hi)}"
        if hi == sp.oo:
            return f"{var_name} {lo_op} {_sympy_expr_to_calctech_str(lo)}"
        if for_display:
            return f"{_sympy_expr_to_calctech_str(lo)} {lo_rev} {var_name} {hi_op} {_sympy_expr_to_calctech_str(hi)}"
        return f"{_sympy_expr_to_calctech_str(lo)} {lo_rev} {var_name} & {var_name} {hi_op} {_sympy_expr_to_calctech_str(hi)}"

    if isinstance(s_obj, sp.Interval):
        return _fmt_interval(s_obj)
    if isinstance(s_obj, sp.Union):
        comp = sp.Complement(sp.S.Reals, s_obj)
        if isinstance(comp, sp.FiniteSet) and len(comp) == 1:
            return f"{var_name} != {_sympy_expr_to_calctech_str(next(iter(comp)))}"
        parts = [_fmt_interval(a) for a in s_obj.args if isinstance(a, sp.Interval)]
        parts = [p for p in parts if p]
        return " | ".join(parts) if parts else None
    return None
def _should_attach_view_range(y_lo: float, y_hi: float, expr_inv: sp.Expr, x_sym: sp.Symbol) -> bool:
    """
    실제 수학적 정의역 제한이 아닌, 단순 계산 예외 폴백으로
    현재 화면 y 범위가 붙는 것을 방지.
    """
    # Piecewise가 섞여 있으면 우선 문자열/도메인 판별 실패로 간주
    if expr_inv.has(sp.Piecewise):
        return False

    # calctech_rroot(x, 홀수) 또는 단순 다항식 역함수는 실수 전체로 취급
    if expr_inv.has(sp.Function("calctech_rroot")):
        return False

    # 화면 범위가 정상적이고 유한한 경우에만 제한을 고려
    return (y_lo is not None and y_hi is not None and y_lo < y_hi)
def _sympy_set_to_latex_cond(s_obj, var_name: str) -> str | None:
    if s_obj is None or s_obj == sp.S.Reals or s_obj.is_EmptySet:
        return None

    def _fmt_iv(iv: sp.Interval) -> str | None:
        lo, hi = iv.start, iv.end
        lo_op = ">" if iv.left_open else r"\geq"
        hi_op = "<" if iv.right_open else r"\leq"
        lo_rev = "<" if iv.left_open else r"\leq"
        if lo == -sp.oo and hi == sp.oo:
            return None
        if lo == -sp.oo:
            return f"{var_name} {hi_op} {_sympy_to_mpl_latex(hi)}"
        if hi == sp.oo:
            return f"{var_name} {lo_op} {_sympy_to_mpl_latex(lo)}"
        return f"{_sympy_to_mpl_latex(lo)} {lo_rev} {var_name} {hi_op} {_sympy_to_mpl_latex(hi)}"

    if isinstance(s_obj, sp.Interval):
        return _fmt_iv(s_obj)
    if isinstance(s_obj, sp.Union):
        comp = sp.Complement(sp.S.Reals, s_obj)
        if isinstance(comp, sp.FiniteSet) and len(comp) == 1:
            return rf"{var_name} \neq {_sympy_to_mpl_latex(next(iter(comp)))}"
        parts = [_fmt_iv(a) for a in s_obj.args if isinstance(a, sp.Interval)]
        parts = [p for p in parts if p]
        return r"\ \mathrm{or}\ ".join(parts) if parts else None
    return None
def build_inverse_formula(main_meta: dict, main_pkt: dict | None = None) -> tuple[bool, str, str, str]:
    """반환: (성공여부, 엔진용_수식_또는_경고문, 표시용_수식)"""
    if not HAS_SYMPY:
        return False, "역함수 자동 생성에는 SymPy가 필요합니다.", "", ""
    if not main_meta or not (main_meta.get("rhs_display") or "").strip():
        return False, "먼저 메인함수 창에 함수식을 입력해주세요.", "", ""
    if {"low_expr", "high_expr", "integrand_expr"}.issubset(main_meta.keys()):
        return False, "정적분 정의 함수는 기호적 역함수 식을 자동 생성할 수 없습니다.", "", ""

    raw_rhs = main_meta["rhs_display"].strip()
    iv = main_meta.get("indep_var", "x")
    f_label = main_meta.get("func_label", f"f({iv})")
    fname = f_label.split("(", 1)[0].strip() or "f"

    # 1차 검증: 기존 수평선 판정법 (수직 점근선·분기 경계 제외)
    if main_pkt is not None and main_pkt.get("x") is not None and main_pkt.get("y") is not None:
        disc_xs = [a["value"] for a in main_pkt.get("asymptotes_f", []) if a.get("type") == 0]
        disc_xs += [ep["x"] for ep in main_pkt.get("endpoints_f", [])]
        is_ok, hit_y, hit_xs = run_horizontal_line_test(
            main_pkt["x"], main_pkt["y"], discontinuity_xs=disc_xs
        )
        if not is_ok:
            xs_txt = ", ".join(restore_exact_symbol(v) for v in hit_xs[:2])
            return (
                False,
                f"메인함수 {f_label}는 일대일대응이 아닙니다.\n"
                f"(수평선 y = {restore_exact_symbol(hit_y)}와 {iv} = {xs_txt}에서 2번 이상 만납니다.)",
                "", ""
            )

    branches = extract_piecewise_branches(raw_rhs)
    if len(branches) != 1:
        return False, "자동 역함수 생성은 단일 식 또는 단일 정의역 제한(restrict) 함수를 지원합니다.", "", ""

    body_rhs, cond_str = branches[0]
    x_sym = sp.Symbol(iv, real=True)
    y_sym = sp.Dummy("y_inv", real=True)
    local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, "exp": sp.exp, iv: x_sym}

    try:
        expr_sym = _parse_calc_expr(_normalize_constants(body_rhs).replace("^", "**"), local_syms)
        if x_sym not in expr_sym.free_symbols:
            return False, f"상수함수 {f_label}는 일대일대응이 아닙니다.", "", ""
        nat_dom = sp.calculus.util.continuous_domain(expr_sym, x_sym, sp.S.Reals)
        user_dom = _cond_str_to_sympy_set(cond_str, x_sym, local_syms)
        dom = sp.Intersection(nat_dom, user_dom)
        if dom.is_EmptySet:
            return False, f"메인함수 {f_label}의 실수 정의역이 비어 있습니다.", "", ""
    except Exception as e:
        return False, f"메인함수 수식 분석 실패: {e}", "", ""

    # 2차 검증: 전역 단조성 / 구간 간 치역 분리 검사
    def _is_monotone_on(iv_set: sp.Interval) -> bool | None:
        try:
            if sp.calculus.util.is_strictly_increasing(expr_sym, iv_set) is True:
                return True
            if sp.calculus.util.is_strictly_decreasing(expr_sym, iv_set) is True:
                return True
            open_iv = sp.Interval.open(iv_set.start, iv_set.end)
            inc_r = sp.calculus.util.is_strictly_increasing(expr_sym, open_iv)
            dec_r = sp.calculus.util.is_strictly_decreasing(expr_sym, open_iv)
            if inc_r is True or dec_r is True:
                return True
            if inc_r is False and dec_r is False:
                return False
            return None
        except Exception:
            return None

    def _extract_intervals(s_obj) -> list[sp.Interval]:
        """SymPy Set(Interval, Union, Complement)에서 Interval 조각들을 안전하게 추출"""
        if s_obj is None or s_obj.is_EmptySet:
            return []
        if isinstance(s_obj, sp.Interval):
            return [s_obj]
        if isinstance(s_obj, sp.Union):
            out = []
            for a in s_obj.args:
                out.extend(_extract_intervals(a))
            return out
        return []

    iv_pieces = _extract_intervals(dom)
    if iv_pieces:
        ranges = []
        for iv_p in iv_pieces:
            if _is_monotone_on(iv_p) is False:
                return (
                    False,
                    f"메인함수 {f_label}는 일대일대응이 아닙니다.\n"
                    f"(예: restrict(x^2, x >= 0)처럼 단조 구간으로 정의역을 제한해 보세요.)",
                    "", ""
                )
            try:
                ranges.append(sp.calculus.util.function_range(expr_sym, x_sym, iv_p))
            except Exception:
                pass
        for i in range(len(ranges)):
            for j in range(i + 1, len(ranges)):
                if not sp.Intersection(ranges[i], ranges[j]).is_EmptySet:
                    return False, f"메인함수 {f_label}는 구간 간 치역이 겹쳐 일대일대응이 아닙니다.", "", ""

    # 역함수 기호 풀이 및 유효 실수 분기 선택
    try:
        sols = sp.solve(sp.Eq(expr_sym, y_sym), x_sym)
    except Exception as e:
        return False, f"기호적 역함수를 구할 수 없습니다: {e}", "", ""
    if not sols:
        return False, f"{f_label}의 역함수를 초등함수로 표현할 수 없습니다.", "", ""

    sample_xs: list[float] = []
    for iv_p in iv_pieces[:4]:
        lo_f = float(sp.N(iv_p.start)) if iv_p.start.is_finite else None
        hi_f = float(sp.N(iv_p.end)) if iv_p.end.is_finite else None
        if lo_f is not None and hi_f is not None and hi_f > lo_f:
            sample_xs.extend([lo_f + 0.25 * (hi_f - lo_f), lo_f + 0.5 * (hi_f - lo_f), lo_f + 0.75 * (hi_f - lo_f)])
        elif lo_f is not None:
            sample_xs.extend([lo_f + 0.5, lo_f + 1.5, lo_f + 4.0])
        elif hi_f is not None:
            sample_xs.extend([hi_f - 0.5, hi_f - 1.5, hi_f - 4.0])
        else:
            sample_xs.extend([-2.3, -0.7, 0.7, 2.3])
    if not sample_xs:
        sample_xs = [-2.3, -0.7, 0.7, 2.3]

    valid_cands = []
    for cand in sols:
        # 복소수(I)가 명시적으로 포함된 후보는 제외
        if cand.has(sp.I):
            continue
        # 홀수 제곱근 등이 음수 입력에서 주복소근이 되지 않도록 real_root로 치환
        cand_real = cand.replace(
            lambda e: (
            isinstance(e, sp.Pow)
            and isinstance(e.exp, sp.Rational)
            and e.exp.q > 1
            and e.exp.q % 2 == 1
        ),
        lambda e: sp.real_root(e.base, e.exp.q) ** e.exp.p, )

        ok = 0
        for xv in sample_xs:
            try:
                yv = complex(expr_sym.subs(x_sym, xv).evalf())
                if abs(yv.imag) > 1e-6:
                    continue
                xv_back = complex(cand_real.subs(y_sym, yv.real).evalf())
                if abs(xv_back.imag) < 1e-5 and abs(xv_back.real - xv) < 1e-4:
                    ok += 1
            except Exception:
                continue
        if ok >= max(1, len(sample_xs) // 2):
            valid_cands.append((cand, cand_real))

    if not valid_cands:
        return False, f"{f_label}의 유효한 실수 역함수 식을 확정하지 못했습니다.", "", ""
    if len(valid_cands) > 1:
        return False, f"메인함수 {f_label}는 하나의 함숫값에 여러 {iv}가 대응되어 일대일대응이 아닙니다.", "", ""

    raw_inv_sym = valid_cands[0][0].subs(y_sym, x_sym)
    inv_sym = _replace_real_root_for_display(raw_inv_sym)
    inv_str_raw = _sympy_expr_to_calctech_str(inv_sym)
    unsafe_types = (sp.Piecewise, sp.LambertW, sp.RootOf, sp.CRootOf, sp.I)
    if any(inv_sym.has(t) for t in unsafe_types) or isinstance(inv_sym, sp.RootSum):
        return (
            False,
            f"{f_label}의 역함수는 닫힌 초등함수 식으로 표현하기 어렵습니다.\n"
            f"(메인 수식에 [y=x]를 입력해 대칭 그래프를 확인해 보세요.)",
            "", ""
        )

    inv_str_raw = _sympy_expr_to_calctech_str(inv_sym)
    if len(inv_str_raw) > 180:
        return (
            False,
            f"{f_label}의 역함수 식이 지나치게 복잡합니다.\n"
            f"(메인 수식에 [y=x]를 입력해 기하적 대칭 그래프를 확인해 보세요.)",
            "", ""
        )
    inv_rhs_str = _format_rroot_str(inv_str_raw, use_root_func=False)

    # 치역(=역함수 정의역)이 역함수 자연 정의역보다 좁을 때만 제한 조건 부착
    cond_engine, cond_disp, cond_latex = None, None, None
    try:
        inv_dom = sp.calculus.util.function_range(expr_sym, x_sym, dom)
        inv_nat_dom = sp.calculus.util.continuous_domain(inv_sym, x_sym, sp.S.Reals)
        extra = sp.Complement(inv_nat_dom, inv_dom)
        if extra is not sp.S.EmptySet and extra.is_EmptySet is not True:
            cond_engine = _sympy_set_to_cond_str(inv_dom, iv, for_display=False)
            cond_disp = _sympy_set_to_cond_str(inv_dom, iv, for_display=True)
            cond_latex = _sympy_set_to_latex_cond(inv_dom, iv)
    except Exception:
        # SymPy가 치역을 닫힌 형태로 못 구할 때 메인 패킷 y 배열 기반 보수적 제한 폴백
        if main_pkt is not None and main_pkt.get("y") is not None:
            vy = main_pkt["y"][np.isfinite(main_pkt["y"])]
            if len(vy) > 0:
                y_lo, y_hi = float(np.min(vy)), float(np.max(vy))
                if y_lo > -1e4 and y_hi < 1e4 and _should_attach_view_range(y_lo, y_hi, inv_sym, x_sym):
                    cond_engine = f"{y_lo:.6g} <= {iv} & {iv} <= {y_hi:.6g}"
                    cond_disp = f"{y_lo:.6g} <= {iv} <= {y_hi:.6g}"
                    cond_latex = rf"{y_lo:.6g} \leq {iv} \leq {y_hi:.6g}"
    
    inv_lhs_engine = f"{fname}^{{-1}}({iv})"   # editor2.set_latex()용
    inv_lhs_disp = f"{fname}^-1({iv})"         # 상태칩 표시용 (중괄호 노출 방지)
    inv_lhs_latex = f"{fname}^{{-1}}({iv})"
    inv_rhs_latex = _sympy_to_mpl_latex(inv_sym)
    if cond_engine:
        inv_tex = f"{inv_lhs_latex} = {inv_rhs_latex} \\quad ({cond_latex or cond_disp})"
        return (
            True,
            f"{inv_lhs_engine} = restrict({inv_rhs_str}, {cond_engine})",
            f"{inv_lhs_disp} = {inv_rhs_str} ({cond_disp})",
            inv_tex,
        )
    return (
        True,
        f"{inv_lhs_engine} = {inv_rhs_str}",
        f"{inv_lhs_disp} = {inv_rhs_str}",
        f"{inv_lhs_latex} = {inv_rhs_latex}",
    )

# ===========================
def format_clean_expr(expr: str) -> str:
    if not expr: return ""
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
def compute_symbolic_derivative_str(rhs_expr: str, indep_var: str = "x") -> str:
    """SymPy를 이용해 도함수 식 문자열을 1회 계산 (렌더링 루프 부하 방지)"""
    if not HAS_SYMPY or not rhs_expr:
        return ""
    try:
        v_sym = sp.Symbol(indep_var)
        local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, "frac": lambda a, b: a / b, indep_var: v_sym}
        norm = _normalize_constants(rhs_expr).replace("^", "**")
        expr_sym = _parse_calc_expr(norm, local_syms)
        diff_sym = sp.simplify(sp.diff(expr_sym, v_sym))
        d_str = str(diff_sym).replace("**", "^").replace("pi", "π")
        return format_clean_expr(d_str)
    except Exception: return ""
def _extract_modulated_trig_envelope(rhs_expr: str, indep_var: str, x_arr: np.ndarray) -> dict | None:
    """sin/cos에 비상수 항이 더해지거나 곱해진 A(x)*sin(kx+p)+B(x) 꼴의 포락선 방정식 추출"""
    if not HAS_SYMPY or not rhs_expr:
        return None
    if not re.search(r"\b(sin|cos)\b", rhs_expr):
        return None
    try:
        v_sym = sp.Symbol(indep_var, real=True)
        local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, indep_var: v_sym}
        expr = sp.expand(_parse_calc_expr(_normalize_constants(rhs_expr).replace("^", "**"), local_syms))

        A = sp.Wild("A", exclude=[sp.sin, sp.cos])
        B = sp.Wild("B", exclude=[sp.sin, sp.cos])
        k = sp.Wild("k", exclude=[v_sym])
        phi = sp.Wild("phi", exclude=[v_sym])

        matched = None
        for trig_fn in (sp.sin, sp.cos):
            m = expr.match(A * trig_fn(k * v_sym + phi) + B)
            if m and m[k] != 0 and m[A] != 0:
                matched = m
                break
        if matched is None:
            return None

        amp_sym = sp.simplify(matched[A])
        mid_sym = sp.simplify(matched[B])

        # 진폭 A(x)가 부호가 바뀌는 식(예: x*sin(x))이면 |A(x)|로 상·하한선 구성
        if amp_sym.is_number:
            abs_amp = abs(amp_sym)
        else:
            abs_amp = sp.Abs(amp_sym)

        max_sym = sp.simplify(mid_sym + abs_amp)
        min_sym = sp.simplify(mid_sym - abs_amp)

        # Abs(...) 내부 괄호만 깔끔히 |...| 로 변환
        def _clean_abs(s_obj) -> str:
            txt = _format_envelope_expr(s_obj).replace("**", "^").replace("pi", "π")
            return format_clean_expr(txt)

        max_fn = sp.lambdify(v_sym, max_sym, "numpy")
        mid_fn = sp.lambdify(v_sym, mid_sym, "numpy")
        min_fn = sp.lambdify(v_sym, min_sym, "numpy")

        with np.errstate(all="ignore"):
            y_max_arr = np.broadcast_to(np.asarray(max_fn(x_arr), dtype=float), x_arr.shape).copy()
            y_mid_arr = np.broadcast_to(np.asarray(mid_fn(x_arr), dtype=float), x_arr.shape).copy()
            y_min_arr = np.broadcast_to(np.asarray(min_fn(x_arr), dtype=float), x_arr.shape).copy()

        return {
            "is_periodic": False,
            "T": float("nan"),
            "T_label": "",
            "y_max_arr": y_max_arr,
            "y_mid_arr": y_mid_arr,
            "y_min_arr": y_min_arr,
            "max_label": _clean_abs(max_sym),
            "mid_label": _clean_abs(mid_sym),
            "min_label": _clean_abs(min_sym),
        }
    except Exception:
        return None
def _augment_transcendental_asymptotes_and_kps(pkt: dict, meta: dict | None, target: str = "f"):
    """atan, tanh 계열 수평·사선 점근선 SymPy 극한 복원 및 평탄 점근 구간 거짓 X절편 제거"""
    if not HAS_SYMPY or not meta:
        return
    rhs = meta.get("rhs_display", "")
    if not re.search(r"\b(atan|tanh|acot|asinh)\b", rhs):
        return

    is_g = (target == "g")
    asymp_key = "asymptotes_g" if is_g else "asymptotes_f"
    kp_key = "keypoints_g" if is_g else "keypoints_f"
    eval_df_fn = pkt.get("eval_dg_fn") if is_g else pkt.get("eval_df_fn")
    curve_pkt = (pkt.get("curves") or {}).get(target)

    iv = meta.get("indep_var", "x")
    dv = meta.get("dep_var", "y")
    x_arr = pkt["x"]
    try:
        v_sym = sp.Symbol(iv, real=True)
        local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, iv: v_sym}
        expr = _parse_calc_expr(_normalize_constants(rhs).replace("^", "**"), local_syms)

        existing = pkt.setdefault(asymp_key, [])
        for sign_dir, inf_pt in ((1, sp.oo), (-1, -sp.oo)):
            m_sym = sp.limit(expr / v_sym, v_sym, inf_pt)
            if m_sym is None or not m_sym.is_finite:
                continue
            b_sym = sp.limit(expr - m_sym * v_sym, v_sym, inf_pt)
            if b_sym is None or not b_sym.is_finite:
                continue

            m_val = float(sp.N(m_sym, 15))
            b_val = float(sp.N(b_sym, 15))
            if abs(m_val) < 1e-12:
                # 수평 점근선 (type 1)
                b_str = restore_exact_symbol(b_val)
                eq_str = f"{dv} = {b_str}"
                if not any(a["type"] == 1 and abs(a["value"] - b_val) < 1e-4 for a in existing):
                    existing.append({
                        "type": 1,
                        "value": b_val,
                        "confirmed": True,
                        "equation": eq_str,
                        "curve_y": None,
                    })
            else:
                # 사선 점근선 (type 2)
                line_sym = sp.simplify(m_sym * v_sym + b_sym)
                eq_rhs = format_clean_expr(str(line_sym).replace("**", "^").replace("pi", "π"))
                eq_str = f"{dv} = {eq_rhs}"
                
                matched = next(
                (
                    a for a in existing
                    if a["type"] == 2
                    and abs(a.get("slope", 0.0) - m_val) < 1e-4
                    and abs(a["value"] - b_val) < 1e-4
                ), None, )
                if matched is None:
                    existing.append({
                        "type": 2,
                        "value": b_val,
                        "confirmed": True,
                        "equation": eq_str,
                        "curve_y": m_val * x_arr + b_val,
                    })
                else:
                # C DLL의 수치 근사식을 SymPy의 정확한 기호식으로 교체
                    matched["equation"] = eq_str

        if not is_g:
            pkt["asymptotes"] = existing
        if curve_pkt is not None:
            curve_pkt["asymptotes"] = existing

        # y = 0 수평 점근선에 평탄하게 붙으면서 생성된 거짓 X절편(기울기·곡률 모두 0) 제거
        raw_kps = pkt.get(kp_key, pkt.get("keypoints", []) if not is_g else [])
        cleaned_kps = []
        for kp in raw_kps:
            if kp["type"] == 0 and eval_df_fn is not None:
                kx = kp["x"]
                df_val = abs(float(eval_df_fn(kx)))
                if math.isfinite(df_val) and df_val < 1e-7:
                    continue
            cleaned_kps.append(kp)
        pkt[kp_key] = cleaned_kps
        if not is_g:
            pkt["keypoints"] = cleaned_kps
        if curve_pkt is not None:
            curve_pkt["keypoints"] = cleaned_kps
    except Exception:
        pass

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

    def _build_single_curve_packet(
        self,
        raw_rhs: str,
        indep_var: str,
        x_range: tuple[float, float],
        num_points: int,
    ) -> dict:
        """함수 1개(단일식 또는 Piecewise/Restrict 분기식)를 독립된 완전 패킷으로 생성"""
        if self.lib is None:
            raise RuntimeError("CalcTechCProject.dll이 로드되지 않았습니다.")

        x_min, x_max = float(x_range[0]), float(x_range[1])
        c_dbl_p = POINTER(c_double)
        branches = extract_piecewise_branches(raw_rhs)

        def _compile_and_sample_branch(b_expr: str):
            c_expr = re.sub(rf"\b{re.escape(indep_var)}\b", "x", b_expr) if indep_var != "x" else b_expr
            c_expr = re.sub(r"\be\b", f"({math.e:.16g})", c_expr)
            root = self.lib.calctech_parse_formula(c_expr.encode("utf-8"))
            if not root:
                raise ValueError(f"[모듈 I 오류] 수식을 파싱할 수 없습니다: {b_expr}")

            latex_buf = ctypes.create_string_buffer(512)
            self.lib.ast_to_latex(root, latex_buf, 512)
            b_latex = latex_buf.value.decode("utf-8", errors="replace")
            print(f"[PARSE] b_expr={b_expr!r} -> c_expr={c_expr!r} -> latex={b_latex!r}")

            xs = np.zeros(num_points, dtype=np.float64)
            ys = np.zeros(num_points, dtype=np.float64)
            dys = np.zeros(num_points, dtype=np.float64)
            d2ys = np.zeros(num_points, dtype=np.float64)
            ints = np.zeros(num_points, dtype=np.float64)

            self.lib.sample_calculus_arrays(
                root, x_min, x_max, num_points,
                xs.ctypes.data_as(c_dbl_p),
                ys.ctypes.data_as(c_dbl_p),
                dys.ctypes.data_as(c_dbl_p),
                d2ys.ctypes.data_as(c_dbl_p),
                ints.ctypes.data_as(c_dbl_p),
            )

            MAX_KP = 128
            kp_buf = (GraphKeyPoint * MAX_KP)()
            kp_cnt = self.lib.extract_graph_keypoints(root, None, x_min, x_max, kp_buf, MAX_KP)
            kps = [
                {
                    "type": int(kp_buf[i].type),
                    "x": float(kp_buf[i].x),
                    "y": float(kp_buf[i].y),
                    "label": kp_buf[i].label.decode("utf-8", errors="replace"),
                }
                for i in range(kp_cnt)
                if int(kp_buf[i].type) != 5
            ]

            p_buf = ctypes.create_string_buffer(64)
            pval = float(self.lib.detect_function_period(root, x_max - x_min, p_buf, 64))
            if math.isfinite(pval) and pval > 1e-6:
                per_val, per_lbl = pval, restore_symbolic_irrational(pval)
            else:
                per_val, per_lbl = float("nan"), "None"

            MAX_AS = 32
            as_buf = (GAsymp * MAX_AS)()
            as_cnt = self.lib.calctech_analyze_asymptotes(
                root, x_min, x_max, num_points,
                None, 0, None, None, 0,
                as_buf, MAX_AS,
            )
            asymps = []
            for i in range(as_cnt):
                if not as_buf[i].is_confirmed:
                    continue
                eq_str = as_buf[i].equation.decode("utf-8", errors="replace")
                a_type = int(as_buf[i].type)
                curve_y = None
                if a_type in (2, 3) and "=" in eq_str:
                    rhs_a = eq_str.split("=", 1)[1].strip()
                    a_ast = self.lib.calctech_parse_formula(rhs_a.encode("utf-8"))
                    if a_ast:
                        curve_y = np.zeros(num_points, dtype=np.float64)
                        dummy_x = np.zeros(num_points, dtype=np.float64)
                        dummy_dy = np.zeros(num_points, dtype=np.float64)
                        dummy_d2y = np.zeros(num_points, dtype=np.float64)
                        dummy_int = np.zeros(num_points, dtype=np.float64)
                        self.lib.sample_calculus_arrays(
                            a_ast, x_min, x_max, num_points,
                            dummy_x.ctypes.data_as(c_dbl_p),
                            curve_y.ctypes.data_as(c_dbl_p),
                            dummy_dy.ctypes.data_as(c_dbl_p),
                            dummy_d2y.ctypes.data_as(c_dbl_p),
                            dummy_int.ctypes.data_as(c_dbl_p),
                        )
                        self.lib.free_ast(a_ast)
                asymps.append({
                    "type": a_type,
                    "value": float(as_buf[i].value),
                    "confirmed": True,
                    "equation": eq_str,
                    "curve_y": curve_y,
                })

            def _ev(xv):
                return self.lib.eval_ast(root, float(xv))

            def _ev_df(xv):
                xv, h = float(xv), 1e-6
                yp = self.lib.eval_ast(root, xv + h)
                ym = self.lib.eval_ast(root, xv - h)
                return (yp - ym) / (2.0 * h) if (math.isfinite(yp) and math.isfinite(ym)) else float("nan")

            def _int(a, b):
                return self.lib.num_integrate(root, float(a), float(b), 1000)

            def _samp(lo, hi, n=300):
                sxs = np.zeros(n, dtype=np.float64)
                sys_ = np.zeros(n, dtype=np.float64)
                self.lib.sample_calculus_arrays(
                    root, float(lo), float(hi), n,
                    sxs.ctypes.data_as(c_dbl_p), sys_.ctypes.data_as(c_dbl_p),
                    None, None, None,
                )
                return sxs, sys_

            rad_endpoints = []
            if HAS_SYMPY:
                try:
                    v_sym = sp.Symbol(indep_var, real=True)
                    loc = {"e": sp.E, "pi": sp.pi, "ln": sp.log, "exp": sp.exp, "abs": sp.Abs, indep_var: v_sym}
                    b_sym = _parse_calc_expr(_normalize_constants(b_expr).replace("^", "**"), loc)
                    rad_endpoints = [
                        {"x": rx, "y": ry, "closed": True}
                        for rx, ry, _ in find_radical_endpoints(b_sym, v_sym)
                    ]
                except Exception:
                    pass

            return {
                "root": root,
                "c_expr": c_expr,
                "f_latex": b_latex,
                "x": xs, "y": ys, "dy": dys, "d2y": d2ys, "int_y": ints,
                "keypoints": kps,
                "asymptotes": asymps,
                "endpoints": rad_endpoints,
                "period_val": per_val,
                "period_label": per_lbl,
                "eval_fn": _ev,
                "eval_df_fn": _ev_df,
                "integrate_fn": _int,
                "sample_interval_fn": _samp,
                "cleanup_fn": lambda r=root: self.lib.free_ast(r) if r else None,
            }

        # 단일 수식인 경우 바로 반환
        if len(branches) == 1 and branches[0][1] is None:
            return _compile_and_sample_branch(branches[0][0])

        # 조건부/구간 분기 수식인 경우 분기별 병합 및 수직선 판정
        branch_pkts, cleanups, endpoints = [], [], []
        try:
            for b_expr, b_cond in branches:
                sub = _compile_and_sample_branch(b_expr)
                cleanups.append(sub["cleanup_fn"])
                pred = build_domain_predicate(b_cond, indep_var)
                mask = pred(sub["x"])
                for arr_key in ("y", "dy", "d2y"):
                    sub[arr_key] = np.where(mask, sub[arr_key], np.nan)
                sub["keypoints"] = [kp for kp in sub["keypoints"] if pred(kp["x"])]
                sub["asymptotes"] = [a for a in sub["asymptotes"] if a["type"] != 0 or pred(a["value"])]
                for bx, is_closed in extract_domain_endpoints(b_cond, indep_var):
                    by = float(sub["eval_fn"](bx))
                    if math.isfinite(by):
                        endpoints.append({"x": bx, "y": by, "closed": is_closed})
                branch_pkts.append((sub, pred))
        except Exception:
            for fn in cleanups:
                fn()
            raise

        x_arr = branch_pkts[0][0]["x"]
        is_func, bad_x, bad_ys = run_vertical_line_test(branch_pkts, x_arr, endpoints)
        if not is_func:
            for fn in cleanups:
                fn()
            ys_str = ", ".join(restore_exact_symbol(v) for v in bad_ys)
            raise ValueError(
                f"수직선 판정 실패: x = {restore_exact_symbol(bad_x)}에서 "
                f"두 개 이상의 함숫값({ys_str})이 존재하여 함수가 아닙니다."
            )

        y_merged = np.full_like(x_arr, np.nan)
        dy_merged = np.full_like(x_arr, np.nan)
        d2y_merged = np.full_like(x_arr, np.nan)
        merged_kps, merged_asymps = [], []
        for sub, _ in branch_pkts:
            valid = np.isfinite(sub["y"])
            y_merged = np.where(valid, sub["y"], y_merged)
            dy_merged = np.where(valid, sub["dy"], dy_merged)
            d2y_merged = np.where(valid, sub["d2y"], d2y_merged)
            merged_kps.extend(sub["keypoints"])
            merged_asymps.extend(sub["asymptotes"])

        def _dispatch_eval(key):
            def _fn(xv):
                for spkt, pred in branch_pkts:
                    if pred(float(xv)):
                        return spkt[key](xv)
                return float("nan")
            return _fn

        def _pw_integrate(a, b):
            sign = 1.0 if b >= a else -1.0
            lo, hi = sorted((float(a), float(b)))
            xs_i = np.linspace(lo, hi, 400)
            ys_i = np.nan_to_num(np.array([_dispatch_eval("eval_fn")(float(v)) for v in xs_i]), nan=0.0)
            area = float(np.trapezoid(ys_i, xs_i) if hasattr(np, "trapezoid") else np.trapz(ys_i, xs_i))
            return sign * area

        def _pw_sample(lo, hi, n=300):
            xs_s = np.linspace(lo, hi, n)
            ys_s = np.array([_dispatch_eval("eval_fn")(float(v)) for v in xs_s], dtype=float)
            return xs_s, ys_s

        return {
            "root": None,
            "c_expr": raw_rhs,
            "f_latex": branch_pkts[0][0]["f_latex"],
            "x": x_arr, "y": y_merged, "dy": dy_merged, "d2y": d2y_merged,
            "int_y": branch_pkts[0][0]["int_y"],
            "keypoints": merged_kps,
            "asymptotes": merged_asymps,
            "endpoints": endpoints,
            "period_val": float("nan"),
            "period_label": "None",
            "eval_fn": _dispatch_eval("eval_fn"),
            "eval_df_fn": _dispatch_eval("eval_df_fn"),
            "integrate_fn": _pw_integrate,
            "sample_interval_fn": _pw_sample,
            "cleanup_fn": lambda: [fn() for fn in cleanups],
        }

    def run_pipeline(
        self,
        f_expr: str,
        g_expr: str = None,
        x_range=(-6.0, 6.0),
        num_points=1600,
        canvas_width_px=1000,
        pi_mode=False,
        scale_target=0,
    ):
        return self.run_piecewise_pipeline(
            raw_f_rhs=f_expr,
            indep_var_f="x",
            raw_g_rhs=g_expr,
            indep_var_g="x",
            x_range=x_range,
            num_points=num_points,
            canvas_width_px=canvas_width_px,
            pi_mode=pi_mode,
            scale_target=scale_target,
        )

    def run_piecewise_pipeline(
        self,
        raw_f_rhs: str | None,
        indep_var_f: str = "x",
        raw_g_rhs: str | None = None,
        indep_var_g: str = "x",
        x_range=(-6.0, 6.0),
        num_points=1600,
        canvas_width_px=1000,
        pi_mode=False,
        scale_target=0,
    ):
        if not raw_f_rhs and not raw_g_rhs:
            raise ValueError("최소 한 개 이상의 함수 수식을 입력해주세요.")

        x_min, x_max = float(x_range[0]), float(x_range[1])
        c_dbl_p = POINTER(c_double)

        pkt_f = self._build_single_curve_packet(raw_f_rhs, indep_var_f, x_range, num_points) if raw_f_rhs else None
        try:
            pkt_g = self._build_single_curve_packet(raw_g_rhs, indep_var_g, x_range, num_points) if raw_g_rhs else None
        except Exception:
            if pkt_f:
                pkt_f["cleanup_fn"]()
            raise

        primary = pkt_f if pkt_f is not None else pkt_g
        x_arr = primary["x"]

        # 두 함수 모두 존재할 때 교점(type == 5) 추출
        intersections = []
        if pkt_f is not None and pkt_g is not None:
            if pkt_f["root"] and pkt_g["root"]:
                MAX_KP = 128
                kp_buf = (GraphKeyPoint * MAX_KP)()
                kp_cnt = self.lib.extract_graph_keypoints(
                    pkt_f["root"], pkt_g["root"], x_min, x_max, kp_buf, MAX_KP
                )
                for i in range(kp_cnt):
                    if int(kp_buf[i].type) == 5:
                        ix, iy = float(kp_buf[i].x), float(kp_buf[i].y)
                        if math.isfinite(pkt_f["eval_fn"](ix)) and math.isfinite(pkt_g["eval_fn"](ix)):
                            intersections.append({
                                "type": 5,
                                "x": ix,
                                "y": iy,
                                "label": kp_buf[i].label.decode("utf-8", errors="replace"),
                            })
            else:
                def _h_diff(xv: float) -> float:
                    yf = float(pkt_f["eval_fn"](xv))
                    yg = float(pkt_g["eval_fn"](xv))
                    return (yf - yg) if (math.isfinite(yf) and math.isfinite(yg)) else float("nan")

                def _refine_intersection(lo: float, hi: float, d_lo: float, d_hi: float) -> float:
                    if abs(d_lo) < 1e-12:
                        return lo
                    if abs(d_hi) < 1e-12:
                        return hi
                    for _ in range(52):
                        mid = 0.5 * (lo + hi)
                        d_mid = _h_diff(mid)
                        if not math.isfinite(d_mid) or abs(d_mid) < 1e-13:
                            return mid
                        if d_lo * d_mid <= 0.0:
                            hi, d_hi = mid, d_mid
                        else:
                            lo, d_lo = mid, d_mid
                        if (hi - lo) < 1e-12:
                            break
                    return 0.5 * (lo + hi)

                def _append_intersection(ix: float):
                    if not (x_min <= ix <= x_max):
                        return
                    yf = float(pkt_f["eval_fn"](ix))
                    yg = float(pkt_g["eval_fn"](ix))
                    if not (math.isfinite(yf) and math.isfinite(yg)) or abs(yf - yg) > 1e-6:
                        return
                    if all(abs(ix - p["x"]) > 1e-3 for p in intersections):
                        intersections.append({
                            "type": 5,
                            "x": ix,
                            "y": yf,
                            "label": f"({restore_exact_symbol(ix)}, {restore_exact_symbol(yf)})",
                        })

                # 1) 부호 변화 구간 이분법 정밀 탐색 (오차 < 1e-12)
                diff = pkt_f["y"] - pkt_g["y"]
                valid = np.isfinite(diff[:-1]) & np.isfinite(diff[1:]) & (np.abs(diff[1:] - diff[:-1]) < 50.0)
                for i in np.where(valid & ((diff[:-1] * diff[1:]) <= 0.0))[0]:
                    ix = _refine_intersection(float(x_arr[i]), float(x_arr[i + 1]), float(diff[i]), float(diff[i + 1]))
                    _append_intersection(ix)

                # 2) restrict/piecewise 경계점 직접 검사 ((0, 0) 같은 한쪽 정의역 끝점 교점 포착)
                for ep in pkt_f.get("endpoints", []) + pkt_g.get("endpoints", []):
                    _append_intersection(float(ep["x"]))

                intersections.sort(key=lambda p: p["x"])

        # 동적 축 스케일 계산 (f와 g 모두 대칭 반영)
        y_f_arr = pkt_f["y"] if pkt_f else None
        y_g_arr = pkt_g["y"] if pkt_g else None
        root_f = pkt_f["root"] if pkt_f else None
        root_g = pkt_g["root"] if pkt_g else None

        if scale_target == 1 and pkt_g is not None:
            effective_target = 2
        elif pkt_f is not None:
            effective_target = 1 if scale_target == 1 else (scale_target + 1)
        else:
            effective_target = 2

        opt = ScaleOption(x_unit_mode=0, scale_target=effective_target, include_origin_y=True, target_ticks=8)
        scale = self.lib.compute_dynamic_axis_scale(
            root_f, root_g, x_min, x_max,
            y_f_arr.ctypes.data_as(c_dbl_p) if y_f_arr is not None else None,
            y_g_arr.ctypes.data_as(c_dbl_p) if y_g_arr is not None else None,
            num_points, ctypes.byref(opt),
        )

        # 선택된 기준 함수(f 또는 g) 단독 Y축 범위 및 π 눈금 보정
        ref_pkt = pkt_g if (scale_target == 1 and pkt_g is not None) else (pkt_f if pkt_f is not None else pkt_g)
        target_y = y_g_arr if (scale_target == 1 and y_g_arr is not None) else (y_f_arr if y_f_arr is not None else y_g_arr)

        # 1) 삼각함수 주기가 실제로 탐지된 경우에만 π 눈금 허용
        has_pi_period = (
            ref_pkt is not None
            and math.isfinite(ref_pkt["period_val"])
            and ref_pkt["period_val"] > 1e-6
            and abs((ref_pkt["period_val"] / math.pi) - round(ref_pkt["period_val"] / math.pi)) < 1e-3
        )
        scale.resolved_pi_x = 1 if has_pi_period else 0

        # 2) f(x) 또는 g(x) 단독 기준일 때 해당 함수의 샘플 배열로 Y축 범위 확정
        if target_y is not None and scale_target in (0, 1):
            fin_y = target_y[np.isfinite(target_y) & (np.abs(target_y) < 1e5)]
            if len(fin_y) > 0:
                ylo, yhi = float(np.min(fin_y)), float(np.max(fin_y))
                if abs(yhi - ylo) < 1e-6:
                    ylo -= 1.0
                    yhi += 1.0
                pad = max((yhi - ylo) * 0.12, 0.5)
                scale.y_min = min(ylo - pad, -0.5)
                scale.y_max = max(yhi + pad, 0.5)
                scale.y_tick_step = (scale.y_max - scale.y_min) / 8.0

        if scale_target == 2:
            x_span = max(scale.x_max - scale.x_min, 1e-6)
            plot_w = max(canvas_width_px - 96, 100)
            plot_h = max(int(canvas_width_px * 0.56) - 92, 100)
            half_y = 0.5 * x_span * (plot_h / plot_w)

            # 가능하면 원점(0, 0)이 화면 중앙에 오도록 고정
            # (함수가 전부 0보다 훨씬 위나 아래에만 있을 때만 최소/최대 쪽으로 살짝 이동)
            if scale.y_min <= 0.0 <= scale.y_max:
                y_mid = 0.0
            elif scale.y_min > 0.0:
                y_mid = 0.0 if scale.y_min <= half_y else (scale.y_min + half_y * 0.5)
            else:
                y_mid = 0.0 if scale.y_max >= -half_y else (scale.y_max - half_y * 0.5)

            scale.y_min = y_mid - half_y
            scale.y_max = y_mid + half_y
            scale.y_tick_step = scale.x_tick_step
            scale.is_1to1_locked = 1

        def _cleanup_all():
            if pkt_f:
                pkt_f["cleanup_fn"]()
            if pkt_g:
                pkt_g["cleanup_fn"]()

        nan_arr = np.full_like(x_arr, np.nan)
        return {
            "engine": "C DLL 네이티브 커널 (대칭 듀얼 파이프라인)",
            "curves": {"f": pkt_f, "g": pkt_g},
            "f_latex": primary["f_latex"],
            "x": x_arr,
            "y": pkt_f["y"] if pkt_f else nan_arr,
            "dy": pkt_f["dy"] if pkt_f else nan_arr,
            "d2y": pkt_f["d2y"] if pkt_f else nan_arr,
            "int_y": pkt_f["int_y"] if pkt_f else nan_arr,
            "yg": pkt_g["y"] if pkt_g else None,
            "dyg": pkt_g["dy"] if pkt_g else None,
            "d2yg": pkt_g["d2y"] if pkt_g else None,
            "scale": scale,
            "keypoints": primary["keypoints"],
            "keypoints_f": pkt_f["keypoints"] if pkt_f else [],
            "keypoints_g": pkt_g["keypoints"] if pkt_g else [],
            "asymptotes": primary["asymptotes"],
            "asymptotes_f": pkt_f["asymptotes"] if pkt_f else [],
            "asymptotes_g": pkt_g["asymptotes"] if pkt_g else [],
            "endpoints_f": pkt_f["endpoints"] if pkt_f else [],
            "endpoints_g": pkt_g["endpoints"] if pkt_g else [],
            "intersections": intersections,
            "period_val": primary["period_val"],
            "period_label": primary["period_label"],
            "period_val_f": pkt_f["period_val"] if pkt_f else float("nan"),
            "period_label_f": pkt_f["period_label"] if pkt_f else "None",
            "period_val_g": pkt_g["period_val"] if pkt_g else float("nan"),
            "period_label_g": pkt_g["period_label"] if pkt_g else "None",
            "eval_fn": pkt_f["eval_fn"] if pkt_f else (lambda _: float("nan")),
            "eval_g_fn": pkt_g["eval_fn"] if pkt_g else (lambda _: float("nan")),
            "eval_df_fn": pkt_f["eval_df_fn"] if pkt_f else (lambda _: float("nan")),
            "eval_dg_fn": pkt_g["eval_df_fn"] if pkt_g else (lambda _: float("nan")),
            "integrate_fn": pkt_f["integrate_fn"] if pkt_f else (lambda a, b: float("nan")),
            "integrate_g_fn": pkt_g["integrate_fn"] if pkt_g else (lambda a, b: float("nan")),
            "sample_interval_fn": pkt_f["sample_interval_fn"] if pkt_f else (lambda lo, hi, n=300: (np.linspace(lo, hi, n), np.full(n, np.nan))),
            "sample_interval_g_fn": pkt_g["sample_interval_fn"] if pkt_g else (lambda lo, hi, n=300: (np.linspace(lo, hi, n), np.full(n, np.nan))),
            "cleanup_fn": _cleanup_all,
            "f_expr": raw_f_rhs or "",
            "g_expr": raw_g_rhs,
        }
# endregion

# region 4. PyQt6 통합 벡터 캔버스 (DraggablePIPWidget, CalcTechIntegratedCanvas 클래스 & PIPMension 클래스 존재)
def _format_pip_val(val: float) -> str:
    """PIP 격자 보간 오차(-267/85 등) 방지를 위해 π 유리수 배수를 최우선 복원"""
    if not math.isfinite(val):
        return "NaN"
    if abs(val) < 1e-3:
        return "0"
    # 1순위: π의 유리수 배수 검사 (격자 오차 허용폭 1.5e-3)
    pi_ratio = val / math.pi
    frac_pi = Fraction(pi_ratio).limit_denominator(12)
    if abs(pi_ratio - float(frac_pi)) < 1e-4 and frac_pi.numerator != 0:
        num, den = frac_pi.numerator, frac_pi.denominator
        sign = "-" if num < 0 else ""
        anum = abs(num)
        num_s = "" if anum == 1 else str(anum)
        return f"{sign}{num_s}π" if den == 1 else f"{sign}{num_s}π/{den}"
    # 2순위: 일반 유리수·무리수 엄격 복원 (267/85 오탐 방지용 eps=1e-5)
    return restore_symbolic_irrational(val, eps=1e-5)

@dataclass
class _AnchorCacheEntry:
    formula_key: str
    anchor_center: float
    period: float | None = None
    phase: float = 0.0
    # (x, y) 좌표 및 (x, y) 라벨을 한 번 확정되면 바꾸지 않고 보관
    fixed_points: dict[str, tuple[float, float]] = field(default_factory=dict)
    fixed_labels: dict[str, str] = field(default_factory=dict)

class FeatureAnchorFilter:
    """
    1) 줌/팬 시 특징점 좌표·복원 라벨 고정 및 점근선 발산 노이즈 필터링
    2) 주기함수일 때 기준 주기 중심 기준 좌우 +-neighbor_cycles 주기(기본 +-1.5*T)만 심화정보 노출
    """

    def __init__(self, neighbor_cycles: int = 1, asymptote_y_cap: float = 500.0):
        self.neighbor_cycles = max(0, int(neighbor_cycles))
        self.asymptote_y_cap = float(asymptote_y_cap)
        self._cache: _AnchorCacheEntry | None = None

    def reset(self):
        self._cache = None

    @staticmethod
    def make_formula_key(f_expr: str, g_expr: str = "") -> str:
        return f"{f_expr.strip()}||{g_expr.strip()}"

    def _is_valid_point(self, x: float, y: float, y_limit: float) -> bool:
        if not (math.isfinite(x) and math.isfinite(y)):
            return False
        # 점근선 근처에서 y값이 폭주해 극값/무리수 복원을 망가뜨리는 샘플 차단
        return abs(y) <= y_limit

    def prepare_cycle_window(
        self,
        formula_key: str,
        x_min: float,
        x_max: float,
        period: float | None = None,
        phase: float = 0.0,
    ) -> tuple[float, float]:
        """
        현재 화면의 유효 심화정보 탐색 구간 [win_lo, win_hi]을 반환합니다.
        수식이 바뀌면 초기화하고, 주기함수면 기준 주기 중심에서 +-1.5*T 범위로 제한합니다.
        """
        view_center = 0.5 * (x_min + x_max)
        valid_period = (
            period is not None
            and math.isfinite(period)
            and period > 1e-9
            and (x_max - x_min) / period < 200.0  # 극단적 줌아웃 시 과밀 방지
        )

        if self._cache is None or self._cache.formula_key != formula_key:
            # 최초 입력 시 원점(0) 부근(화면에 0이 없으면 현재 화면 중심)을 기준 주기로 고정
            init_anchor = 0.0 if (x_min <= 0.0 <= x_max) else view_center
            if valid_period:
                anchor_center = phase + round((init_anchor - phase) / period) * period
            else:
                anchor_center = init_anchor

            self._cache = _AnchorCacheEntry(
                formula_key=formula_key,
                anchor_center=anchor_center,
                period=period if valid_period else None,
                phase=phase,
            )
        elif valid_period:
            # 캔버스를 옮겨 현재 화면 중심이 기준 주기 중심에서 0.75*T 이상 벗어나면 기준 주기 이동
            p = period
            if abs(view_center - self._cache.anchor_center) > 0.75 * p:
                self._cache.anchor_center = phase + round((view_center - phase) / p) * p
            self._cache.period = p
            self._cache.phase = phase
        else:
            self._cache.period = None

        if self._cache.period is not None:
            p = self._cache.period
            half_span = (self.neighbor_cycles + 0.5) * p
            c = self._cache.anchor_center
            return (c - half_span, c + half_span)

        return (x_min, x_max)

    def lock_point(
        self,
        bucket: str,
        index_key: str,
        x: float,
        y: float,
        label: str = "",
        y_span: float = 20.0,
    ) -> tuple[bool, float, float, str]:
        """
        특징점 좌표를 최초 1회 고정하고 이후 줌/팬에서는 동일 좌표를 반환합니다.
        반환값: (유효여부, 고정x, 고정y, 고정라벨)
        """
        assert self._cache is not None, "prepare_cycle_window()를 먼저 호출하세요."
        y_limit = max(self.asymptote_y_cap, abs(y_span) * 15.0)
        full_key = f"{bucket}:{index_key}"

        if full_key in self._cache.fixed_points:
            fx, fy = self._cache.fixed_points[full_key]
            flabel = self._cache.fixed_labels.get(full_key, label)
            return (True, fx, fy, flabel)

        if not self._is_valid_point(x, y, y_limit):
            return (False, x, y, label)

        self._cache.fixed_points[full_key] = (float(x), float(y))
        self._cache.fixed_labels[full_key] = label
        return (True, float(x), float(y), label)
    
class DraggablePIPWidget(QWidget):
    """플로팅 PIP 미니 창 (특징점·점근선 오버레이 + 드래그 이동 + 연쇄 클릭 지원)"""

    def __init__(self, parent, title: str, on_close=None, on_inner_click=None):
        super().__init__(parent)
        self.setFixedSize(340, 235)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self.title = title
        self.badge_text = ""
        self.on_close = on_close
        self.on_inner_click = on_inner_click
        self.ys2 = np.array([])
        self.discrete_steps = False

        self.xs = np.array([])
        self.ys = np.array([])
        self.curr_t = 0.0
        self.curr_val = float("nan")
        self.y_label = ""

        # PIP 내부 특징점 및 수직 점근선 버퍼
        self.pip_keypoints: list[dict] = []
        self.pip_asymp_xs: list[float] = []
        self._dragging = False
        self._drag_offset = QPointF()
        self._press_pos = QPointF()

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

    def _extract_pip_features(self):
        """PIP 샘플 배열(xs, ys)에서 X절편, 극대/극소 벡터 추출"""
        self.pip_keypoints.clear()
        self.pip_asymp_xs.clear()
        if self.discrete_steps or len(self.xs) < 10:
            return

        xs, ys = self.xs, self.ys
        finite = np.isfinite(ys[:-1]) & np.isfinite(ys[1:])
        jump_ok = np.abs(ys[1:] - ys[:-1]) < 25.0

        # X절편 (부호 반전 구간)
        zero_idx = np.where(finite & jump_ok & ((ys[:-1] * ys[1:]) <= 0.0))[0]
        for i in zero_idx[:8]:
            denom = ys[i + 1] - ys[i]
            rx = float(xs[i] - ys[i] * (xs[i + 1] - xs[i]) / denom) if abs(denom) > 1e-12 else float(xs[i])
            self.pip_keypoints.append({"type": 0, "x": rx, "y": 0.0, "label": f"({_format_pip_val(rx)}, 0)"})

        # 극대(2) · 극소(3)
        dy = np.gradient(ys, xs)
        dfin = np.isfinite(dy[:-1]) & np.isfinite(dy[1:]) & jump_ok
        ext_idx = np.where(dfin & ((dy[:-1] * dy[1:]) <= 0.0))[0]
        for i in ext_idx[:8]:
            ex, ey = float(xs[i]), float(ys[i])
            kp_t = 2 if dy[i] > 0 else 3
            self.pip_keypoints.append({"type": kp_t, "x": ex, "y": ey, "label": f"({_format_pip_val(ex)}, {_format_pip_val(ey)})"})

    def update_data(self, xs, ys, curr_t: float, curr_val: float, badge_text: str = "", y_label: str = "", ys2=None, discrete_steps: bool = False):
        self.xs = np.asarray(xs, dtype=float)
        self.ys = np.asarray(ys, dtype=float)
        self.ys2 = np.asarray(ys2, dtype=float) if ys2 is not None else np.array([])
        self.discrete_steps = discrete_steps
        self.curr_t = curr_t
        self.curr_val = curr_val
        self.badge_text = badge_text
        self.y_label = y_label
        self._extract_pip_features()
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
            if (event.position() - self._press_pos).manhattanLength() < 4 and self.on_inner_click:
                self.on_inner_click()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p.setBrush(QBrush(QColor(22, 25, 32, 244)))
        p.setPen(QPen(QColor("#4b5563"), 1.3))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)

        p.setPen(QColor("#e5e7eb"))
        p.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        header = f"{self.title}  [{self.badge_text}]" if self.badge_text else self.title
        p.drawText(QRectF(10, 4, self.width() - 38, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, header)

        plot = QRectF(36, 30, self.width() - 48, self.height() - 50)
        p.setPen(QPen(QColor("#374151"), 1.0))
        p.drawRect(plot)

        if len(self.xs) < 2:
            return

        valid_mask = np.isfinite(self.ys)
        valid_y = self.ys[valid_mask]
        if len(valid_y) == 0:
            return

        valid_x = self.xs[valid_mask]
        x_min, x_max = float(valid_x[0]), float(valid_x[-1])
        if abs(x_max - x_min) < 1e-6:
            x_min, x_max = float(self.xs[0]), float(self.xs[-1])

        y_lo, y_hi = float(np.percentile(valid_y, 2)), float(np.percentile(valid_y, 98))
        if abs(y_hi - y_lo) < 1e-6:
            y_lo -= 1.0
            y_hi += 1.0
        pad = (y_hi - y_lo) * 0.20
        y_min, y_max = y_lo - pad, y_hi + pad

        def to_pt(xv, yv):
            sx = plot.left() + (xv - x_min) / max(x_max - x_min, 1e-9) * plot.width()
            sy = plot.bottom() - (yv - y_min) / max(y_max - y_min, 1e-9) * plot.height()
            return QPointF(sx, sy)

        p.save()
        p.setClipRect(plot)

        # 0 기준축
        if y_min <= 0 <= y_max:
            y0 = to_pt(x_min, 0).y()
            p.setPen(QPen(QColor("#4b5563"), 1.0))
            p.drawLine(QPointF(plot.left(), y0), QPointF(plot.right(), y0))
        if x_min <= 0 <= x_max:
            x0 = to_pt(0, y_min).x()
            p.setPen(QPen(QColor("#374151"), 1.0, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x0, plot.top()), QPointF(x0, plot.bottom()))

        # 수직 점근선 렌더링
        p.setPen(QPen(QColor("#ef4444"), 1.2, Qt.PenStyle.DotLine))
        for ax in self.pip_asymp_xs:
            if x_min <= ax <= x_max:
                px_a = to_pt(ax, 0).x()
                p.drawLine(QPointF(px_a, plot.top()), QPointF(px_a, plot.bottom()))

        # 파생함수 메인 곡선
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

        # 보조 비교 곡선(ys2)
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

        # 이산 스텝 모드
        if self.discrete_steps:
            p.setBrush(QBrush(QColor("#60a5fa")))
            p.setPen(Qt.PenStyle.NoPen)
            for xv, yv in zip(self.xs, self.ys):
                if math.isfinite(yv):
                    p.drawEllipse(to_pt(xv, yv), 3.0, 3.0)

        # PIP 특징점 (X절편, 극대, 극소) 마커 및 겹침 회피 라벨
        placed_boxes = []
        p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
        for kp in self.pip_keypoints:
            if not (x_min <= kp["x"] <= x_max and y_min <= kp["y"] <= y_max):
                continue
            kpt = to_pt(kp["x"], kp["y"])
            _, col_hex, shape = KP_TYPE_STYLES.get(kp["type"], ("점", "#22c55e", "circle"))
            col = QColor(col_hex)
            p.setBrush(QBrush(col))
            p.setPen(QPen(QColor("#ffffff"), 1.0))
            r = 3.8
            if shape == "triangle_up":
                p.drawPolygon(QPolygonF([QPointF(kpt.x(), kpt.y() - r * 1.3), QPointF(kpt.x() - r, kpt.y() + r), QPointF(kpt.x() + r, kpt.y() + r)]))
            elif shape == "triangle_down":
                p.drawPolygon(QPolygonF([QPointF(kpt.x(), kpt.y() + r * 1.3), QPointF(kpt.x() - r, kpt.y() - r), QPointF(kpt.x() + r, kpt.y() - r)]))
            else:
                p.drawEllipse(kpt, r, r)

            lbl = kp["label"]
            lw = max(len(lbl) * 5.8 + 6, 38)
            for ox, oy in ((5, -14), (5, 3), (-lw - 4, -14), (-lw - 4, 3)):
                cand = QRectF(kpt.x() + ox, kpt.y() + oy, lw, 13)
                if plot.contains(cand) and not any(cand.intersects(b) for b in placed_boxes):
                    placed_boxes.append(cand)
                    p.setBrush(QBrush(QColor(18, 20, 26, 210)))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(cand, 2, 2)
                    p.setPen(col)
                    p.drawText(cand, Qt.AlignmentFlag.AlignCenter, lbl)
                    break

        # 현재 기준점 t 십자 점선 + 형광 녹색 실시간 점
        if x_min <= self.curr_t <= x_max and math.isfinite(self.curr_val):
            cpt = to_pt(self.curr_t, self.curr_val)
            p.setPen(QPen(QColor("#6b7280"), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(cpt.x(), plot.top()), QPointF(cpt.x(), plot.bottom()))
            p.drawLine(QPointF(plot.left(), cpt.y()), QPointF(plot.right(), cpt.y()))

            p.setBrush(QBrush(QColor("#22c55e")))
            p.setPen(QPen(QColor("#ffffff"), 1.3))
            p.drawEllipse(cpt, 5.0, 5.0)
        p.restore()

        # 축 눈금 라벨
        p.setPen(QColor("#9ca3af"))
        p.setFont(QFont("Consolas", 7))
        p.drawText(QRectF(2, plot.top() - 4, 32, 14), Qt.AlignmentFlag.AlignRight, f"{y_max:.2g}")
        p.drawText(QRectF(2, plot.bottom() - 10, 32, 14), Qt.AlignmentFlag.AlignRight, f"{y_min:.2g}")
        p.drawText(QRectF(plot.left(), plot.bottom() + 2, 50, 14), Qt.AlignmentFlag.AlignLeft, f"{x_min:.2g}")
        p.drawText(QRectF(plot.right() - 50, plot.bottom() + 2, 50, 14), Qt.AlignmentFlag.AlignRight, f"{x_max:.2g}")

def compute_pip_symbolic_formulas(
    pkt: dict,
    mode_id: int,
    t: float,
    param_n: int = 4,
    sub_mode: str = "default",
    target: str = "f",
) -> list[tuple[str, str]]:
    """현재 PIP 모드의 파생함수 수식 목록 [(헤더 타이틀, LaTeX 문자열), ...] 생성"""
    use_g = (target == "g" and pkt.get("meta2") is not None)
    m1 = (pkt.get("meta2") if use_g else pkt.get("meta1")) or {}
    fallback_expr = pkt.get("g_expr") if use_g else pkt.get("f_expr", "")
    rhs = m1.get("rhs_display", fallback_expr or "")
    iv = m1.get("indep_var", "x")
    default_fn = "g" if use_g else "f"
    f_lbl = m1.get("func_label", f"{default_fn}({iv})")
    base_name = f_lbl.split("(")[0] if "(" in f_lbl else default_fn

    f_tex, d1_tex, d2_tex = "", "", ""
    if HAS_SYMPY and rhs:
        try:
            v_sym = sp.Symbol(iv, real=True)
            local_syms = {"e": sp.E, "pi": sp.pi, "ln": sp.log, "exp": sp.exp, "frac": lambda a, b: a / b, iv: v_sym}

            if {"low_expr", "high_expr", "integrand_expr", "dummy_var"}.issubset(m1.keys()):
                t_sym = sp.Symbol(m1["dummy_var"], real=True)
                loc = {**local_syms, m1["dummy_var"]: t_sym}
                low_sym = _parse_calc_expr(m1["low_expr"].replace("^", "**"), loc)
                high_sym = _parse_calc_expr(m1["high_expr"].replace("^", "**"), loc)
                body_sym = _parse_calc_expr(m1["integrand_expr"].replace("^", "**"), loc)
                expr_sym = sp.Integral(body_sym, (t_sym, low_sym, high_sym))
                diff1 = sp.simplify(
                    body_sym.subs(t_sym, high_sym) * sp.diff(high_sym, v_sym)
                    - body_sym.subs(t_sym, low_sym) * sp.diff(low_sym, v_sym)
                )
            else:
                expr_sym = _parse_calc_expr(_normalize_constants(rhs).replace("^", "**"), local_syms)
                diff1 = sp.simplify(sp.diff(expr_sym, v_sym))

            diff2 = sp.simplify(sp.diff(diff1, v_sym))
            f_tex = _sympy_to_mpl_latex(expr_sym)
            d1_tex = _sympy_to_mpl_latex(diff1)
            d2_tex = _sympy_to_mpl_latex(diff2)
        except Exception:
            pass
    if mode_id == 1:
        f1_tex = f"{base_name}'({iv}) = {d1_tex}" if d1_tex else f"{base_name}'({iv})"
        f2_tex = f"{base_name}''({iv}) = {d2_tex}" if d2_tex else f"{base_name}''({iv})"
        return [
            (f"1계 도함수 {base_name}'({iv})", f1_tex),
            (f"2계 도함수 {base_name}''({iv})", f2_tex),
        ]
    elif mode_id == 2:
        integrand = f"\\left| ({f_tex}) - L_t({iv}) \\right|" if f_tex else f"\\left| {f_lbl} - L_t({iv}) \\right|"
        return [(
            "접선-곡선 폐영역 넓이 함수 S(t)",
            f"S(t) = \\int_{{t}}^{{\\alpha(t)}} {integrand}\\, d{iv}"
        )]
    elif mode_id == 3:
        return [
            ("가로축(x) · 세로축(y) 절편", f"x_{{int}}(t) = t - \\frac{{f(t)}}{{f'(t)}}, \\quad y_{{int}}(t) = f(t) - t f'(t)"),
            ("축 직각삼각형 넓이 A(t)", r"A(t) = \frac{1}{2} \left| x_{int}(t) \cdot y_{int}(t) \right|"),
        ]
    elif mode_id == 4:
        integrand_tex = f_tex if f_tex else f_lbl
        return [
            (f"정적분 변화량 함수 G({iv})", f"G({iv}) = \\int_{{a}}^{{{iv}}} ({integrand_tex})\\, d{iv}"),
            ("미적분학의 기본정리", f"G'({iv}) = {f_lbl}"),
        ]
    elif mode_id == 5:
        fn_name = f_lbl.split("(")[0] if "(" in f_lbl else "f"
        center_sym = "a" if iv == "t" else "t"
        return [
            (
                f"{param_n}차 테일러 다항식 P_{param_n}({iv})",
                f"P_{{{param_n}}}({iv}) = \\sum_{{k=0}}^{{{param_n}}} \\frac{{{fn_name}^{{(k)}}({center_sym})}}{{k!}}({iv} - {center_sym})^k",
            ),
            (
                f"잔여 오차 R_{param_n}({iv})",
                f"R_{{{param_n}}}({iv}) = \\left| {f_lbl} - P_{{{param_n}}}({iv}) \\right|",
            ),
        ]
    elif mode_id == 6:
        return [
            ("라그랑주 평균값 정리 (MVT)", r"\exists c \in (a, t) \text{ s.t. } f'(c) = \frac{f(t) - f(a)}{t - a}"),
        ]
    elif mode_id == 7:
        return [
            ("호의 길이 s(t) vs 현의 길이", r"s(t) = \int_{a}^{t} \sqrt{1 + (f'(u))^2}\, du, \quad d = \sqrt{(t-a)^2 + (f(t)-f(a))^2}"),
        ]
    elif mode_id == 8:
        if sub_mode == "inverse":
            inv_tex = (
                f"(f^{{-1}})'(f({iv})) = \\frac{{1}}{{{d1_tex}}}"
                if d1_tex else r"(f^{-1})'(f(x)) = \frac{1}{f'(x)}"
            )
            dist_tex = (
                f"d({iv}) = \\sqrt{{2}}\\left|{iv} - ({f_tex})\\right|"
                if f_tex else f"d({iv}) = \\sqrt{{2}}\\left|{iv} - {f_lbl}\\right|"
            )
            return [
                ("역함수 도함수 공식", inv_tex),
                ("대칭점 간 거리함수 d(x)", dist_tex),
            ]
        elif sub_mode == "curvature":
            k_tex = (
                f"\\kappa({iv}) = \\frac{{\\left| {d2_tex} \\right|}}{{\\left(1 + ({d1_tex})^2\\right)^{{3/2}}}}"
                if (d1_tex and d2_tex)
                else r"\kappa(x) = \frac{|f''(x)|}{(1 + (f'(x))^2)^{3/2}}"
            )
            return [
                ("곡률 함수 κ(x)", k_tex),
                ("접촉원 곡률 반경 R(t)", r"R(t) = \frac{1}{\kappa(t)}"),
            ]
        else:
            k_tex = (
                f"\\kappa({iv}) = \\frac{{\\left| {d2_tex} \\right|}}{{\\left(1 + ({d1_tex})^2\\right)^{{3/2}}}}"
                if (d1_tex and d2_tex)
                else r"\kappa(x) = \frac{|f''(x)|}{(1 + (f'(x))^2)^{3/2}}"
            )
            return [
                ("곡률 함수 κ(x)", k_tex),
                ("대칭점 간 거리함수 d(x)", r"d(x) = \sqrt{2}|x - f(x)|"),
            ]
    return [(f"파생함수 수식 ({f_lbl})", f"{f_lbl} = {f_tex or rhs}")]

def _sympy_to_mpl_latex(expr) -> str:
        s = sp.latex(expr)
        s = s.replace(r"\left(", "(").replace(r"\right)", ")")
        s = re.sub(r"\\log\b", r"\\ln", s)
        s = re.sub(r"\\(ln|sin|cos|tan|sec|csc|cot|exp)\{\(([^{}]+)\)\}", r"\\\1(\2)", s)
        return s

class PIPFormulaPopup(QWidget):
    """PIP 클릭 시 파생함수 수식을 WYSIWYG로 나란히 보여주는 드래그 가능 플로팅 카드"""

    def __init__(self, parent, dll_handle=None):
        super().__init__(parent)
        self.dll_handle = dll_handle if dll_handle is not None else load_calctech_dll()
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._dragging = False
        self._drag_offset = QPointF()
        
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 10)
        root.setSpacing(6)

        # 상단 타이틀 바 + 닫기 버튼
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        self.lbl_title = QLabel("파생함수 WYSIWYG 수식")
        self.lbl_title.setStyleSheet("color: #e5e7eb; font-weight: bold; font-size: 11px; border: none; background: transparent;")
        top_bar.addWidget(self.lbl_title)
        top_bar.addStretch(1)

        self.btn_close = QPushButton("×")
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setStyleSheet(
            "QPushButton { background: transparent; color: #9ca3af; border: none; font-size: 14px; font-weight: bold; }"
            "QPushButton:hover { color: #ef4444; background: rgba(239,68,68,0.15); border-radius: 3px; }"
        )
        self.btn_close.clicked.connect(self.hide)
        top_bar.addWidget(self.btn_close)
        root.addLayout(top_bar)

        # 수식 위젯을 가로로 나란히 배치할 컨테이너
        self.cards_row = QHBoxLayout()
        self.cards_row.setSpacing(10)
        root.addLayout(self.cards_row)
        self.hide()

    @staticmethod
    def _measure_latex_box(latex_str: str) -> tuple[int, int]:
        """LaTeX 문자열의 실제 렌더링 폭·높이를 추정 (C의 strlen + 동적 크기 산출 역할)"""
        # 1. 분수(\frac{A}{B})는 가로로 나열되지 않고 위아래로 쌓이므로 더 긴 쪽 길이만 취함
        s = re.sub(
            r"\\frac\{([^{}]*)\}\{([^{}]*)\}",
            lambda m: m.group(1) if len(m.group(1)) >= len(m.group(2)) else m.group(2),
            latex_str,
        )
        # 2. 폭을 차지하지 않는 LaTeX 제어어·중괄호 제거 및 공백/기호 치환
        s = s.replace(r"\quad", "   ").replace(r"\,", " ")
        s = re.sub(r"\\(left|right|displaystyle|text|mathrm)", "", s)
        s = re.sub(r"\\[a-zA-Z]+", "M", s)  # \int, \alpha, \sin 등은 1~2글자 폭으로 환산
        s = re.sub(r"[{}_^]", "", s)

        visual_len = len(s.strip())
        # 글자당 약 13.5px + 좌우 여백 95px (최소 250px ~ 최대 620px)
        est_w = max(250, min(620, int(visual_len * 13.5) + 95))

        # 적분(\int)이나 분수(\frac)가 있으면 세로 높이도 여유 있게 확보
        has_tall_symbol = any(tok in latex_str for tok in (r"\int", r"\frac", r"\sum", r"\prod"))
        est_h = 165 if has_tall_symbol else 140
        return est_w, est_h

    def _sanitize_wysiwyg_latex(self, latex_str: str) -> str:
        if not latex_str:
            return ""
        s = latex_str.replace("₩", "\\")
        s = s.replace(r"\displaystyle", "")
        s = re.sub(r"\\(left|right|displaystyle|quad|,|;)", " ", s)
        s = s.replace(r"\alpha", "a").replace(r"\cdot", "*").replace(r"\times", "*")
        s = re.sub(r"\\text\{([^{}]*)\}", r"\1", s)
        while re.search(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", s):
            s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", s)
        s = re.sub(
            r"\\int_\{([^{}]+)\}\^\{([^{}]+)\}\s*([^{}]+?)\s*\\,?\s*d([a-zA-Z])",
            r"int_\1^\2(\3)d\4",
            s,
        )
        s = re.sub(r"\\sum_\{([^{}]+)\}\^\{([^{}]+)\}", r"sum_{\1}^{\2}", s)
        return re.sub(r"\s+", " ", s).strip()

    def show_formulas(self, items: list[tuple[str, str]], anchor_pos: QPointF | None = None):
        while self.cards_row.count():
            child = self.cards_row.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        # 부모 캔버스 폭을 넘지 않도록 카드당 최대 허용 폭 계산
        parent_w = self.parentWidget().width() if self.parentWidget() else 1200
        spacing = 10
        side_margin = 24
        max_per_card = max(250, (parent_w - side_margin - spacing * max(len(items) - 1, 0) - 32) // max(len(items), 1))

        colors = ["#ff9800", "#00acc1"]
        card_widths = []
        max_h = 140

        for idx, (sub_title, expr_str) in enumerate(items):
            est_w, est_h = self._measure_latex_box(expr_str)
            # 캡션(제목) 길이보다도 좁아지지 않도록 보정
            title_min_w = len(sub_title) * 11 + 40
            card_w = min(max_per_card, max(est_w, title_min_w))
            card_widths.append(card_w)
            max_h = max(max_h, est_h)

            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(3)

            cap = QLabel(sub_title)
            cap.setStyleSheet(f"color: {colors[idx % len(colors)]}; font-size: 11px; font-weight: bold; border: none; background: transparent;")
            v.addWidget(cap)
            safe_expr = self._sanitize_wysiwyg_latex(expr_str)

            editor = FormulaEditorWidget(
                self.dll_handle,
                curve_color=colors[idx % len(colors)],
                default_analysis=False,
                show_toolbar=False,
                read_only=True, )
            editor.setFixedWidth(card_w)
            editor.set_latex(safe_expr)
            for attr in ("btn_reset", "btn_vis", "btn_analysis", "btn_result"):
                if hasattr(editor, attr):
                    getattr(editor, attr).hide()

            v.addWidget(editor)
            self.cards_row.addWidget(box)

        total_w = sum(card_widths) + spacing * max(len(items) - 1, 0) + side_margin
        self.setFixedSize(total_w, max_h)

        if self.parentWidget():
            pw, ph = self.parentWidget().width(), self.parentWidget().height()
            if anchor_pos is not None:
                nx = max(12, min(pw - total_w - 12, int(anchor_pos.x())))
                ny = max(12, min(ph - max_h - 12, int(anchor_pos.y())))
            else:
                nx = max(12, (pw - total_w) // 2)
                ny = 18
            self.move(nx, ny)

        self.show()
        self.raise_()
        
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.raise_()

    def mouseMoveEvent(self, event):
        if self._dragging and self.parentWidget():
            new_pos = self.mapToParent(event.position().toPoint()) - self._drag_offset.toPoint()
            pw, ph = self.parentWidget().width(), self.parentWidget().height()
            self.move(max(8, min(pw - self.width() - 8, new_pos.x())), max(8, min(ph - self.height() - 8, new_pos.y())))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QBrush(QColor(22, 25, 32, 246)))
        p.setPen(QPen(QColor("#60a5fa"), 1.4))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 8, 8)

# region PIP 캔버스 기능 모음
class PIPModeMension:
    """파생함수 1종당 클릭·계산·PIP갱신·메인오버레이를 모두 책임지는 독립 저택"""
    mension_id: int = -1
    label: str = ""
    needs_n: bool = False
    needs_a: bool = False
    auto_1to1: bool = False

    def on_enter(self, canvas):
        pass

    def on_leave(self, canvas):
        pass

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

    def _has_discontinuity_on(self, pkt: dict, a: float, b: float) -> bool:
        """구간 [a, b] 내부에 수직 점근선(type 0)이나 특이점(Hole, type 6)이 있는지 검사"""
        lo, hi = sorted((float(a), float(b)))
        if abs(hi - lo) < 1e-9:
            return False
        for asymp in pkt.get("asymptotes", pkt.get("asymptotes_f", [])):
            if asymp.get("confirmed") and asymp.get("type") == 0 and lo < asymp["value"] < hi:
                return True
        for kp in pkt.get("keypoints", pkt.get("keypoints_f", [])):
            if kp.get("type") == 6 and lo < kp["x"] < hi:
                return True
        return False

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

    def __init__(self):
        self.branch_rank = 0       # t에서 가까운 교점 순번 (0: 최인접 교점 α1(t))
        self._cache_key = None
        self._cached_grid = None

    def _find_tangent_intersections(self, pkt, t: float) -> list[float]:
        """접선 L_t(x)와 곡선 f(x)의 또 다른 교점 α(t)들을 벡터 보간으로 추출"""
        ft = pkt["eval_fn"](t)
        dft = pkt["eval_df_fn"](t)
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return []

        xs, ys = pkt["x"], pkt["y"]
        diff = ys - (dft * (xs - t) + ft)
        valid = np.isfinite(diff[:-1]) & np.isfinite(diff[1:]) & (np.abs(diff[1:] - diff[:-1]) < 50.0)
        cross_idx = np.where(valid & ((diff[:-1] * diff[1:]) <= 0.0))[0]

        roots: list[float] = []
        for i in cross_idx:
            d1, d2 = float(diff[i]), float(diff[i + 1])
            rx = float(xs[i]) if abs(d2 - d1) < 1e-12 else float(xs[i] - d1 * (xs[i + 1] - xs[i]) / (d2 - d1))
            if abs(rx - t) > 2e-2 and all(abs(rx - r) > 2e-2 for r in roots):
                roots.append(rx)

        roots.sort(key=lambda r: abs(r - t))
        return roots

    def on_canvas_click(self, canvas, dx: float, dy: float) -> bool:
        if not canvas.pip_active:
            return False

        curve = canvas._active_curve()
        rect = canvas._plot_rect()
        sc = canvas.pkt["scale"]
        ft = curve["eval_fn"](canvas.param_t)
        dft = curve["eval_df_fn"](canvas.param_t)
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return False

        # 1) 곡선 자체를 가까이(12px 이내) 클릭했으면 기본 동작(기준점 t 이동)으로 양보
        fy_click = curve["eval_fn"](dx)
        if math.isfinite(fy_click):
            p_click = canvas._data_to_screen(dx, dy, rect, sc)
            p_curve = canvas._data_to_screen(dx, fy_click, rect, sc)
            if math.hypot(p_click.x() - p_curve.x(), p_click.y() - p_curve.y()) < 12.0:
                return False

        # 2) 곡선과 접선 사이 폐영역 내부를 클릭했는지 판정 및 교점 분기(branch_rank) 고정
        roots = self._find_tangent_intersections(curve, canvas.param_t)
        if math.isfinite(fy_click):
            tan_y = dft * (dx - canvas.param_t) + ft
            lo_y, hi_y = sorted((fy_click, tan_y))
            if lo_y <= dy <= hi_y:
                for rank, alpha in enumerate(roots):
                    lo_x, hi_x = sorted((canvas.param_t, alpha))
                    if lo_x <= dx <= hi_x:
                        canvas.selected_area_rule = "func_tan"
                        self.branch_rank = rank
                        self._cache_key = None
                        canvas._refresh_floating_pips()
                        canvas.update()
                        return True

        # 3) 접선과 좌표축이 만드는 직각삼각형 내부 클릭 판정
        if abs(dft) > 1e-6:
            x_int = canvas.param_t - ft / dft
            y_int = ft - canvas.param_t * dft
            if abs(x_int) > 1e-6 and abs(y_int) > 1e-6:
                u = dx / x_int
                v = dy / y_int
                if u >= 0.0 and v >= 0.0 and (u + v) <= 1.0:
                    canvas.selected_area_rule = "tan_axes"
                    self._cache_key = None
                    canvas._refresh_floating_pips()
                    canvas.update()
                    return True

        # 4) 접선과 교점함수 alpha(t) 생성
        roots = self._find_tangent_intersections(curve, canvas.param_t)
        if roots:
            canvas.selected_area_rule = "func_tan"
            self.branch_rank = (self.branch_rank + 1) % len(roots)
            self._cache_key = None
            canvas._refresh_floating_pips()
            canvas.update()
            return True
        
        return False

    def _calc_area_and_alpha(self, pkt, t: float, rule: str) -> tuple[float, float]:
        ft, dft = pkt["eval_fn"](t), pkt["eval_df_fn"](t)
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return float("nan"), float("nan")

        if rule == "tan_axes":
            if abs(dft) < 1e-6:
                return float("nan"), float("nan")
            area = 0.5 * abs((t - ft / dft) * (ft - t * dft))
            return (area if area < 1e4 else float("nan")), float("nan")

        roots = self._find_tangent_intersections(pkt, t)
        if len(roots) <= self.branch_rank:
            return float("nan"), float("nan")

        alpha = roots[self.branch_rank]
        lo, hi = sorted((t, alpha))
        if self._has_discontinuity_on(pkt, lo, hi):
            return float("nan"), float("nan")

        # C DLL 심프슨 1/3 정적분 결과에서 사다리꼴 넓이 차감
        l_lo = dft * (lo - t) + ft
        l_hi = dft * (hi - t) + ft
        area = abs(float(pkt["integrate_fn"](lo, hi)) - 0.5 * (l_lo + l_hi) * (hi - lo))
        return (area if area < 1e4 else float("nan")), alpha
    
    def update_pip(self, canvas, ctx: dict):
        curve = canvas._active_curve()
        sc, t = ctx["sc"], ctx["t"]
        rule = canvas.selected_area_rule
        cache_key = (id(curve), round(sc.x_min, 5), round(sc.x_max, 5), rule, self.branch_rank)

        if self._cache_key != cache_key or self._cached_grid is None:
            pad = (sc.x_max - sc.x_min) * 0.02
            t_grid = np.linspace(sc.x_min + pad, sc.x_max - pad, 140)
            s_arr = np.array([self._calc_area_and_alpha(curve, float(ti), rule)[0] for ti in t_grid])
            self._cached_grid = (t_grid, s_arr)
            self._cache_key = cache_key
        else:
            t_grid, s_arr = self._cached_grid

        curr_s, _ = self._calc_area_and_alpha(curve, t, rule)
        rule_txt = f"곡선-접선 #{self.branch_rank + 1}" if rule == "func_tan" else "접선-좌표축"
        canvas.pip_win1.title = f"PIP: 접선 영역 넓이 S(t) [{rule_txt}]"
        canvas.pip_win1.update_data(
            t_grid, s_arr, t, curr_s,
            f"S({t:.2f}) = {restore_exact_symbol(curr_s)}" if math.isfinite(curr_s) else "닫힌 영역 없음"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        curve = canvas._active_curve()
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return

        if canvas.selected_area_rule == "func_tan":
            _, alpha = self._calc_area_and_alpha(curve, t, "func_tan")
            if not math.isfinite(alpha):
                return

            # 1) 곡선과 접선 사이 닫힌 영역 폴리곤 채우기
            lo, hi = sorted((t, alpha))
            xs_poly = np.linspace(lo, hi, 140)
            poly = QPolygonF()
            for xv in xs_poly:
                yv = curve["eval_fn"](float(xv))
                if math.isfinite(yv):
                    poly.append(canvas._data_to_screen(float(xv), yv, rect, sc))
            for xv in reversed(xs_poly):
                ty = dft * (float(xv) - t) + ft
                poly.append(canvas._data_to_screen(float(xv), ty, rect, sc))

            fill = QColor("#f59e0b")
            fill.setAlpha(55)
            painter.setBrush(QBrush(fill))
            painter.setPen(QPen(QColor("#fbbf24"), 1.5))
            painter.drawPolygon(poly)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            # 2) 추적된 반대쪽 교점 α(t) 마커 및 좌표 라벨 표시
            f_alpha = curve["eval_fn"](alpha)
            if math.isfinite(f_alpha):
                p_alpha = canvas._data_to_screen(alpha, f_alpha, rect, sc)
                painter.setPen(QPen(QColor("#06b6d4"), 1.2, Qt.PenStyle.DotLine))
                painter.drawLine(p_alpha, QPointF(p_alpha.x(), rect.bottom()))

                painter.setBrush(QBrush(QColor("#06b6d4")))
                painter.setPen(QPen(QColor("#ffffff"), 1.3))
                painter.drawEllipse(p_alpha, 5.2, 5.2)

                lbl = f"교점 ({restore_exact_symbol(alpha)}, {restore_exact_symbol(f_alpha)})"
                painter.setPen(QColor("#67e8f9") if canvas.dark_mode else QColor("#0e7490"))
                painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
                painter.drawText(QPointF(p_alpha.x() + 8, p_alpha.y() - 8), lbl)

        elif canvas.selected_area_rule == "tan_axes" and abs(dft) > 1e-6:
            p_o = canvas._data_to_screen(0, 0, rect, sc)
            p_x = canvas._data_to_screen(t - ft / dft, 0, rect, sc)
            p_y = canvas._data_to_screen(0, ft - t * dft, rect, sc)
            fill = QColor("#10b981")
            fill.setAlpha(50)
            painter.setBrush(QBrush(fill))
            painter.setPen(QPen(QColor("#10b981"), 1.4))
            painter.drawPolygon(QPolygonF([p_o, p_x, p_y]))
            painter.setBrush(Qt.BrushStyle.NoBrush)

# [저택 3] 접선 절편 및 축 직각삼각형 넓이 (가로축·세로축 절편 클릭 반응 지원)
class TangentTriangleMension(PIPModeMension):
    mension_id = 3
    label = "III. 접선 절편 · 축 삼각형 넓이"

    def __init__(self):
        self.focus_target = "area"  # "area" | "x_int" | "y_int"

    def _get_intercepts(self, pkt, t: float):
        ft = pkt["eval_fn"](t)
        dft = pkt["eval_df_fn"](t)
        if not (math.isfinite(ft) and math.isfinite(dft)) or abs(dft) < 1e-6:
            return float("nan"), float("nan"), float("nan")
        x_int = t - ft / dft
        y_int = ft - t * dft
        area = 0.5 * abs(x_int * y_int)
        return x_int, y_int, (area if area < 1e4 else float("nan"))

    def on_canvas_click(self, canvas, dx: float, dy: float) -> bool:
        if not canvas.pip_active:
            return False

        curve = canvas._active_curve()
        rect = canvas._plot_rect()
        sc = canvas.pkt["scale"]

        # 1) 곡선 자체를 가까이(12px 이내) 클릭한 경우 기본 동작(접점 t 이동)으로 양보
        fy_click = curve["eval_fn"](dx)
        if math.isfinite(fy_click):
            p_click = canvas._data_to_screen(dx, dy, rect, sc)
            p_curve = canvas._data_to_screen(dx, fy_click, rect, sc)
            if math.hypot(p_click.x() - p_curve.x(), p_click.y() - p_curve.y()) < 12.0:
                return False

        x_int, y_int, _ = self._get_intercepts(curve, canvas.param_t)
        if not (math.isfinite(x_int) and math.isfinite(y_int)):
            return False

        p_click = canvas._data_to_screen(dx, dy, rect, sc)

        # 2) 가로축 절편 (x_int, 0) 근처(15px 이내) 클릭 -> x절편 추적 모드
        p_x = canvas._data_to_screen(x_int, 0.0, rect, sc)
        if math.hypot(p_click.x() - p_x.x(), p_click.y() - p_x.y()) <= 15.0:
            self.focus_target = "x_int"
            canvas._refresh_floating_pips()
            canvas.update()
            return True

        # 3) 세로축 절편 (0, y_int) 근처(15px 이내) 클릭 -> y절편 추적 모드
        p_y = canvas._data_to_screen(0.0, y_int, rect, sc)
        if math.hypot(p_click.x() - p_y.x(), p_click.y() - p_y.y()) <= 15.0:
            self.focus_target = "y_int"
            canvas._refresh_floating_pips()
            canvas.update()
            return True

        # 4) 접선과 두 축이 만드는 직각삼각형 내부 클릭 -> 삼각형 넓이 모드
        if abs(x_int) > 1e-6 and abs(y_int) > 1e-6:
            u = dx / x_int
            v = dy / y_int
            if u >= 0.0 and v >= 0.0 and (u + v) <= 1.0:
                self.focus_target = "area"
                canvas._refresh_floating_pips()
                canvas.update()
                return True

        return False

    def on_pip1_click(self, canvas):
        canvas.pip_cascade_2nd = True
        p1 = canvas.pip_win1.pos()
        canvas.pip_win2.move(max(12, p1.x() - canvas.pip_win2.width() - 12), p1.y())
        canvas.pip_win2.show()
        canvas.pip_win2.raise_()
        canvas._refresh_floating_pips()

    def update_pip(self, canvas, ctx: dict):
        x, y, dy, t, idx_t = ctx["x"], ctx["y"], ctx["dy"], ctx["t"], ctx["idx_t"]
        with np.errstate(divide="ignore", invalid="ignore"):
            x_ints = x - y / dy
            y_ints = y - x * dy
            tri_areas = 0.5 * np.abs(x_ints * y_ints)
            x_ints[np.abs(x_ints) > 200.0] = np.nan
            y_ints[np.abs(y_ints) > 200.0] = np.nan
            tri_areas[tri_areas > 500.0] = np.nan

        if self.focus_target == "x_int":
            val = float(x_ints[idx_t]) if math.isfinite(x_ints[idx_t]) else float("nan")
            canvas.pip_win1.title = "PIP 1: 가로축 절편 x_int(t) (클릭 시 절편 비교)"
            canvas.pip_win1.update_data(x, x_ints, t, val, f"x절편 = {restore_exact_symbol(val)}" if math.isfinite(val) else "없음")
        elif self.focus_target == "y_int":
            val = float(y_ints[idx_t]) if math.isfinite(y_ints[idx_t]) else float("nan")
            canvas.pip_win1.title = "PIP 1: 세로축 절편 y_int(t) (클릭 시 절편 비교)"
            canvas.pip_win1.update_data(x, y_ints, t, val, f"y절편 = {restore_exact_symbol(val)}" if math.isfinite(val) else "없음")
        else:
            val = float(tri_areas[idx_t]) if math.isfinite(tri_areas[idx_t]) else float("nan")
            canvas.pip_win1.title = "PIP 1: 축 삼각형 넓이 A(t) (클릭 시 절편 비교)"
            canvas.pip_win1.update_data(x, tri_areas, t, val, f"Area = {restore_exact_symbol(val)}" if math.isfinite(val) else "발산/없음")

        if canvas.pip_cascade_2nd and canvas.pip_win2.isVisible():
            vx = float(x_ints[idx_t]) if math.isfinite(x_ints[idx_t]) else float("nan")
            vy = float(y_ints[idx_t]) if math.isfinite(y_ints[idx_t]) else float("nan")
            canvas.pip_win2.title = "PIP 2: x절편(회색) vs y절편(보라)"
            canvas.pip_win2.update_data(
                x, x_ints, t, vx,
                f"x={restore_exact_symbol(vx)}, y={restore_exact_symbol(vy)}" if (math.isfinite(vx) and math.isfinite(vy)) else "발산",
                ys2=y_ints
            )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        curve = canvas._active_curve()
        x_int, y_int, _ = self._get_intercepts(curve, ctx["t"])
        if not (math.isfinite(x_int) and math.isfinite(y_int)):
            return

        p_o = canvas._data_to_screen(0, 0, rect, sc)
        p_x = canvas._data_to_screen(x_int, 0, rect, sc)
        p_y = canvas._data_to_screen(0, y_int, rect, sc)

        # 1) 직각삼각형 음영
        fill = QColor("#10b981")
        fill.setAlpha(55 if self.focus_target == "area" else 30)
        painter.setBrush(QBrush(fill))
        painter.setPen(QPen(QColor("#10b981"), 1.4))
        painter.drawPolygon(QPolygonF([p_o, p_x, p_y]))
        painter.setBrush(Qt.BrushStyle.NoBrush)

        # 2) 가로축(x절편) · 세로축(y절편) 인터랙티브 마커 및 라벨
        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        for tag, pt, val, is_focused, col_hex in (
            ("x절편", p_x, x_int, self.focus_target == "x_int", "#38bdf8"),
            ("y절편", p_y, y_int, self.focus_target == "y_int", "#c084fc"),
        ):
            if rect.contains(pt):
                r = 6.2 if is_focused else 4.8
                painter.setBrush(QBrush(QColor(col_hex)))
                painter.setPen(QPen(QColor("#ffffff"), 1.4 if is_focused else 1.0))
                painter.drawEllipse(pt, r, r)
                painter.setPen(QColor(col_hex))
                lbl = f"{tag}: {restore_exact_symbol(val)}"
                off = QPointF(6, -8) if tag == "y절편" else QPointF(-20, 16)
                painter.drawText(pt + off, lbl)

# [저택 4] 정적분 변화량 G(x) = ∫_a^x f(u) du
class IntegralVariationMension(PIPModeMension):
    mension_id = 4
    label = "IV. 정적분 변화량 G(x)"
    needs_a = True

    def __init__(self):
        self._cache_key = None
        self._cached_g = None
        self.has_selection = False

    def clear_history(self):
        self._cache_key = None
        self._cached_g = None
        self.has_selection = False

    def on_enter(self, canvas):
        # 진입 시 이전 기록 제거 + 깨끗한 상태로 시작
        self.clear_history()
        canvas.param_t = canvas.int_a

    def on_leave(self, canvas):
        # 나갈 때 적분 캐시 및 선택 기록 완전 삭제
        self.clear_history()

    def on_canvas_click(self, canvas, dx: float, dy: float) -> bool:
        # 사용자가 캔버스를 클릭한 시점부터 정적분 영역 활성화
        self.has_selection = True
        return False
    
    def _clamp_to_valid_domain(self, canvas, a_val: float) -> float:
        curve = canvas._active_curve()
        x_arr = curve.get("x")
        y_arr = curve.get("y")
        if x_arr is None or y_arr is None:
            return a_val
        valid_xs = x_arr[np.isfinite(y_arr)]
        if len(valid_xs) == 0:
            return a_val
        dom_lo, dom_hi = float(valid_xs[0]), float(valid_xs[-1])
        clamped = float(np.clip(a_val, dom_lo, dom_hi))
        if abs(clamped - a_val) > 1e-6:
            canvas.int_a = clamped
            canvas.spin_a.blockSignals(True)
            canvas.spin_a.setValue(clamped)
            canvas.spin_a.blockSignals(False)
        return clamped

    def update_pip(self, canvas, ctx: dict):
        if not self.has_selection:
            canvas.pip_win1.title = "PIP: 정적분 변화량 ∫_a^x f(u)du"
            canvas.pip_win1.update_data(
                np.array([]), np.array([]), float("nan"), float("nan"), "영역 미선택"
            )
            return
        
        curve = canvas._active_curve()
        x, y, sc, t = ctx["x"], ctx["y"], ctx["sc"], ctx["t"]
        a_ref = self._clamp_to_valid_domain(canvas, canvas.int_a)

        if self._has_discontinuity_on(curve, a_ref, t):
            canvas.pip_win1.title = f"PIP: 정적분 변화량 ∫_({restore_exact_symbol(a_ref)})^x f(u)du"
            canvas.pip_win1.update_data(x, np.full_like(x, np.nan), t, float("nan"), "구간 내 불연속점 존재")
            return

        valid_mask = np.isfinite(y)
        dom_lo = float(x[valid_mask][0]) if np.any(valid_mask) else sc.x_min
        dom_hi = float(x[valid_mask][-1]) if np.any(valid_mask) else sc.x_max

        cache_key = (id(curve), round(dom_lo, 5), round(dom_hi, 5), round(a_ref, 5))
        if self._cache_key != cache_key or self._cached_g is None:
            g_grid = np.linspace(dom_lo, dom_hi, 180)
            g_vals = []
            for xi in g_grid:
                if self._has_discontinuity_on(curve, a_ref, float(xi)):
                    g_vals.append(float("nan"))
                else:
                    g_vals.append(float(curve["integrate_fn"](a_ref, float(xi))))
            self._cached_g = (g_grid, np.array(g_vals, dtype=float))
            self._cache_key = cache_key
        else:
            g_grid, g_vals = self._cached_g

        t_clamped = float(np.clip(t, dom_lo, dom_hi))
        curr_g = float(curve["integrate_fn"](a_ref, t_clamped))
        canvas.pip_win1.title = f"PIP: 정적분 변화량 ∫_({restore_exact_symbol(a_ref)})^x f(u)du"
        canvas.pip_win1.update_data(
            g_grid, g_vals, t_clamped, curr_g,
            f"G({t_clamped:.2f}) = {restore_exact_symbol(curr_g)}" if math.isfinite(curr_g) else "NaN"
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        if not self.has_selection:
            return
        curve = canvas._active_curve()
        a_ref = self._clamp_to_valid_domain(canvas, canvas.int_a)
        t = ctx["t"]
        if self._has_discontinuity_on(curve, a_ref, t):
            return

        pa = canvas._data_to_screen(a_ref, 0, rect, sc)
        pt = canvas._data_to_screen(t, 0, rect, sc)

        if abs(t - a_ref) > 1e-4:
            lo, hi = sorted((a_ref, t))
            xs_s = np.linspace(lo, hi, 160)
            poly = QPolygonF([canvas._data_to_screen(lo, 0.0, rect, sc)])
            for xv in xs_s:
                yv = curve["eval_fn"](float(xv))
                if math.isfinite(yv):
                    poly.append(canvas._data_to_screen(float(xv), yv, rect, sc))
            poly.append(canvas._data_to_screen(hi, 0.0, rect, sc))

            g_val = float(curve["integrate_fn"](a_ref, t))
            if math.isfinite(g_val):
                fill = QColor("#22c55e") if g_val >= 0 else QColor("#f97316")
                fill.setAlpha(55)
                painter.setBrush(QBrush(fill))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawPolygon(poly)
                painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.setPen(QPen(QColor("#22c55e"), 1.6, Qt.PenStyle.DashDotLine))
        painter.drawLine(QPointF(pa.x(), rect.top()), QPointF(pa.x(), rect.bottom()))
        painter.setPen(QPen(QColor("#38bdf8"), 1.6, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(pt.x(), rect.top()), QPointF(pt.x(), rect.bottom()))

        painter.setFont(QFont("Malgun Gothic", 8, QFont.Weight.Bold))
        painter.setPen(QColor("#22c55e"))
        painter.drawText(QPointF(pa.x() + 5, rect.top() + 18), f"하한 a = {restore_exact_symbol(a_ref)}")
        painter.setPen(QColor("#38bdf8"))
        painter.drawText(QPointF(pt.x() + 5, rect.top() + 34), f"상한 x = {t:.2f}")
    
# [저택 5] 테일러 급수 근사 P_n(x) & 잔여 오차 |R_n(x)|
class TaylorSeriesMension(PIPModeMension):
    mension_id = 5
    label = "V. 테일러 급수 근사 P_n(x)"
    needs_n = True

    def _get_taylor_coeffs(self, pkt, a: float, degree: int, sc=None) -> list[float]:
        ft = pkt["eval_fn"](a)
        if not math.isfinite(ft):
            return []
        scale = sc if sc is not None else pkt["scale"]
        h = max((scale.x_max - scale.x_min) / 160.0, 2e-2)
        coeffs = [ft]
        for k in range(1, min(degree, 8) + 1):
            dk = sum(
                (-1.0 if j % 2 else 1.0) * math.comb(k, j) * pkt["eval_fn"](a + (k / 2.0 - j) * h)
                for j in range(k + 1)
            )
            if not math.isfinite(dk):
                break
            coeffs.append((dk / (h ** k)) / math.factorial(k))
        return coeffs

    def _eval_taylor(self, pkt, x_arr, a: float, degree: int, sc=None):
        coeffs = self._get_taylor_coeffs(pkt, a, degree, sc=sc)
        if not coeffs:
            return np.full_like(x_arr, np.nan)
        dx = x_arr - a
        out = np.zeros_like(x_arr)
        for ck in reversed(coeffs):
            out = out * dx + ck
        return out

    def update_pip(self, canvas, ctx: dict):
        curve = canvas._active_curve()
        x, y, t, sc = ctx["x"], ctx["y"], ctx["t"], ctx["sc"]
        err_arr = np.abs(y - self._eval_taylor(curve, x, t, canvas.param_n, sc=sc))
        err_arr[err_arr > 500.0] = np.nan
        canvas.pip_win1.update_data(x, err_arr, t, 0.0, f"중심 a={t:.2f}, 차수 n={canvas.param_n}")

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        curve = canvas._active_curve()
        taylor_y = self._eval_taylor(curve, ctx["x"], ctx["t"], canvas.param_n, sc=sc)
        canvas._draw_curve(painter, ctx["x"], taylor_y, rect, sc, y_span, "#06b6d4", 2.0, Qt.PenStyle.DashLine)
        
# [저택 6] 라그랑주 평균값 정리 (MVT)
class MVTMension(PIPModeMension):
    mension_id = 6
    label = "VI. 라그랑주 평균값 정리 (MVT)"
    needs_a = True

    def _find_all_mvt_c(self, x_arr, dy_arr, a: float, t: float, slope: float) -> list[float]:
        lo, hi = (a, t) if a < t else (t, a)
        mask = (x_arr > lo) & (x_arr < hi)
        sub_x = x_arr[mask]
        sub_dy = dy_arr[mask]
        if len(sub_x) < 2:
            return []

        diff = sub_dy - slope
        c_list = []
        for i in range(len(diff) - 1):
            d0, d1 = diff[i], diff[i + 1]
            if not (math.isfinite(d0) and math.isfinite(d1)):
                continue
            if d0 == 0.0:
                c_list.append(float(sub_x[i]))
            elif d0 * d1 < 0.0:
                # 선형 보간으로 정확한 교점 c 계산
                ratio = abs(d0) / (abs(d0) + abs(d1))
                c_list.append(float(sub_x[i] + ratio * (sub_x[i + 1] - sub_x[i])))
        return c_list
    
    def update_pip(self, canvas, ctx: dict):
        curve = canvas._active_curve()
        if self._has_discontinuity_on(curve, canvas.int_a, ctx["t"]):
            canvas.pip_win1.update_data(ctx["x"], np.full_like(ctx["x"], np.nan), ctx["t"], float("nan"), "구간 내 불연속점 존재")
            return

        x, dy, t, ft = ctx["x"], ctx["dy"], ctx["t"], ctx["ft"]
        a_mvt = canvas.int_a
        fa = curve["eval_fn"](a_mvt)
        if not (math.isfinite(fa) and math.isfinite(ft) and abs(t - a_mvt) > 1e-6):
            canvas.pip_win1.title = "PIP: 평균값 정리 f'(c) = 평균변화율"
            canvas.pip_win1.update_data(x, dy, t, float("nan"), "a ≠ t 구간 필요")
            return
        m_sec = (ft - fa) / (t - a_mvt)
        lo_m, hi_m = sorted((a_mvt, t))
        mask = (x >= lo_m) & (x <= hi_m) & np.isfinite(dy)
        c_val = float("nan")
        if np.any(mask):
            c_list = self._find_all_mvt_c(x, dy, a_mvt, t, m_sec)
            c_val = c_list[-1] if c_list else float("nan")  # 항상 오른쪽(t 쪽) 첫 교점으로 고정
        canvas.pip_win1.title = "PIP: 평균값 정리 f'(c) = 평균변화율"
        canvas.pip_win1.update_data(
            x, dy, c_val if math.isfinite(c_val) else t, m_sec,
            f"c ≈ {c_val:.3f}, 기울기={m_sec:.2f}" if math.isfinite(c_val) else f"기울기={m_sec:.2f}",
            ys2=np.full_like(x, m_sec)
        )

    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        curve = canvas._active_curve()
        a = canvas.int_a
        t = ctx["t"]
        if self._has_discontinuity_on(curve, a, t):
            return
        eval_fn = curve["eval_fn"]
        fa, ft = eval_fn(a), eval_fn(t)
        if not (math.isfinite(fa) and math.isfinite(ft)) or abs(t - a) < 1e-6:
            return

        slope = (ft - fa) / (t - a)
        x_arr = ctx["x"]
        x_span = max(sc.x_max - sc.x_min, 1e-12)
        y_div = max(y_span, 1e-12)

        def _to_px(px, py):
            return (
                rect.left() + (px - sc.x_min) / x_span * rect.width(),
                rect.bottom() - (py - sc.y_min) / y_div * rect.height(),
            )

        # 1. 양 끝점 (a, f(a)), (t, f(t))를 잇는 보라색 할선
        secant_y = fa + slope * (x_arr - a)
        canvas._draw_curve(painter, x_arr, secant_y, rect, sc, y_span, "#a855f7", 2.0, Qt.PenStyle.DashDotLine)

        # 2. 구간 (a, t) 내 f'(c) == slope 를 만족하는 모든 c에 평행 접선 그리기
        c_list = self._find_all_mvt_c(x_arr, ctx["dy"], a, t, slope)
        for c_val in c_list:
            fc = eval_fn(c_val)
            if not math.isfinite(fc):
                continue
            tangent_y = fc + slope * (x_arr - c_val)
            canvas._draw_curve(painter, x_arr, tangent_y, rect, sc, y_span, "#10b981", 1.8, Qt.PenStyle.DashLine)
            sx, sy = _to_px(c_val, fc)
            painter.setBrush(QColor("#10b981"))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(QPointF(sx, sy), 5.0, 5.0)

        # 3. 양 끝점 마커 (a, t 모두 드래그 가능하도록 보라색 점 표시)
        for px, py in [(a, fa), (t, ft)]:
            sx, sy = _to_px(px, py)
            painter.setBrush(QColor("#a855f7"))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(QPointF(sx, sy), 5.5, 5.5)
                            
# [저택 7] 곡선 길이 s(x) vs 현(직선 거리)
class ArcLengthMension(PIPModeMension):
    mension_id = 7
    label = "VII. 곡선 길이 s(x) vs 현"
    needs_a = True

    def update_pip(self, canvas, ctx: dict):
        curve = canvas._active_curve()
        if self._has_discontinuity_on(curve, canvas.int_a, ctx["t"]):
            canvas.pip_win1.update_data(ctx["x"], np.full_like(ctx["x"], np.nan), ctx["t"], float("nan"), "구간 내 불연속점 존재")
            return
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
        curve = canvas._active_curve()
        if self._has_discontinuity_on(curve, canvas.int_a, ctx["t"]):
            return

        draw_a = canvas.int_a
        fa = curve["eval_fn"](draw_a)
        if not math.isfinite(fa):
            valid_xs = ctx["x"][np.isfinite(ctx["y"])]
            if len(valid_xs) > 0:
                draw_a = float(valid_xs[0])
                fa = curve["eval_fn"](draw_a)

        draw_t = ctx["t"]
        ft = ctx["ft"]
        if math.isfinite(fa) and math.isfinite(ft):
            pa = canvas._data_to_screen(draw_a, fa, rect, sc)
            pt = canvas._data_to_screen(draw_t, ft, rect, sc)

            painter.setPen(QPen(QColor("#A855F7"), 2.0, Qt.PenStyle.DashLine))
            painter.drawLine(pa, pt)

            painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
            painter.setBrush(QColor("#9333EA"))
            painter.drawEllipse(pa, 5.5, 5.5)

            painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
            painter.setBrush(QColor("#C084FC"))
            canvas._draw_star_marker(painter, pt.x(), pt.y())

# [저택 8] 역함수 y=x 대칭 투영 & 곡률·접촉원
class InverseCurvatureMension(PIPModeMension):
    mension_id = 8
    label = "VIII. 역함수 투영 & 곡률 · 접촉원"
    auto_1to1 = True

    def _check_inverse_eligibility(self, pkt, sc=None):
        """
        구간 [x_min, x_max]에서 함수가 1:1 대응(단조)인지 판정하고,
        비1:1인 경우 극값(부호 반전 지점) 기준으로 단조 분기 구간 리스트를 반환합니다.
        반환: (is_1to1: bool, conflict_y: float | None, branches: list[tuple[float, float]])
        """
        sc = sc if sc is not None else pkt.get("scale")
        x_arr = pkt.get("x")
        if sc is not None:
            x_min, x_max = sc.x_min, sc.x_max
        elif x_arr is not None and len(x_arr) >= 2:
            x_min, x_max = float(x_arr[0]), float(x_arr[-1])
        else:
            x_min, x_max = -5.0, 5.0
        xs = np.linspace(x_min, x_max, 400)
        ys = np.array([pkt["eval_fn"](float(x)) for x in xs], dtype=float)

        valid = np.isfinite(ys)
        if np.sum(valid) < 4:
            return True, None, [(x_min, x_max)]

        vx = xs[valid]
        vy = ys[valid]
        dy = np.diff(vy)

        # 미세 노이즈(1e-9 이하) 제거 후 기울기 부호 추출
        signs = np.sign(dy)
        nonzero_idx = np.where(np.abs(dy) > 1e-9)[0]
        if len(nonzero_idx) == 0:
            # 상수함수: 역함수 불가
            return False, float(vy[0]), []

        # 부호가 바뀌는 지점(극값) 탐색
        turning_xs = []
        prev_s = signs[nonzero_idx[0]]
        for idx in nonzero_idx[1:]:
            s = signs[idx]
            if s != prev_s:
                turning_xs.append(float(vx[idx]))
                prev_s = s

        if not turning_xs:
            return True, None, [(x_min, x_max)]

        # 극값 기준으로 단조 분기 구간 분할
        bounds = [x_min] + turning_xs + [x_max]
        branches = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] > 1e-6]
        conflict_y = float(pkt["eval_fn"](turning_xs[0]))
        return False, conflict_y, branches
    
    def _draw_inverse_branch(self, canvas, painter: QPainter, rect: QRectF, sc: AScale, xs, ys):
        """역함수 (y, x) 투영 전용 드로어: x축(원함수 y값) 급변·점근선 횡단 시 펜 분리"""
        x_span = max(abs(sc.x_max - sc.x_min), 1.0)
        y_span = max(abs(sc.y_max - sc.y_min), 1.0)
        limit_x = max(abs(sc.x_min), abs(sc.x_max)) * 12.0
        limit_y = max(abs(sc.y_min), abs(sc.y_max)) * 12.0

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#14b8a6"), 2.0, Qt.PenStyle.SolidLine))
        path = QPainterPath()
        pen_down = False
        prev_ix, prev_iy = None, None

        for orig_x, orig_y in zip(xs, ys):
            ix, iy = float(orig_y), float(orig_x)  # y=x 대칭: (x, y) -> (y, x)
            if not (math.isfinite(ix) and math.isfinite(iy)) or abs(ix) > limit_x or abs(iy) > limit_y:
                pen_down = False
                prev_ix = prev_iy = None
                continue
            if prev_ix is not None and (abs(ix - prev_ix) > x_span * 1.2 or abs(iy - prev_iy) > y_span * 1.2):
                pen_down = False

            pt = canvas._data_to_screen(ix, iy, rect, sc)
            if not pen_down:
                path.moveTo(pt)
                pen_down = True
            else:
                path.lineTo(pt)
            prev_ix, prev_iy = ix, iy

        painter.drawPath(path)
    
    def update_pip(self, canvas, ctx: dict):
        curve = canvas._active_curve()
        sub_mode = getattr(canvas, "pip_sub_mode", "default")
        x, dy, d2y, t, dft, d2ft = ctx["x"], ctx["dy"], ctx["d2y"], ctx["t"], ctx["dft"], ctx["d2ft"]
        is_1to1, _, branches = self._check_inverse_eligibility(curve, sc=ctx["sc"])
        scope_tag = "전역 1:1" if is_1to1 else f"단조분기 {len(branches)}구간"

        if sub_mode in ("default", "inverse"):
            with np.errstate(divide="ignore", invalid="ignore"):
                inv_dy = np.where(np.abs(dy) > 1e-4, 1.0 / dy, np.nan)
            cur_inv_d = (1.0 / dft) if (math.isfinite(dft) and abs(dft) > 1e-4) else float("nan")

            y_arr, ft = ctx["y"], ctx["ft"]
            dist_arr = np.sqrt(2.0) * np.abs(x - y_arr)
            cur_dist = math.sqrt(2.0) * abs(t - ft) if math.isfinite(ft) else float("nan")

            badge_inv = f"(f⁻¹)'={cur_inv_d:.3f}" if math.isfinite(cur_inv_d) else "수직접선"
            if math.isfinite(cur_dist):
                badge_inv += f" | d={cur_dist:.3f}"

            canvas.pip_win1.title = f"PIP 1: 역함수 미분 (보라: 거리 d) [{scope_tag}]"
            canvas.pip_win1.update_data(x, inv_dy, t, cur_inv_d, badge_inv, ys2=dist_arr)

            if sub_mode == "default":
                kappa_arr = np.abs(d2y) / ((1.0 + dy ** 2) ** 1.5)
                kt = abs(d2ft) / ((1.0 + dft ** 2) ** 1.5) if (math.isfinite(dft) and math.isfinite(d2ft)) else float("nan")
                r_str = f"R={1.0/kt:.2f}" if (math.isfinite(kt) and kt > 1e-4) else "R=∞"
                p1 = canvas.pip_win1.pos()
                canvas.pip_win2.move(max(12, p1.x() - canvas.pip_win2.width() - 12), p1.y())
                canvas.pip_win2.show()
                canvas.pip_win2.raise_()
                canvas.pip_win2.title = f"PIP 2: 곡률 κ(x) & 접촉원 [{scope_tag}]"
                canvas.pip_win2.update_data(x, kappa_arr, t, kt, f"κ={kt:.3f}, {r_str}" if math.isfinite(kt) else "NaN")
            else:
                canvas.pip_win2.hide()
        elif sub_mode == "curvature":
            canvas.pip_win2.hide()
            kappa_arr = np.abs(d2y) / ((1.0 + dy ** 2) ** 1.5)
            kt = abs(d2ft) / ((1.0 + dft ** 2) ** 1.5) if (math.isfinite(dft) and math.isfinite(d2ft)) else float("nan")
            r_str = f"R={1.0/kt:.2f}" if (math.isfinite(kt) and kt > 1e-4) else "R=∞"
            canvas.pip_win1.title = f"PIP: 곡률 κ(x) & 접촉원 [{scope_tag}]"
            canvas.pip_win1.update_data(x, kappa_arr, t, kt, f"κ={kt:.3f}, {r_str}" if math.isfinite(kt) else "NaN")
    
    def render_overlay(self, canvas, painter, rect, sc, y_span, ctx):
        canvas._draw_common_tangent(painter, rect, sc, y_span, ctx)
        curve = canvas._active_curve()
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        sub_mode = getattr(canvas, "pip_sub_mode", "default")
        show_inverse = sub_mode in ("default", "inverse")
        show_curvature = sub_mode in ("default", "curvature")

        if show_inverse:
            # 1) 항등선 y = x 대칭축 렌더링
            diag_lo = min(sc.x_min, sc.y_min)
            diag_hi = max(sc.x_max, sc.y_max)
            diag = np.linspace(diag_lo, diag_hi, 60)
            canvas._draw_curve(painter, diag, diag, rect, sc, y_span, "#6b7280", 1.2, Qt.PenStyle.DashLine)

            # 2) 1:1 대응 판정 및 현재 t가 속한 단조 분기 구간만 역함수 투영
            is_1to1, conflict_y, branches = self._check_inverse_eligibility(curve, sc=sc)
            x_arr, y_arr = ctx["x"], ctx["y"]

            if is_1to1:
                self._draw_inverse_branch(canvas, painter, rect, sc, x_arr, y_arr)
            else:
                active_branch = None
                for b_lo, b_hi in branches:
                    if b_lo <= t <= b_hi:
                        active_branch = (b_lo, b_hi)
                        break
                if active_branch is None and branches:
                    active_branch = min(branches, key=lambda b: min(abs(t - b[0]), abs(t - b[1])))
                if active_branch is not None:
                    b_lo, b_hi = active_branch

                    # (A) 원함수의 비활성 분기 구간 어둡게 마스킹
                    inactive_mask = (x_arr < b_lo) | (x_arr > b_hi)
                    y_inactive = np.where(inactive_mask, y_arr, np.nan)
                    canvas._draw_curve(painter, x_arr, y_inactive, rect, sc, y_span, "#374151", 2.4, Qt.PenStyle.SolidLine)

                    # (B) 현재 활성 분기만 역함수(x <-> y) 투영
                    active_mask = ~inactive_mask
                    x_act = np.where(active_mask, x_arr, np.nan)
                    y_act = np.where(active_mask, y_arr, np.nan)
                    self._draw_inverse_branch(canvas, painter, rect, sc, x_act, y_act)
                    
            # 3) 접점 P(t, f(t)) ↔ 역함수 대칭점 P'(f(t), t) 연결선 및 마커
            if math.isfinite(ft):
                p_orig = canvas._data_to_screen(t, ft, rect, sc)
                p_inv = canvas._data_to_screen(ft, t, rect, sc)
                painter.setPen(QPen(QColor("#14b8a6"), 1.2, Qt.PenStyle.DotLine))
                painter.drawLine(p_orig, p_inv)

                if rect.contains(p_inv):
                    painter.setBrush(QBrush(QColor("#14b8a6")))
                    painter.setPen(QPen(QColor("#ffffff"), 1.2))
                    painter.drawEllipse(p_inv, 4.8, 4.8)
                    painter.setPen(QColor("#5eead4") if canvas.dark_mode else QColor("#0f766e"))
                    painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                    painter.drawText(p_inv + QPointF(7, -6), f"f⁻¹({ft:.2f})={t:.2f}")
        if show_curvature:
        # 4) 접촉원 (Osculating Circle) 및 곡률 반경 벡터 (ctx["d2ft"] 직접 사용)
            d2ft = ctx["d2ft"]
            if math.isfinite(ft) and math.isfinite(dft) and math.isfinite(d2ft) and abs(d2ft) > 1e-6:
                nf = 1.0 + dft ** 2
                R = (nf ** 1.5) / abs(d2ft)
                if R < 500.0:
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
                    painter.setBrush(QBrush(QColor("#22c55e")))
                    painter.drawEllipse(c_pt, 3.2, 3.2)

# 8대 파생함수 저택 입주 명부 (순서 = 하단 콤보박스 표시 순서)
PIP_MANSIONS: list[PIPModeMension] = [
    ChainDerivativeMension(),
    TangentAreaMension(),
    TangentTriangleMension(),
    IntegralVariationMension(),
    TaylorSeriesMension(),
    MVTMension(),
    ArcLengthMension(),
    InverseCurvatureMension(),
]
PIP_DROPDOWN_MANSIONS = [m for m in PIP_MANSIONS if m.mension_id in (1, 2, 3)]
PIP_MANSION_MAP: dict[int, PIPModeMension] = {m.mension_id: m for m in PIP_MANSIONS}
MENSION_KEYWORD_MAP: dict[str, tuple[int, str]] = {
    "deriv": (1, "default"), "diff": (1, "default"),
    "area": (2, "default"), "tangent_area": (2, "default"),
    "triangle": (3, "default"), "intercept": (3, "default"),
    "integral": (4, "default"), "def_int": (4, "default"),
    "taylor": (5, "default"), "maclaurin": (5, "default"),
    "mvt": (6, "default"), "mean": (6, "default"),
    "arc": (7, "default"), "length": (7, "default"),
    "inv": (8, "inverse"), "inverse": (8, "inverse"), "y=x": (8, "inverse"),
    "kappa": (8, "curvature"), "curv": (8, "curvature"), "κ": (8, "curvature"),
}
MENSION_POPUP_ITEMS: list[tuple[str, str]] = [
    ("taylor", "테일러 급수 근사 Pₙ(x) & 잔여 오차 (예: [taylor] 또는 [taylor:5])"),
    ("y=x", "역함수 y=x 대칭 투영 & 거리 함수 d(x)"),
    ("mvt", "라그랑주 평균값 정리 (MVT) 할선 · 평행 접선"),
    ("kappa", "곡률 κ(x) & 접촉원 (Osculating Circle)"),
]

def extract_mension_directive(raw_expr: str):
    """반환: (clean_expr, target_mid, sub_mode, custom_n)"""
    for m in re.finditer(r"\[([a-zA-Z0-9_=+\-κ()]+)(?::(\d+))?\]+", raw_expr):
        kw = m.group(1).lower().strip()
        mapped = MENSION_KEYWORD_MAP.get(kw)
        if mapped is not None:
            target_mid, sub_mode = mapped
            custom_n = int(m.group(2)) if m.group(2) else None
            clean_expr = (raw_expr[:m.start()] + raw_expr[m.end():]).strip()
            return clean_expr, target_mid, sub_mode, custom_n
    return raw_expr.strip(), None, "default", None

# endregion

class CalcTechIntegratedCanvas(QWidget):

    def __init__(self, on_point_picked=None, on_view_changed=None, on_pip_toggled=None, parent=None):
        super().__init__(parent)
        self.setMinimumSize(640, 420)
        self.setMouseTracking(True)
        
        self.on_point_picked = on_point_picked
        self.on_view_changed = on_view_changed
        self.on_pip_toggled = on_pip_toggled
        self.feature_filter = FeatureAnchorFilter(neighbor_cycles=1)
        self._visible_kps: list[dict] = []
        self._guide_items: list[dict] = []
        self._envelope_cache: dict[tuple, dict | None] = {}
        self._periodic_bounds_cache: dict[tuple[str, str], tuple[float, float, float]] = {}
        self._pocket_int_cache: dict[tuple, tuple[float, str]] = {}

        self._default_int_cache = None
        self._reanalyze_timer = QTimer(self)
        self._reanalyze_timer.setSingleShot(True)
        self._reanalyze_timer.setInterval(140)
        self._pending_view_args = None
        self._reanalyze_timer.timeout.connect(self._flush_pending_view_change)

        self.pkt = None
        self.param_t = 1.0
        self.param_n = 4
        self.int_a = -1.5
        self.int_b = 2.0
        self.int_val = 0.0
        self.is_improper_integral = False
        self.int_xs = np.array([])
        self.int_ys = np.array([])
        self.is_panned = False
        self._press_pos = None
        self.calc_mode = False
        self.calc_result = None
        self.show_extrema_eq = True   # sin/cos/tanh/atan 최대·최소값 방정식 표시 여부
        self.hover_snap_info = None
        self._pocket_int_cache.clear()
        self.pip_target = "f"
        self.show_inv_axis = False

        # 정적분 클릭 고정용 상태 변수 (월드 좌표 x 기준)
        self.integral_anchors = []             # 확정된 구간 끝점 [a, b] (최대 2개)
        self.integral_target = "f"             # 적분 대상 함수 ("f" 또는 "g")
        self.integral_hover_x = None           # 1개만 찍혔을 때 마우스를 따라다니는 임시 끝점
        self.integral_cached = None            # (수치값, 무리수 복원 문자열) 캐시

        # 플로팅 PIP 인스턴스 관리 (최대 2개: 주 PIP + 연쇄 2차 PIP)
        self.pip_win1 = DraggablePIPWidget(self, "PIP 1", on_close=self._on_pip_closed, on_inner_click=self._on_pip1_clicked)
        self.pip_win2 = DraggablePIPWidget(self, "PIP 2", on_close=self._on_pip_closed, on_inner_click=self._on_pip2_clicked)
        self.pip_win1.hide()
        self.pip_win2.hide()

        self.pip_active = False          # 직접 클릭 트리거로 PIP가 열린 상태인지
        self.pip_cascade_2nd = False     # 4번 모드에서 PIP 1 클릭 시 f''(x) 연쇄 오픈 여부
        self.selected_area_rule = "func_tan"  # 1A번 모드에서 선택된 영역 유형 ("func_tan" | "tan_axes")

        self.active_mension = PIP_MANSIONS[0]
        self.pip_mode_idx = self.active_mension.mension_id
        self.pip_custom_n = None
        self._pip_win1_positioned = False
        self.pip_formula_win = PIPFormulaPopup(self)

        self.pip_sub_mode = "default"
        self.pip_y = 0.0
        self._pip_drag_target = "t"
        
        # _sync_pip_bar()에서 참조하는 기준점 t 조절 슬라이더 (상단/하단 바에 배치)
        self.slider_t = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_t.setRange(0, 1000)
        self.slider_t.setValue(500)
        self.slider_t.setFixedWidth(160)
        self.slider_t.hide()
        self.slider_t.valueChanged.connect(self._on_pip_slider_changed)

        # 레이어 표시 토글 상태
        self.show_f = True
        self.show_g = True
        self.analyze_f = True
        self.analyze_g = False  # 보조함수는 필요 시 [분석] 버튼으로 켜도록 기본 False
        self.show_derivative = False
        self.show_asymptotes = True
        self.show_keypoints = True
        self.show_integral = False
        self.show_pip = False
        self.dark_mode = True

        # 마우스 상태
        self.hovered_pocket = None
        self.hover_pos = None
        self.is_panning = False
        self.pan_start_pos = None
        self.pan_start_range = None
        self.secant_pts = []

        self.is_panned = False                 # 새 수식 실행 직후에는 원점 기준 유지
        self.integral_anchors.clear()
        self.integral_hover_x = None
        self.integral_cached = None

        # 여백 설정
        self.margin_left = 68
        self.margin_right = 28
        self.margin_top = 46
        self.margin_bottom = 46

        self.pip_bar = QWidget(self)
        self.pip_bar.setStyleSheet(
            "QWidget { background: rgba(24, 26, 31, 235); border: 1px solid #374151; border-radius: 6px; }"
        )
        pb_lay = QHBoxLayout(self.pip_bar)
        pb_lay.setContentsMargins(10, 5, 10, 5)
        pb_lay.setSpacing(8)

        lbl_m = QLabel("PIP 모드:")
        lbl_m.setStyleSheet("color:#cbd5e1; font-size:11px; border:none; background:transparent;")
        self.combo_pip = QComboBox()
        self.combo_pip.setMinimumWidth(190)
        for m in PIP_DROPDOWN_MANSIONS:
            self.combo_pip.addItem(m.label, m.mension_id)
        self.combo_pip.setStyleSheet("color:#f3f4f6; background:#1f2937; border:1px solid #4b5563; border-radius:4px; padding:2px 6px;")

        self.lbl_n = QLabel("차수 n:")
        self.lbl_n.setStyleSheet("color:#cbd5e1; font-size:11px; border:none; background:transparent;")
        self.spin_n = QSpinBox()
        self.spin_n.setRange(1, 10)
        self.spin_n.setValue(self.param_n)
        self.spin_n.setFixedWidth(52)

        self.lbl_a = QLabel("기준점 a:")
        self.lbl_a.setStyleSheet("color:#cbd5e1; font-size:11px; border:none; background:transparent;")
        self.spin_a = QDoubleSpinBox()
        self.spin_a.setRange(-100.0, 100.0)
        self.spin_a.setSingleStep(0.25)
        self.spin_a.setValue(self.int_a)
        self.spin_a.setFixedWidth(74)

        self.lbl_t = QLabel(f"t = {self.param_t:.2f}")
        self.lbl_t.setStyleSheet("color:#60a5fa; font-size:11px; font-weight:bold; border:none; background:transparent;")

        self.btn_pip_close = QPushButton("× PIP 닫기")
        self.btn_pip_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pip_close.setStyleSheet("color:#fca5a5; background:#3f1d1d; border:1px solid #7f1d1d; border-radius:4px; padding:2px 8px; font-size:11px;")

        for w in (lbl_m, self.combo_pip, self.lbl_n, self.spin_n, self.lbl_a, self.spin_a, self.lbl_t, self.btn_pip_close):
            pb_lay.addWidget(w)

        self.pip_bar.adjustSize()
        self.pip_bar.hide()

        self.combo_pip.currentIndexChanged.connect(self._on_pip_combo_changed)
        self.spin_n.valueChanged.connect(self._on_pip_n_changed)
        self.spin_a.valueChanged.connect(self._on_pip_a_changed)
        self.btn_pip_close.clicked.connect(self.close_all_pips)

    def _flush_pending_view_change(self):
        if self._pending_view_args and self.on_view_changed:
            args = self._pending_view_args
            self._pending_view_args = None
            self.on_view_changed(*args)

    def _active_curve(self) -> dict:
        if self.pkt and "curves" in self.pkt:
            c = self.pkt["curves"].get(getattr(self, "pip_target", "f"))
            if c is not None:
                return c
            if self.pkt["curves"].get("f") is not None:
                return self.pkt["curves"]["f"]
            if self.pkt["curves"].get("g") is not None:
                return self.pkt["curves"]["g"]
        return self.pkt

    def _on_pip_slider_changed(self, value: int):
        if not self.pkt:
            return
        sc = self.pkt["scale"]
        t_val = sc.x_min + (value / 1000.0) * (sc.x_max - sc.x_min)
        self.param_t = float(t_val)
        self.lbl_t.setText(f"t = {self.param_t:.2f}")
        self._refresh_floating_pips()
        self.update()     
    
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.pip_bar.isVisible():
            self.pip_bar.adjustSize()
            self.pip_bar.move((self.width() - self.pip_bar.width()) // 2, 10)

    def _sync_pip_bar(self):
        m = self.active_mension
        # 콤보박스 동기화
        idx = self.combo_pip.findData(m.mension_id)
        if idx >= 0 and self.combo_pip.currentIndex() != idx:
            self.combo_pip.blockSignals(True)
            self.combo_pip.setCurrentIndex(idx)
            self.combo_pip.blockSignals(False)
        # 옵션 노출 여부 결정
        show_n = bool(getattr(m, "needs_n", False)) and getattr(self, "pip_custom_n", None) is None
        show_a = bool(getattr(m, "needs_a", False))
        self.lbl_n.setVisible(show_n)
        self.spin_n.setVisible(show_n)
        self.lbl_a.setVisible(show_a)
        self.spin_a.setVisible(show_a)
        self.lbl_t.setText(f"t = {self.param_t:.2f}")

        if hasattr(self, "slider_t"):
            sc = self.pkt["scale"] if self.pkt else None
            if sc is not None and sc.x_max > sc.x_min:
                ratio = (self.param_t - sc.x_min) / (sc.x_max - sc.x_min)
                self.slider_t.blockSignals(True)
                self.slider_t.setValue(int(np.clip(round(ratio * 1000.0), 0, 1000)))
                self.slider_t.blockSignals(False)
                
        self.pip_bar.adjustSize()
        self.pip_bar.move((self.width() - self.pip_bar.width()) // 2, 10)
        self.pip_bar.setVisible(self.pip_active)
        if self.pip_active:
            self.pip_bar.raise_()

    def _on_pip_combo_changed(self):
        mid = self.combo_pip.currentData()
        if mid is not None:
            self._switch_pip_mension(int(mid))

    def _on_pip_n_changed(self, val: int):
        self.param_n = int(val)
        if self.pip_active:
            self._refresh_floating_pips()
            self.update()

    def _on_pip_a_changed(self, val: float):
        self.int_a = float(val)
        if self.pip_active:
            self._refresh_floating_pips()
            self.update()

    def _switch_pip_mension(self, mension_id: int, custom_n: int | None = None):
        old_m = getattr(self, "active_mension", None)
        new_m = PIP_MANSION_MAP.get(mension_id, PIP_MANSIONS[0])
        if old_m is not None and old_m is not new_m:
            old_m.on_leave(self)
        self.active_mension = new_m
        self.pip_mode_idx = new_m.mension_id
        self.pip_custom_n = custom_n
        if custom_n is not None:
            self.param_n = int(custom_n)
            self.spin_n.blockSignals(True)
            self.spin_n.setValue(self.param_n)
            self.spin_n.blockSignals(False)
        self.pip_cascade_2nd = False
        self.pip_win2.hide()
        if hasattr(self, "pip_formula_win"):
            self.pip_formula_win.hide()

        new_m.on_enter(self)

        # 8번(역함수 & 접촉원) 진입 시 자동으로 1:1 비율 적용 요청
        if getattr(new_m, "auto_1to1", False) and self.on_pip_toggled:
            win = self.window()
            if hasattr(win, "combo_scale_target") and win.combo_scale_target.currentIndex() != 2:
                win.combo_scale_target.setCurrentIndex(2)
        self._sync_pip_bar()
        if getattr(self, "pip_active", False):
            self._refresh_floating_pips()
            self.update()

    def _build_pip_context(self) -> dict:
        sc = self.pkt["scale"]
        c = self._active_curve()
        x = c["x"]
        y = c["y"]
        dy = c["dy"]
        d2y = c["d2y"]
        idx_t = int(np.clip(round((self.param_t - sc.x_min) / max(sc.x_max - sc.x_min, 1e-9) * (len(x) - 1)), 0, len(x) - 1))
        t = float(self.param_t)
        ft = c["eval_fn"](t)
        dft = c["eval_df_fn"](t)
        d2ft = float(d2y[idx_t]) if math.isfinite(d2y[idx_t]) else float("nan")
        return {
            "sc": sc, "x": x, "y": y, "dy": dy, "d2y": d2y,
            "idx_t": idx_t, "t": t, "ft": ft, "dft": dft, "d2ft": d2ft,
            "eval_fn": c["eval_fn"], "eval_df_fn": c["eval_df_fn"], "integrate_fn": c["integrate_fn"],
            "target": getattr(self, "pip_target", "f"),
        }

    def _draw_common_tangent(self, painter: QPainter, rect: QRectF, sc: AScale, y_span: float, ctx: dict):
        t, ft, dft = ctx["t"], ctx["ft"], ctx["dft"]
        if not (math.isfinite(ft) and math.isfinite(dft)):
            return
        pt = self._data_to_screen(t, ft, rect, sc)
        tan_y = dft * (ctx["x"] - t) + ft
        self._draw_curve(painter, ctx["x"], tan_y, rect, sc, y_span, "#f59e0b", 1.8, Qt.PenStyle.DashLine)
        painter.setPen(QPen(QColor("#9ca3af"), 1.0, Qt.PenStyle.DotLine))
        painter.drawLine(pt, QPointF(pt.x(), rect.bottom()))
        painter.setBrush(QBrush(QColor("#f59e0b")))
        painter.setPen(QPen(QColor("#ffffff"), 1.4))
        painter.drawEllipse(pt, 5.5, 5.5)

    def _apply_mension_1to1(self, canvas):
        win = canvas.window()
        if hasattr(win, "combo_scale_target"):
            win.combo_scale_target.setCurrentIndex(2)

    def _on_pip1_clicked(self):
        if not self.pkt or not self.pip_active:
            return
        self.active_mension.on_pip1_click(self)

        # PIP 1 위쪽에 WYSIWYG 수식 팝업 오픈
        items = compute_pip_symbolic_formulas(
            self.pkt, self.active_mension.mension_id, self.param_t, self.param_n,
            sub_mode=getattr(self, "pip_sub_mode", "default"),
            target=getattr(self, "pip_target", "f"),
        )
        p1 = self.pip_win1.pos()
        anchor = QPointF(p1.x(), max(12, p1.y() - 165))
        self.pip_formula_win.lbl_title.setText(f"{self.active_mension.label} — WYSIWYG 수식")
        self.pip_formula_win.show_formulas(items, anchor_pos=anchor)

    def _on_pip2_clicked(self):
        if not self.pkt or not self.pip_active:
            return
        items = compute_pip_symbolic_formulas(
            self.pkt, self.active_mension.mension_id, self.param_t, self.param_n,
            sub_mode=getattr(self, "pip_sub_mode", "default"),
            target=getattr(self, "pip_target", "f"),
        )
        p2 = self.pip_win2.pos()
        anchor = QPointF(p2.x(), max(12, p2.y() - 165))
        self.pip_formula_win.lbl_title.setText(f"{self.active_mension.label} — 연쇄 WYSIWYG 수식")
        self.pip_formula_win.show_formulas(items, anchor_pos=anchor)

    def _on_pip_closed(self, sender_widget):
        if not self.pip_win1.isVisible() and not self.pip_win2.isVisible():
            self.pip_active = False
            self.pip_cascade_2nd = False
            self.pip_bar.hide()
            if hasattr(self, "pip_formula_win"):
                self.pip_formula_win.hide()
            if self.on_pip_toggled:
                self.on_pip_toggled(False)
        self.update()

    def close_all_pips(self):
        self.pip_active = False
        self.pip_cascade_2nd = False
        self.pip_sub_mode = "default"
        self.pip_win1.hide()
        self.pip_win2.hide()
        self.pip_bar.hide()
        if hasattr(self, "pip_formula_win"):
            self.pip_formula_win.hide()
        self._switch_pip_mension(1)
        if self.on_pip_toggled:
            self.on_pip_toggled(False)
        self.update()

    def _trigger_pip_at(self, dx: float, dy: float):
        if not self.pkt:
            return
        self.param_t = float(dx)
        self.pip_y = float(dy)
        self.pip_active = True
        self.pip_win1.show()
        self.pip_win1.raise_()
        if not self._pip_win1_positioned:
            self.pip_win1.move(max(12, self.width() - self.pip_win1.width() - 18), 54)
            self._pip_win1_positioned = True
        self._sync_pip_bar()
        self._refresh_floating_pips()
        self.update()
        
    def _refresh_floating_pips(self):
        if not self.pkt or not self.pip_active:
            return
        ctx = self._build_pip_context()
        self.active_mension.update_pip(self, ctx)
 
    def set_packet(self, pkt, int_a=None, int_b=None, int_val=0.0, int_xs=None, int_ys=None, is_improper=False):
        self.pkt = pkt
        self._pocket_int_cache.clear()
        self._default_int_cache = None
        if int_a is not None: self.int_a = int_a
        if int_b is not None: self.int_b = int_b
        self._visible_kps = []
        self._guide_items = []
        self.hover_snap_info = None
        if len(self._envelope_cache) > 16:
            self._envelope_cache.clear()
        self.int_val = int_val
        self.is_improper_integral = is_improper
        self.int_xs = np.array([]) if int_xs is None else np.asarray(int_xs, dtype=float)
        self.int_ys = np.array([]) if int_ys is None else np.asarray(int_ys, dtype=float)
        self.update()
        
    def set_params(self, pip_mode_idx, t, n, int_a, int_b, int_val, int_xs, int_ys):
        self.pip_mode_idx = pip_mode_idx
        self.param_t = t
        self.param_n = n
        self.int_a = int_a
        self.int_b = int_b
        self.int_val = int_val
        self.int_xs = int_xs
        self.int_ys = int_ys
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(
            self.margin_left,
            self.margin_top,
            max(self.width() - self.margin_left - self.margin_right, 100),
            max(self.height() - self.margin_top - self.margin_bottom, 100),
        )

    def _data_to_screen(self, x, y, rect: QRectF, sc: AScale) -> QPointF:
        sx = rect.left() + (x - sc.x_min) / max(sc.x_max - sc.x_min, 1e-12) * rect.width()
        sy = rect.bottom() - (y - sc.y_min) / max(sc.y_max - sc.y_min, 1e-12) * rect.height()
        return QPointF(sx, sy)

    def _screen_to_data(self, pos: QPointF, rect: QRectF, sc: AScale):
        dx = sc.x_min + (pos.x() - rect.left()) / max(rect.width(), 1.0) * (sc.x_max - sc.x_min)
        dy = sc.y_max - (pos.y() - rect.top()) / max(rect.height(), 1.0) * (sc.y_max - sc.y_min)
        return dx, dy

    def _find_nearest_integral_pocket(self, dx: float):
        if not self.pkt: return None
        sc = self.pkt["scale"]
        xs = self.pkt["x"]
        # x절편(0)과 두 함수 교점(5)을 정렬해 인접 구간 생성
        pts = sorted(
            kp["x"] for kp in self.pkt["keypoints"]
            if kp["type"] in (0, 5) and sc.x_min <= kp["x"] <= sc.x_max
        )
        # 양 끝단도 경계에 포함
        bounds = [sc.x_min] + pts + [sc.x_max]
        for i in range(len(bounds) - 1):
            a, b = bounds[i], bounds[i + 1]
            if a <= dx <= b and (b - a) > 1e-3:
                return (a, b)
        return None

    def mousePressEvent(self, event):
        if not self.pkt: return
        pos = event.position()
        rect = self._plot_rect()
        sc = self.pkt["scale"]

        # 좌클릭: 팬(화면 이동) 또는 클릭 판별 준비
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = pos
            self._pip_drag_target = "t"
            if self.pip_active and getattr(self.active_mension, "needs_a", False) and self.pkt:
                curve = self._active_curve()
                fa = curve["eval_fn"](self.int_a)
                if math.isfinite(fa):
                    x_span = max(sc.x_max - sc.x_min, 1e-12)
                    y_span = max(sc.y_max - sc.y_min, 1e-12)
                    ax_px = rect.left() + (self.int_a - sc.x_min) / x_span * rect.width()
                    ay_px = rect.bottom() - (fa - sc.y_min) / y_span * rect.height()
                    if math.hypot(pos.x() - ax_px, pos.y() - ay_px) <= 15.0:
                        self._pip_drag_target = "a"
            elif not self.pip_active:
                self.is_panning = True
                self.pan_start_pos = pos
                self.pan_start_range = (sc.x_min, sc.x_max, sc.y_min, sc.y_max)

        # 우클릭: 영역 내부(정적분) / 곡선 위(PIP 파생함수) 자동 분기
        if event.button() == Qt.MouseButton.RightButton:
            dx, dy = self._screen_to_data(pos, rect, sc)

            # 1) 정적분 구간 내부 우클릭 -> 정적분 변화량 저택(4번)
            if self.show_integral and min(self.int_a, self.int_b) <= dx <= max(self.int_a, self.int_b):
                self._switch_pip_mension(4)
                self._trigger_pip_at(self.param_t, dy)
                return

            # 2) 곡선 위(f 또는 g 중 15px 이내 더 가까운 곡선) 우클릭 -> 현재 활성 저택
            best_target, best_dist = None, 15.0
            for key, is_vis, ev_fn in (
                ("f", self.show_f, self.pkt["eval_fn"]),
                ("g", self.show_g and self.pkt.get("yg") is not None, self.pkt["eval_g_fn"]),
            ):
                if not is_vis:
                    continue
                yv = ev_fn(dx)
                if math.isfinite(yv):
                    py = self._data_to_screen(dx, yv, rect, sc).y()
                    dist = abs(pos.y() - py)
                    if dist <= best_dist:
                        best_dist = dist
                        best_target = key
            if best_target is not None:
                self.pip_target = best_target
                self._trigger_pip_at(dx, dy)
                return

    def mouseMoveEvent(self, event):
        if not self.pkt: return
        pos = event.position()
        rect = self._plot_rect()
        sc = self.pkt["scale"]

        # 0) 플로팅 PIP 활성 상태에서 좌클릭 드래그 -> 실시간 슬라이딩
        if self.pip_active and (event.buttons() & Qt.MouseButton.LeftButton):
            dx, dy = self._screen_to_data(pos, rect, sc)
            if getattr(self, "_pip_drag_target", "t") == "a":
                self.int_a = dx
                self.spin_a.blockSignals(True)
                self.spin_a.setValue(dx)
                self.spin_a.blockSignals(False)
                self._refresh_floating_pips()
                self.update()
            else:
                self._trigger_pip_at(dx, dy)
            return

        # 1) 드래그 팬(이동)
        if self.is_panning and self.pan_start_pos is not None:
            if (pos - self.pan_start_pos).manhattanLength() < 6:
                return
            dx_px = pos.x() - self.pan_start_pos.x()
            dy_px = pos.y() - self.pan_start_pos.y()
            x0, x1, y0, y1 = self.pan_start_range
            shift_x = -(dx_px / max(rect.width(), 1.0)) * (x1 - x0)
            shift_y = (dy_px / max(rect.height(), 1.0)) * (y1 - y0)
            sc.x_min, sc.x_max = x0 + shift_x, x1 + shift_x
            sc.y_min, sc.y_max = y0 + shift_y, y1 + shift_y
            self.is_panned = True
            self.update()
            return

        self.hover_pos = pos
        if rect.contains(pos):
            dx, dy = self._screen_to_data(pos, rect, sc)
            self.hovered_pocket = self._find_nearest_integral_pocket(dx)
            if self.show_integral and len(self.integral_anchors) == 1:
                self.integral_hover_x = self._snap_x_for_integral(dx, pos, rect, sc)
            else:
                self.integral_hover_x = None
            # 지오지브라 스타일 마우스 스냅 좌표 계산
            self._update_geogebra_hover_snap(pos, rect, sc)
        else:
            self.hovered_pocket = None
            self.integral_hover_x = None
            self.hover_snap_info = None
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.pkt:
            pos = event.position()
            rect = self._plot_rect()
            sc = self.pkt["scale"]
            was_click = (self._press_pos is not None and (pos - self._press_pos).manhattanLength() < 6)
            self.is_panning = False
            self._press_pos = None

            if was_click and rect.contains(pos):
                dx, dy = self._screen_to_data(pos, rect, sc)
                if self.show_integral:
                    self._handle_integral_click(dx, pos, rect, sc)
                    self.update()
                    return
                if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) or (self.show_pip and not self.show_integral):
                    if self.pip_active:
                        handled = self.active_mension.on_canvas_click(self, dx, dy)
                        if handled:
                            return
                    self._trigger_pip_at(dx, dy)
                    return
                if self.on_point_picked:
                    self.on_point_picked(dx)
            elif not was_click and self.on_view_changed:
                xs = self.pkt["x"]
                need_re = (sc.x_min < xs[0] or sc.x_max > xs[-1])
                self.on_view_changed(sc.x_min, sc.x_max, sc.y_min, sc.y_max, need_re)
            self.update()

    def wheelEvent(self, event):
        if not self.pkt or self.pip_active: return
        pos = event.position()
        rect = self._plot_rect()
        sc = self.pkt["scale"]
        if not rect.contains(pos): return

        zoom_factor = 0.82 if event.angleDelta().y() > 0 else 1.22
        mx, my = self._screen_to_data(pos, rect, sc)

        new_xmin = mx - (mx - sc.x_min) * zoom_factor
        new_xmax = mx + (sc.x_max - mx) * zoom_factor
        new_ymin = my - (my - sc.y_min) * zoom_factor
        new_ymax = my + (sc.y_max - my) * zoom_factor

        # 과도한 줌/발산 방지
        if (new_xmax - new_xmin) < 1e-3 or (new_xmax - new_xmin) > 1e5: return

        sc.x_min, sc.x_max = new_xmin, new_xmax
        sc.y_min, sc.y_max = new_ymin, new_ymax
        self.update()

        if self.on_view_changed:
            xs = self.pkt["x"]
            span_ratio = (new_xmax - new_xmin) / max(xs[-1] - xs[0], 1e-9)
            need_re = (new_xmin < xs[0] or new_xmax > xs[-1] or span_ratio < 0.45)
            if need_re:
                self._pending_view_args = (new_xmin, new_xmax, new_ymin, new_ymax, True)
                self._reanalyze_timer.start()
            else:
                self.on_view_changed(new_xmin, new_xmax, new_ymin, new_ymax, False)

    @staticmethod
    def _format_legend_label(lbl: str) -> str:
        return re.sub(r"\^\s*(?:\(-1\)|\{-1\}|-1)", "⁻¹", lbl)

    @staticmethod
    def _format_legend_expr(expr: str) -> str:
        def _pretty(s: str) -> str:
            t = s.strip()
            for _ in range(2):
                t = re.sub(r"\bfrac\(\s*([^,()]+)\s*,\s*([^,()]+)\s*\)", r"\1/\2", t)
            t = re.sub(r"\babs\(([^()]+)\)", r"|\1|", t)
            t = re.sub(r"\bpi\b", "π", t)
            t = re.sub(
                r"([a-zA-Z0-9._π/+-]+)\s*(<=?)\s*([a-zA-Z])\s*&\s*\3\s*(<=?)\s*([a-zA-Z0-9._π/+-]+)",
                r"\1 \2 \3 \4 \5",
                t, )
            t = t.replace("&", ", ")
            t = re.sub(r"\s*(<=|>=|<|>)\s*", r" \1 ", t)
            return format_clean_expr(re.sub(r"\s+", " ", t).strip())

        branches = extract_piecewise_branches(expr or "")
        if len(branches) == 1 and branches[0][1]:
            body, cond = branches[0]
            return f"{_pretty(body)} ({_pretty(cond)})"
        return _pretty(expr or "")

    @staticmethod
    def _point_to_segment_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        vx, vy = x2 - x1, y2 - y1
        denom = vx * vx + vy * vy
        if denom < 1e-12:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / denom))
        return math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))

    def _update_geogebra_hover_snap(self, pos: QPointF, rect: QRectF, sc: AScale):
        self.hover_snap_info = None
        if not self.pkt or not rect.contains(pos):
            return

        # 1순위: 화면에 표시된 특징점 (최초 호버 시 1회만 기호 복원 후 캐시)
        best_d, best_kp = 18.0, None
        for kp in self._visible_kps:
            p_kp = self._data_to_screen(kp["x"], kp["y"], rect, sc)
            d = math.hypot(pos.x() - p_kp.x(), pos.y() - p_kp.y())
            if d < best_d:
                best_d, best_kp = d, kp

        if best_kp is not None:
            lbl = best_kp["label"]
            if not lbl:
                lbl = f"({restore_exact_symbol(best_kp['x'])}, {restore_exact_symbol(best_kp['y'])})"
                best_kp["label"] = lbl
                if self.feature_filter._cache is not None:
                    self.feature_filter._cache.fixed_labels[best_kp["cache_key"]] = lbl
            self.hover_snap_info = {
                "kind": "kp", "x": best_kp["x"], "y": best_kp["y"],
                "label": f"{best_kp['name']} {lbl}", "color": best_kp["color"],
            }
            return

        # 2순위: 주함수/보조함수 곡선 위 스냅
        dx, _ = self._screen_to_data(pos, rect, sc)
        curve_candidates = []
        if self.show_f:
            curve_candidates.append((self.pkt["eval_fn"](dx), "#ff7043" if self.dark_mode else "#e65100"))
        if self.show_g and self.pkt.get("yg") is not None:
            curve_candidates.append((self.pkt["eval_g_fn"](dx), "#26c6da" if self.dark_mode else "#00838f"))

        best_cd, best_curve = 14.0, None
        for yv, col in curve_candidates:
            if math.isfinite(yv):
                py = self._data_to_screen(dx, yv, rect, sc).y()
                d = abs(pos.y() - py)
                if d < best_cd:
                    best_cd, best_curve = d, (yv, col)

        if best_curve is not None:
            yv, col = best_curve
            self.hover_snap_info = {
                "kind": "curve", "x": dx, "y": yv,
                "label": f"({restore_exact_symbol(dx)}, {restore_exact_symbol(yv)})",
                "color": col,
            }
            return

        # 3순위: 점근선 · 주기 최대/중심/최소선 · 포락선
        y_span = max(sc.y_max - sc.y_min, 1e-6)
        dx_tol = 14.0 / max(rect.width(), 1.0) * (sc.x_max - sc.x_min)
        best_gd, best_guide = 12.0, None

        for item in self._guide_items:
            kind = item["kind"]
            if kind == "vline":
                px = self._data_to_screen(item["x"], 0.0, rect, sc).x()
                d = abs(pos.x() - px)
                anchor = QPointF(px, pos.y())
            elif kind == "hline":
                py = self._data_to_screen(0.0, item["y"], rect, sc).y()
                d = abs(pos.y() - py)
                anchor = QPointF(pos.x(), py)
            else:  # curve (사선/곡선 점근선, |x| 포락선 등)
                xs, ys = item["xs"], item["ys"]
                if len(xs) < 2:
                    continue
                lo = max(0, int(np.searchsorted(xs, dx - dx_tol)) - 1)
                hi = min(len(xs) - 1, int(np.searchsorted(xs, dx + dx_tol)) + 1)
                d = float("inf")
                for i in range(lo, hi):
                    y1, y2 = float(ys[i]), float(ys[i + 1])
                    if not (math.isfinite(y1) and math.isfinite(y2)) or abs(y2 - y1) > y_span * 1.4:
                        continue
                    p1 = self._data_to_screen(float(xs[i]), y1, rect, sc)
                    p2 = self._data_to_screen(float(xs[i + 1]), y2, rect, sc)
                    d = min(d, self._point_to_segment_dist(pos.x(), pos.y(), p1.x(), p1.y(), p2.x(), p2.y()))
                anchor = pos

            if d < best_gd:
                best_gd = d
                best_guide = (anchor, item["label"], item["color"])

        if best_guide is not None:
            anchor, lbl, col = best_guide
            self.hover_snap_info = {
                "kind": "guide", "pt": anchor,
                "label": lbl, "color": col,
            }

    def _draw_geogebra_hover(self, painter: QPainter, rect: QRectF, sc: AScale):
        if not self.hover_snap_info:
            return

        info = self.hover_snap_info
        kind = info["kind"]
        lbl = info["label"]
        col = QColor(info["color"])

        if kind == "guide":
            draw_pt = info["pt"]
        else:
            draw_pt = self._data_to_screen(info["x"], info["y"], rect, sc)
            if not rect.contains(draw_pt):
                return
            r = 5.5 if kind == "kp" else 4.2
            painter.setBrush(QBrush(col))
            painter.setPen(QPen(QColor("#ffffff"), 1.5))
            painter.drawEllipse(draw_pt, r, r)

        font = QFont("Malgun Gothic", 8, QFont.Weight.Bold)
        painter.setFont(font)
        # 한글·π·√ 폭이 잘리지 않도록 fontMetrics로 실제 픽셀 폭 측정
        lw = max(painter.fontMetrics().horizontalAdvance(lbl) + 18, 68)
        lh = 22
        bx = draw_pt.x() + 12
        by = draw_pt.y() - lh - 6
        if bx + lw > rect.right() - 4:
            bx = draw_pt.x() - lw - 12
        if by < rect.top() + 4:
            by = draw_pt.y() + 12
        bx = max(rect.left() + 4, min(rect.right() - lw - 4, bx))
        by = max(rect.top() + 4, min(rect.bottom() - lh - 4, by))

        box = QRectF(bx, by, lw, lh)
        painter.setBrush(QBrush(QColor(15, 23, 42, 232) if self.dark_mode else QColor(255, 255, 255, 240)))
        painter.setPen(QPen(col, 1.2))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor("#f1f5f9") if self.dark_mode else QColor("#0f172a"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, lbl)

    def _snap_x_for_integral(self, dx: float, pos: QPointF, rect: QRectF, sc: AScale) -> float:
        """마우스 근처 14px 이내에 주요 특징점(절편·극값·변곡·교점)이 있으면 해당 x좌표에 자석 스냅"""
        if not self.pkt:
            return dx
        best_x = dx
        best_dist = 14.0
        for kp in self.pkt.get("keypoints", []):
            if not (sc.x_min <= kp["x"] <= sc.x_max):
                continue
            sx = self._data_to_screen(kp["x"], 0.0, rect, sc).x()
            dist = abs(sx - pos.x())
            if dist < best_dist:
                best_dist = dist
                best_x = float(kp["x"])
        return best_x
    def _handle_integral_click(self, dx: float, pos: QPointF, rect: QRectF, sc: AScale):
        """정적분 모드 클릭 시: 1번째=a 고정, 2번째=b 고정 및 계산, 3번째=새 구간 시작"""
        snapped_x = self._snap_x_for_integral(dx, pos, rect, sc)

        # 클릭 위치와 더 가까운 곡선(f vs g) 자동 판별
        if len(self.integral_anchors) == 0 or len(self.integral_anchors) >= 2:
            d_f = abs(self._data_to_screen(snapped_x, self.pkt["eval_fn"](snapped_x), rect, sc).y() - pos.y()) if self.show_f else 1e9
            d_g = abs(self._data_to_screen(snapped_x, self.pkt["eval_g_fn"](snapped_x), rect, sc).y() - pos.y()) if (self.show_g and self.pkt.get("yg") is not None) else 1e9
            self.integral_target = "g" if (d_g < d_f and self.pkt.get("yg") is not None) else "f"
            self.integral_anchors = [snapped_x]
            self.integral_hover_x = snapped_x
            self.integral_cached = None
        else:
            a = self.integral_anchors[0]
            b = snapped_x
            if abs(b - a) < 1e-6:
                return
            self.integral_anchors = [a, b]
            self.integral_hover_x = None
            lo, hi = (a, b) if a <= b else (b, a)
            fn_int = self.pkt["integrate_g_fn"] if self.integral_target == "g" else self.pkt["integrate_fn"]
            val = float(fn_int(lo, hi))
            sym_val = restore_exact_symbol(val) if math.isfinite(val) else "NaN"
            self.integral_cached = (val, sym_val)
            self.int_a, self.int_b, self.int_val = lo, hi, val

    def _draw_integral_area(self, painter: QPainter, rect: QRectF, sc: AScale):
        """확정된 정적분 구간 [a, b] 또는 지정 중인 미리보기 구간을 빗금 음영 + 정확값 라벨로 렌더링"""
        if not self.show_integral or not self.pkt:
            return

        if len(self.integral_anchors) == 2:
            a, b = self.integral_anchors
            is_preview = False
        elif len(self.integral_anchors) == 1 and self.integral_hover_x is not None:
            a, b = self.integral_anchors[0], self.integral_hover_x
            is_preview = True
        else:
            a, b = self.int_a, self.int_b
            is_preview = False

        if abs(b - a) < 1e-6:
            return
        lo, hi = (a, b) if a <= b else (b, a)
        ev_fn = self.pkt["eval_g_fn"] if self.integral_target == "g" else self.pkt["eval_fn"]
        fn_int = self.pkt["integrate_g_fn"] if self.integral_target == "g" else self.pkt["integrate_fn"]

        xs = np.linspace(lo, hi, 240)
        poly = QPolygonF()
        poly.append(self._data_to_screen(lo, 0.0, rect, sc))
        valid_any = False
        for xv in xs:
            yv = ev_fn(float(xv))
            if math.isfinite(yv):
                poly.append(self._data_to_screen(float(xv), yv, rect, sc))
                valid_any = True
        poly.append(self._data_to_screen(hi, 0.0, rect, sc))
        if not valid_any:
            return

        base_col = QColor("#00acc1") if self.integral_target == "g" else QColor("#f59e0b")
        fill_col = QColor(base_col)
        fill_col.setAlpha(45 if is_preview else 75)
        painter.setBrush(QBrush(fill_col))
        painter.setPen(QPen(base_col, 1.4, Qt.PenStyle.DashLine if is_preview else Qt.PenStyle.SolidLine))
        painter.drawPolygon(poly)

        # 양 끝점 수직 경계선 및 기호 좌표 표시
        for edge_x in (lo, hi):
            p0 = self._data_to_screen(edge_x, 0.0, rect, sc)
            ey = ev_fn(edge_x)
            if math.isfinite(ey):
                p1 = self._data_to_screen(edge_x, ey, rect, sc)
                painter.setPen(QPen(base_col, 1.2, Qt.PenStyle.DotLine))
                painter.drawLine(p0, p1)
            painter.setBrush(QBrush(base_col))
            painter.setPen(QPen(QColor("#ffffff"), 1.0))
            painter.drawEllipse(p0, 3.8, 3.8)

        # 정적분 결과 배지 (미리보기일 때도 실시간 표시)
        if not is_preview and self.integral_cached is not None:
            val, sym_val = self.integral_cached
        else:
            cache_key = (id(self.pkt), round(lo, 6), round(hi, 6), self.integral_target)
            if self._default_int_cache and self._default_int_cache[0] == cache_key:
                val, sym_val = self._default_int_cache[1]
            else:
                val = float(fn_int(lo, hi))
                sym_val = restore_exact_symbol(val) if math.isfinite(val) else "NaN"
                self._default_int_cache = (cache_key, (val, sym_val))

        a_lbl, b_lbl = restore_exact_symbol(lo), restore_exact_symbol(hi)
        fn_nm = "g" if self.integral_target == "g" else "f"
        text = f"∫_[{a_lbl}, {b_lbl}] {fn_nm}(x)dx = {sym_val}"
        if math.isfinite(val) and sym_val != f"{val:.6f}":
            text += f"  (≈ {val:.4f})"

        mid_pt = self._data_to_screen(0.5 * (lo + hi), 0.0, rect, sc)
        painter.setFont(QFont("Malgun Gothic", 9, QFont.Weight.Bold))
        lw = max(len(text) * 7.2 + 20, 160)
        bx = max(rect.left() + 8, min(rect.right() - lw - 8, mid_pt.x() - lw * 0.5))
        by = max(rect.top() + 10, min(rect.bottom() - 34, mid_pt.y() - 32))
        badge = QRectF(bx, by, lw, 24)
        painter.setBrush(QBrush(QColor(15, 23, 42, 230) if self.dark_mode else QColor(255, 255, 255, 240)))
        painter.setPen(QPen(base_col, 1.3))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(QColor("#fef3c7") if self.dark_mode else QColor("#78350f"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        bg = QColor("#1e2024") if self.dark_mode else QColor("#ffffff")
        painter.fillRect(self.rect(), bg)

        if not self.pkt:
            painter.setPen(QColor("#9aa0a6") if self.dark_mode else QColor("#5f6368"))
            painter.setFont(QFont("Malgun Gothic", 12))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "수식을 입력하고 [분석 실행]을 눌러주세요.")
            return

        sc = self.pkt["scale"]
        rect = self._plot_rect()
        x_arr = self.pkt.get("x")
        y_arr = self.pkt.get("y")
        if x_arr is None or y_arr is None or len(x_arr) == 0:
            return
        dy_arr = self.pkt.get("dy")
        yg_arr = self.pkt.get("yg")
        
        dyg_arr = self.pkt.get("dyg")
        # 1. 격자 및 좌표축
        self._draw_grid_and_axes(painter, rect, sc)

        painter.save()
        painter.setClipRect(rect)
        self._guide_items = []
        self._visible_kps = []

        # 2. 정적분 영역 (고정 [a, b]는 항상 유지 + 호버 시 색 변경 없이 정적분 값 배지만 표시)
        if self.show_integral:
            self._draw_integral_area(painter, rect, sc)
            if self.hovered_pocket is not None:
                self._update_and_draw_hovered_pocket(painter, rect, sc, self.hovered_pocket)

        y_span = max(sc.y_max - sc.y_min, 1e-6)

        # 3. 점근선 렌더링 (주함수/보조함수 대칭)
        if self.show_asymptotes:
            if self.show_f and self.analyze_f:
                self._draw_asymptotes(painter, rect, sc, y_span, self.pkt.get("asymptotes_f", self.pkt.get("asymptotes", [])))
            if self.show_g and self.analyze_g and yg_arr is not None:
                self._draw_asymptotes(painter, rect, sc, y_span, self.pkt.get("asymptotes_g", []), "#00897b")

        # 3-1. inv(x) 호출 시 y = x 대칭축 자동 렌더링 (PIP 8번 역함수 모드와 중복 방지)
        pip_already_draws_diag = (
            self.pip_active
            and self.active_mension.mension_id == 8
            and getattr(self, "pip_sub_mode", "default") in ("default", "inverse") )
        if self.show_inv_axis and self.show_f and self.show_g and yg_arr is not None and not pip_already_draws_diag:
            diag_lo = min(sc.x_min, sc.y_min)
            diag_hi = max(sc.x_max, sc.y_max)
            p_d1 = self._data_to_screen(diag_lo, diag_lo, rect, sc)
            p_d2 = self._data_to_screen(diag_hi, diag_hi, rect, sc)
            axis_col = "#6b7280" if self.dark_mode else "#64748b"
            painter.setPen(QPen(QColor(axis_col), 1.2, Qt.PenStyle.DashLine))
            painter.drawLine(p_d1, p_d2)

            m1 = self.pkt.get("meta1")
            x_var = m1["indep_var"] if m1 else "x"
            y_var = m1["dep_var"] if m1 else "y"
            self._guide_items.append({
                "kind": "curve",
                "xs": np.array([diag_lo, diag_hi], dtype=float),
                "ys": np.array([diag_lo, diag_hi], dtype=float),
                "label": f"대칭축: {y_var} = {x_var}",
                "color": axis_col, })
        
        # 4. 주함수와 보조함수를 완전히 동일한 루프로 렌더링
        curves_map = self.pkt.get("curves", {})
        curve_specs = [
            ("f", self.show_f, self.analyze_f, "#ff7043" if self.dark_mode else "#e65100", "#fbbf24", 2.4),
            ("g", self.show_g, self.analyze_g, "#26c6da" if self.dark_mode else "#00838f", "#67e8f9", 2.0),
        ]
        for key, is_vis, is_ana, main_col, deriv_col, stroke_w in curve_specs:
            c = curves_map.get(key)
            if not is_vis or c is None:
                continue
            eps = self.pkt.get(f"endpoints_{key}", [])
            self._draw_curve(painter, x_arr, c["y"], rect, sc, y_span, main_col, stroke_w, Qt.PenStyle.SolidLine, endpoints=eps)
            if self.show_derivative and is_ana and c.get("dy") is not None:
                self._draw_curve(painter, x_arr, c["dy"], rect, sc, y_span, deriv_col, 1.8, Qt.PenStyle.DashLine)

        # 4-1. 조건부(Piecewise/Restrict) 함수 경계점 마커 (닫힌 점 ● / 열린 점 ○)
        for key, is_vis, col_hex in (("f", self.show_f, "#ff7043"), ("g", self.show_g, "#26c6da")):
            if not is_vis:
                continue
            for ep in self.pkt.get(f"endpoints_{key}", []):
                pt = self._data_to_screen(ep["x"], ep["y"], rect, sc)
                if not rect.contains(pt):
                    continue
                edge_col = QColor(col_hex)
                if ep["closed"]:
                    painter.setBrush(QBrush(edge_col))
                    painter.setPen(QPen(QColor("#ffffff"), 1.2))
                else:
                    painter.setBrush(QBrush(QColor("#1e2024") if self.dark_mode else QColor("#ffffff")))
                    painter.setPen(QPen(edge_col, 2.0))
                painter.drawEllipse(pt, 4.5, 4.5)

        # 5. 주기 · 최댓값/최솟값(포락선) 방정식 오버레이
        if self.show_extrema_eq:
            self._draw_period_and_envelope_overlay(painter, rect, sc)

        # 6. PIP 메인 기하 오버레이 (활성 저택에 완전 위임)
        if self.pip_active and self.pkt is not None:
            ctx = self._build_pip_context()
            self.active_mension.render_overlay(self, painter, rect, sc, y_span, ctx)

        # 7. 핵심 특징점 마커 & 지능형 겹침 방지 라벨
        if self.show_keypoints:
            self._draw_keypoints(painter, rect, sc)

        # 8. 지오지브라 스타일 마우스 스냅 좌표 배지
        if self.hover_pos is not None:
            self._draw_geogebra_hover(painter, rect, sc)

        painter.restore()

        # 9. 외곽 프레임 및 상단 범례(함수식·도함수·주기·비율 잠금)
        painter.setPen(QPen(QColor("#3c4043") if self.dark_mode else QColor("#cbd5e1"), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        self._draw_legend_box(painter, rect)

    def _update_and_draw_hovered_pocket(self, painter: QPainter, rect: QRectF, sc: AScale, pocket):
        if self.hover_pos is None or self.hover_snap_info is not None:
            return
        a, b = pocket
        if abs(b - a) < 1e-6:
            return

        has_g = self.show_g and self.pkt.get("yg") is not None
        # 클릭으로 확정해 둔 [a, b]와 같은 구간이면 기존 배지와 겹치지 않게 생략
        if (
            not has_g
            and len(self.integral_anchors) == 2
            and abs(min(self.integral_anchors) - a) < 1e-3
            and abs(max(self.integral_anchors) - b) < 1e-3
        ):
            return

        dx, dy = self._screen_to_data(self.hover_pos, rect, sc)
        fy_cur = self.pkt["eval_fn"](dx)
        gy_cur = self.pkt["eval_g_fn"](dx) if has_g else 0.0
        if not (math.isfinite(fy_cur) and math.isfinite(gy_cur)):
            return
        lo_y, hi_y = sorted((fy_cur, gy_cur))
        if not (lo_y <= dy <= hi_y):
            return

        cache_key = (round(a, 6), round(b, 6), has_g)
        if cache_key not in self._pocket_int_cache:
            val_f = float(self.pkt["integrate_fn"](a, b))
            val = (val_f - float(self.pkt["integrate_g_fn"](a, b))) if has_g else val_f
            sym_val = restore_exact_symbol(val) if math.isfinite(val) else "NaN"
            self._pocket_int_cache[cache_key] = (val, sym_val)
        val, sym_val = self._pocket_int_cache[cache_key]

        iv = (self.pkt.get("meta1") or {}).get("indep_var", "x")
        a_lbl, b_lbl = restore_exact_symbol(a), restore_exact_symbol(b)
        expr_lbl = f"f({iv}) - g({iv})" if has_g else f"f({iv})"
        text = f"∫_[{a_lbl}, {b_lbl}] {expr_lbl}d{iv} = {sym_val}"
        if math.isfinite(val) and sym_val != f"{val:.6f}":
            text += f"  (≈ {val:.4f})"

        font = QFont("Malgun Gothic", 9, QFont.Weight.Bold)
        painter.setFont(font)
        lw = max(painter.fontMetrics().horizontalAdvance(text) + 22, 160)
        lh = 24
        bx = max(rect.left() + 8, min(rect.right() - lw - 8, self.hover_pos.x() + 12))
        by = max(rect.top() + 8, min(rect.bottom() - lh - 8, self.hover_pos.y() - lh - 8))
        badge = QRectF(bx, by, lw, lh)

        border_col = QColor("#00acc1") if has_g else QColor("#f59e0b")
        painter.setBrush(QBrush(QColor(15, 23, 42, 232) if self.dark_mode else QColor(255, 255, 255, 240)))
        painter.setPen(QPen(border_col, 1.3))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(QColor("#fef3c7") if self.dark_mode else QColor("#78350f"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_grid_and_axes(self, painter: QPainter, rect: QRectF, sc: AScale):
        grid_col = QColor("#2f333a") if self.dark_mode else QColor("#e5e7eb")
        axis_col = QColor("#9ca3af") if self.dark_mode else QColor("#1f2937")
        text_col = QColor("#cbd5e1") if self.dark_mode else QColor("#374151")

        # X축 눈금 (π 모드 자동 감지 적용)
        painter.setFont(QFont("Consolas", 8))
        if sc.resolved_pi_x:
            # π/2 또는 π 간격 선택
            span = sc.x_max - sc.x_min
            step = math.pi / 2.0 if span <= 4.5 * math.pi else math.pi
            start_k = math.ceil(sc.x_min / step)
            end_k = math.floor(sc.x_max / step)
            for k in range(start_k, end_k + 1):
                xv = k * step
                px = self._data_to_screen(xv, 0, rect, sc).x()
                painter.setPen(QPen(grid_col, 1.0))
                painter.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))
                painter.setPen(text_col)
                painter.drawText(QRectF(px - 28, rect.bottom() + 4, 56, 18), Qt.AlignmentFlag.AlignCenter, format_pi_tick(xv))
        else:
            x_step = max(sc.x_tick_step, 1e-4)
            start_kx = math.ceil(sc.x_min / x_step)
            end_kx = math.floor(sc.x_max / x_step)
            for k in range(start_kx, end_kx + 1):
                xv = k * x_step
                px = self._data_to_screen(xv, 0, rect, sc).x()
                painter.setPen(QPen(grid_col, 1.0))
                painter.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))
                painter.setPen(text_col)
                lbl = f"{0.0 if abs(xv) < 1e-9 else xv:.3g}"
                painter.drawText(QRectF(px - 26, rect.bottom() + 4, 52, 18), Qt.AlignmentFlag.AlignCenter, lbl)

        # Y축 눈금
        y_step = max(sc.y_tick_step, 1e-4)
        start_ky = math.ceil(sc.y_min / y_step)
        end_ky = math.floor(sc.y_max / y_step)
        for k in range(start_ky, end_ky + 1):
            yv = k * y_step
            py = self._data_to_screen(0, yv, rect, sc).y()
            painter.setPen(QPen(grid_col, 1.0))
            painter.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))
            painter.setPen(text_col)
            lbl = f"{0.0 if abs(yv) < 1e-9 else yv:.3g}"
            painter.drawText(QRectF(4, py - 9, self.margin_left - 10, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lbl)

        # 주 축선 (x=0, y=0)
        painter.setPen(QPen(axis_col, 1.6))
        if sc.y_min <= 0 <= sc.y_max:
            y0 = self._data_to_screen(0, 0, rect, sc).y()
            painter.drawLine(QPointF(rect.left(), y0), QPointF(rect.right(), y0))
        if sc.x_min <= 0 <= sc.x_max:
            x0 = self._data_to_screen(0, 0, rect, sc).x()
            painter.drawLine(QPointF(x0, rect.top()), QPointF(x0, rect.bottom()))

        # 주함수(함수 1)의 변수명을 축 끝 라벨로 동적 출력
        m1 = self.pkt.get("meta1") if self.pkt else None
        x_var = m1["indep_var"] if m1 else "x"
        y_var = m1["dep_var"] if m1 else "y"
        painter.setPen(axis_col)
        painter.setFont(QFont("Consolas", 11, QFont.Weight.Bold | QFont.Weight.Normal))
        if sc.y_min <= 0 <= sc.y_max:
            y0 = self._data_to_screen(0, 0, rect, sc).y()
            painter.drawText(QRectF(rect.right() - 20, y0 - 22, 18, 18), Qt.AlignmentFlag.AlignRight, x_var)
        if sc.x_min <= 0 <= sc.x_max:
            x0 = self._data_to_screen(0, 0, rect, sc).x()
            painter.drawText(QRectF(x0 + 6, rect.top() + 2, 18, 18), Qt.AlignmentFlag.AlignLeft, y_var)

    def _draw_curve(self, painter: QPainter, xs, ys, rect: QRectF, sc: AScale, 
    jump_span, color_hex, width, style=Qt.PenStyle.SolidLine, endpoints=None):
        path = QPainterPath()
        pen_down = False
        prev_y = None
        prev_x = None
        # 수직 점근선(type 0) x좌표 목록 수집 → 점근선 가로지를 때 펜 떼기
        disc_xs = [ep["x"] for ep in self.pkt.get("endpoints_f", [])] + [ep["x"] for ep in self.pkt.get("endpoints_g", [])]
        for a in self.pkt.get("asymptotes_f", []) + self.pkt.get("asymptotes_g", []):
            if a.get("confirmed") and a.get("type") == 0:
                disc_xs.append(float(a["value"]))

        raw_prev_x = raw_prev_y = None
        eps_list = sorted(endpoints or [], key=lambda e: e["x"])

        for x, y in zip(xs, ys):
            if not math.isfinite(y) or abs(y) > 1e6:
                if pen_down and raw_prev_x is not None and prev_y is not None:
                    for ep in eps_list:
                        if raw_prev_x < ep["x"] <= x and math.isfinite(ep["y"]) and abs(ep["y"] - prev_y) < jump_span * 1.4:
                            path.lineTo(self._data_to_screen(ep["x"], ep["y"], rect, sc))
                            break
                pen_down = False
                prev_y = prev_x = None
                raw_prev_x, raw_prev_y = x, y
                continue

            crossed_asymp = (prev_x is not None and any((prev_x <= dx <= x or x <= dx <= prev_x) for dx in disc_xs))
            if prev_y is not None and (crossed_asymp or abs(y - prev_y) > jump_span * 1.4):
                pen_down = False
            pt = self._data_to_screen(x, y, rect, sc)
            if not pen_down:
                if raw_prev_x is not None and (raw_prev_y is None or not math.isfinite(raw_prev_y)):
                    for ep in eps_list:
                        if raw_prev_x <= ep["x"] < x and math.isfinite(ep["y"]) and abs(ep["y"] - y) < jump_span * 1.4:
                            path.moveTo(self._data_to_screen(ep["x"], ep["y"], rect, sc))
                            path.lineTo(pt)
                            pen_down = True
                            break
                if not pen_down:
                    path.moveTo(pt)
                    pen_down = True
            else:
                path.lineTo(pt)
            prev_y, prev_x = y, x
            raw_prev_x, raw_prev_y = x, y
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(color_hex), width, style))
        painter.drawPath(path)

    def _draw_asymptotes(self, painter: QPainter, rect: QRectF, sc: AScale, y_span, asymp_list, color_override=None):
        m1 = self.pkt.get("meta1") if self.pkt else None
        x_var = m1["indep_var"] if m1 else "x"
        y_var = m1["dep_var"] if m1 else "y"
        type_names = {0: "수직 점근선", 1: "수평 점근선", 2: "사선 점근선", 3: "곡선 점근선"}

        for asymp in asymp_list:
            if not asymp["confirmed"]:
                continue
            a_type = asymp["type"]
            eq = asymp["equation"]
            tag = type_names.get(a_type, "점근선")

            if a_type == 0:  # 수직 점근선 x = c
                val = asymp["value"]
                if sc.x_min <= val <= sc.x_max:
                    col = color_override or "#ef4444"
                    px = self._data_to_screen(val, 0, rect, sc).x()
                    painter.setPen(QPen(QColor(col), 1.5, Qt.PenStyle.DotLine))
                    painter.drawLine(QPointF(px, rect.top()), QPointF(px, rect.bottom()))
                    self._guide_items.append({
                        "kind": "vline", "x": float(val),
                        "label": f"{tag}: {x_var} = {restore_symbolic_irrational(val)}",
                        "color": col,
                    })
            elif a_type == 1:  # 수평 점근선 y = L
                val = asymp["value"]
                if sc.y_min <= val <= sc.y_max:
                    col = color_override or "#14b8a6"
                    py = self._data_to_screen(0, val, rect, sc).y()
                    painter.setPen(QPen(QColor(col), 1.5, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))
                    self._guide_items.append({
                        "kind": "hline", "y": float(val),
                        "label": f"{tag}: {y_var} = {restore_exact_symbol(val)}",
                        "color": col,
                    })
            elif a_type in (2, 3) and asymp["curve_y"] is not None:  # 사선/곡선 점근선
                col = color_override or ("#3b82f6" if a_type == 2 else "#a855f7")
                self._draw_curve(painter, self.pkt["x"], asymp["curve_y"], rect, sc, y_span, col, 1.6, Qt.PenStyle.DashDotLine)
                eq_disp = re.sub(rf"\by\s*=", f"{y_var} =", eq)
                eq_disp = re.sub(r"\bx\b", x_var, eq_disp)
                self._guide_items.append({
                    "kind": "curve", "xs": self.pkt["x"], "ys": asymp["curve_y"],
                    "label": f"{tag}: {eq_disp}",
                    "color": col,
                })

    def _draw_period_and_envelope_overlay(self, painter: QPainter, rect: QRectF, sc: AScale):
        if not self.pkt:
            return
        x_arr = self.pkt["x"]
        y_span = max(sc.y_max - sc.y_min, 1e-6)
        m1, m2 = self.pkt.get("meta1"), self.pkt.get("meta2")

        targets = []
        if self.show_f and self.analyze_f and m1:
            targets.append(("f", m1, self.pkt["y"], self.pkt.get("period_val_f", self.pkt.get("period_val", float("nan"))), "#fbbf24"))
        if self.show_g and self.analyze_g and m2 and self.pkt.get("yg") is not None:
            targets.append(("g", m2, self.pkt["yg"], self.pkt.get("period_val_g", float("nan")), "#2dd4bf"))

        for key, meta, y_arr, p_val, accent_hex in targets:
            rhs = meta.get("rhs_display", "")
            iv = meta.get("indep_var", "x")
            dv = meta.get("dep_var", "y")
            is_periodic = math.isfinite(p_val) and p_val > 1e-6

            if is_periodic:
                # 1) 1주기 밴드 및 주기 라벨
                p_start = 0.0 if (sc.x_min <= 0.0 <= sc.x_max) else math.floor(sc.x_min / p_val) * p_val
                p_end = p_start + p_val
                pt_l = self._data_to_screen(p_start, 0.0, rect, sc)
                pt_r = self._data_to_screen(p_end, 0.0, rect, sc)
                band_col = QColor(accent_hex)
                band_col.setAlpha(20)
                painter.fillRect(QRectF(pt_l.x(), rect.top(), max(pt_r.x() - pt_l.x(), 2.0), rect.height()), band_col)
                painter.setPen(QPen(QColor(accent_hex), 1.0, Qt.PenStyle.DotLine))
                painter.drawLine(QPointF(pt_l.x(), rect.top()), QPointF(pt_l.x(), rect.bottom()))
                painter.drawLine(QPointF(pt_r.x(), rect.top()), QPointF(pt_r.x(), rect.bottom()))

                t_lbl = f"T = {restore_exact_symbol(p_val)}"
                painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                painter.setPen(QColor(accent_hex))
                painter.drawText(QRectF(pt_l.x(), rect.top() + 4, max(pt_r.x() - pt_l.x(), 64), 16), Qt.AlignmentFlag.AlignCenter, t_lbl)

                # 2) 유계 주기함수: 최초 1회 확정된 최대/중심/최소선 + 호버 등록
                fin_y = y_arr[np.isfinite(y_arr) & (np.abs(y_arr) < 1e4)]
                if len(fin_y) > 0 and not re.search(r"\b(tan|cot|sec|csc)\b", rhs):
                    cache_key = (key, rhs.strip())
                    if cache_key not in self._periodic_bounds_cache:
                        kp_key = "keypoints_f" if key == "f" else "keypoints_g"
                        kps = self.pkt.get(kp_key, self.pkt.get("keypoints", []) if key == "f" else [])
                        max_ys = [kp["y"] for kp in kps if kp["type"] == 2 and math.isfinite(kp["y"])]
                        min_ys = [kp["y"] for kp in kps if kp["type"] == 3 and math.isfinite(kp["y"])]
                        y_hi = max(max_ys) if max_ys else float(np.max(fin_y))
                        y_lo = min(min_ys) if min_ys else float(np.min(fin_y))
                        self._periodic_bounds_cache[cache_key] = (y_hi, 0.5 * (y_hi + y_lo), y_lo)

                    y_hi, y_mid, y_lo = self._periodic_bounds_cache[cache_key]
                    if (y_hi - y_lo) > 1e-4:
                        for tag, val, lcol in (
                            ("최대", y_hi, "#f43f5e"),
                            ("중심", y_mid, "#94a3b8"),
                            ("최소", y_lo, "#38bdf8"),
                        ):
                            if sc.y_min <= val <= sc.y_max:
                                py = self._data_to_screen(0.0, val, rect, sc).y()
                                painter.setPen(QPen(QColor(lcol), 1.1, Qt.PenStyle.DashLine))
                                painter.drawLine(QPointF(rect.left(), py), QPointF(rect.right(), py))
                                self._guide_items.append({
                                    "kind": "hline", "y": float(val),
                                    "label": f"{tag}: {dv} = {restore_symbolic_irrational(val, eps=1e-4)}",
                                    "color": lcol,
                                })
            else:
                # 3) 변조 삼각함수 포락선: SymPy 추출 결과를 캐시해 재사용
                env_key = (key, rhs.strip(), len(x_arr), round(float(x_arr[0]), 6), round(float(x_arr[-1]), 6))
                if env_key not in self._envelope_cache:
                    self._envelope_cache[env_key] = _extract_modulated_trig_envelope(rhs, iv, x_arr)
                env = self._envelope_cache[env_key]
                if env is None:
                    continue
                for tag, arr_k, lbl_k, col_hex in (
                    ("최대", "y_max_arr", "max_label", "#f43f5e"),
                    ("중심", "y_mid_arr", "mid_label", "#94a3b8"),
                    ("최소", "y_min_arr", "min_label", "#38bdf8"),
                ):
                    self._draw_curve(painter, x_arr, env[arr_k], rect, sc, y_span, col_hex, 1.3, Qt.PenStyle.DashDotLine)
                    self._guide_items.append({
                        "kind": "curve", "xs": x_arr, "ys": env[arr_k],
                        "label": f"{tag}: {dv} = {env[lbl_k]}",
                        "color": col_hex,
                    })

    def _draw_keypoints(self, painter: QPainter, rect: QRectF, sc: AScale):
        drawn_pts: list[tuple[float, float]] = []
        y_span = max(sc.y_max - sc.y_min, 1e-6)

        f_expr = self.pkt.get("f_expr", "") or ""
        g_expr = self.pkt.get("g_expr", "") or ""
        fkey = self.feature_filter.make_formula_key(f_expr, g_expr)
        pf = self.pkt.get("period_val_f", self.pkt.get("period_val", float("nan")))
        pg = self.pkt.get("period_val_g", float("nan"))
        period_val = pf if (math.isfinite(pf) and pf > 1e-6) else (pg if (math.isfinite(pg) and pg > 1e-6) else None)
        win_lo, win_hi = self.feature_filter.prepare_cycle_window(fkey, sc.x_min, sc.x_max, period=period_val)

        all_kps = []
        if self.show_f and self.analyze_f:
            all_kps += [(kp, "f", None) for kp in self.pkt.get("keypoints_f", self.pkt.get("keypoints", []))]
        if self.show_g and self.analyze_g:
            all_kps += [(kp, "g", "#26c6da") for kp in self.pkt.get("keypoints_g", [])]
        if self.show_f and self.show_g:
            all_kps += [(kp, "int", "#e377c2") for kp in self.pkt.get("intersections", [])]

        for kp, bucket, col_override in all_kps:
            kp_t = int(kp["type"])
            # 평소에는 restore_exact_symbol() 호출을 생략하고 호버 시 1회만 복원
            raw_lbl = kp.get("label") or ""
            preset_lbl = raw_lbl if ("√" in raw_lbl or "π" in raw_lbl) else ""
            idx_key = f"t{kp_t}_{round(kp['x'], 3)}_{round(kp['y'], 3)}"
            cache_key = f"{bucket}:{idx_key}"

            ok, fx, fy, flbl = self.feature_filter.lock_point(bucket, idx_key, kp["x"], kp["y"], preset_lbl, y_span=y_span)
            if not ok or not (win_lo <= fx <= win_hi):
                continue
            if not (sc.x_min <= fx <= sc.x_max and sc.y_min <= fy <= sc.y_max):
                continue

            pt = self._data_to_screen(fx, fy, rect, sc)
            if any(math.hypot(pt.x() - px, pt.y() - py) < 5.0 for px, py in drawn_pts):
                continue
            drawn_pts.append((pt.x(), pt.y()))

            name, col_hex, shape = KP_TYPE_STYLES.get(kp_t, ("점", "#ffffff", "circle"))
            final_col = col_override or col_hex
            col = QColor(final_col)
            painter.setPen(QPen(QColor("#ffffff") if self.dark_mode else QColor("#111827"), 1.2))
            painter.setBrush(QBrush(col if shape != "hole" else (QColor("#1e2024") if self.dark_mode else QColor("#ffffff"))))
            r = 5.0

            if shape in ("circle", "hole"):
                painter.drawEllipse(pt, r, r)
            elif shape == "square":
                painter.drawRect(QRectF(pt.x() - r, pt.y() - r, r * 2, r * 2))
            elif shape == "triangle_up":
                painter.drawPolygon(QPolygonF([QPointF(pt.x(), pt.y() - r * 1.3), QPointF(pt.x() - r, pt.y() + r), QPointF(pt.x() + r, pt.y() + r)]))
            elif shape == "triangle_down":
                painter.drawPolygon(QPolygonF([QPointF(pt.x(), pt.y() + r * 1.3), QPointF(pt.x() - r, pt.y() - r), QPointF(pt.x() + r, pt.y() - r)]))
            elif shape == "diamond":
                painter.drawPolygon(QPolygonF([QPointF(pt.x(), pt.y() - r * 1.2), QPointF(pt.x() + r, pt.y()), QPointF(pt.x(), pt.y() + r * 1.2), QPointF(pt.x() - r, pt.y())]))
            elif shape == "star":
                self._draw_star_marker(painter, pt.x(), pt.y())

            self._visible_kps.append({
                "x": fx, "y": fy, "name": name,
                "label": flbl, "cache_key": cache_key, "color": final_col,
            })


    def _draw_star_marker(self, painter: QPainter, cx, cy, r_out=7.0, r_in=3.2):
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            r = r_out if i % 2 == 0 else r_in
            pts.append(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)))
        painter.drawPolygon(QPolygonF(pts))

    def _draw_legend_box(self, painter: QPainter, rect: QRectF):
        if self.calc_mode and self.calc_result is not None:
            r = self.calc_result
            if r["kind"] == "scalar":
                txt = f"계산 결과: {r['symbolic']}  (≈ {r['numeric']:.10g})" if math.isfinite(r["numeric"]) else f"계산 결과: {r['symbolic']}"
                painter.setFont(QFont("Consolas", 10, QFont.Weight.Bold))
                painter.setPen(QColor("#fbbf24") if self.dark_mode else QColor("#b45309"))
                painter.drawText(QRectF(rect.left(), 6, rect.width(), 34), Qt.AlignmentFlag.AlignCenter, txt)
                return

        painter.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
        sc = self.pkt["scale"]
        lock_tag = " [1:1 정사각 잠금]" if sc.is_1to1_locked else ""
        parts = []

        # 주함수 f 라벨 및 도함수
        m1 = self.pkt.get("meta1")
        if self.show_f and (m1 or self.pkt.get("f_expr")):
            f_lbl = self._format_legend_label(m1["func_label"] if m1 else "f(x)")
            f_raw = m1["rhs_display"] if m1 else self.pkt["f_expr"]
            parts.append(f"{f_lbl} = {self._format_legend_expr(f_raw)}")
            if self.show_derivative and self.analyze_f and m1 and m1.get("deriv_display"):
                parts.append(f"{format_deriv_label(f_lbl)} = {m1['deriv_display']}")

        # 보조함수 g 라벨 및 도함수
        m2 = self.pkt.get("meta2")
        if self.show_g and self.pkt.get("g_expr"):
            g_lbl = self._format_legend_label(m2["func_label"] if m2 else "g(x)")
            g_raw = m2["rhs_display"] if m2 else self.pkt["g_expr"]
            parts.append(f"{g_lbl} = {self._format_legend_expr(g_raw)}")
            if self.show_derivative and self.analyze_g and m2 and m2.get("deriv_display"):
                parts.append(f"{format_deriv_label(g_lbl)} = {m2['deriv_display']}")

        # 주기 표시 (분석 활성화된 함수의 주기 표출)
        if self.show_f and self.analyze_f and self.pkt.get("period_label_f", self.pkt.get("period_label", "None")) != "None":
            parts.append(f"T₁ = {self.pkt.get('period_label_f', self.pkt.get('period_label'))}")
        if self.show_g and self.analyze_g and self.pkt.get("period_label_g", "None") != "None":
            parts.append(f"T₂ = {self.pkt.get('period_label_g')}")

        if self.calc_mode and self.calc_result and self.calc_result["kind"] == "integral":
            r = self.calc_result
            parts.append(f"∫ = {r['symbolic']} (≈ {r['numeric']:.6g})")

        header = "   |   ".join(parts) + lock_tag
        max_w = max(self.width() - 16, 120)
        for pt_size in (9, 8, 7):
            font = QFont("Consolas", pt_size, QFont.Weight.Bold)
            painter.setFont(font)
            if painter.fontMetrics().horizontalAdvance(header) <= max_w:
                break
        header = painter.fontMetrics().elidedText(header, Qt.TextElideMode.ElideRight, int(max_w))
        painter.setPen(QColor("#f3f4f6") if self.dark_mode else QColor("#111827"))
        painter.drawText(QRectF(8, 6, max_w, 34), Qt.AlignmentFlag.AlignCenter, header)
# endregion

# 5. CalcTech 메인 윈도우 UI (CalcTechMainWindow 클래스 존재)
class CalcTechMainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CalcTech — C 네이티브 엔진 × 8대 미적분·점근선 통합 워크벤치")
        self.resize(1380, 820)
        self.setMinimumSize(1100, 680)

        self.engine = CalcTechEngine()
        self.dll_handle = load_calctech_dll()
        self.current_pkt = None
        self.x_min = -5.0
        self.x_max = 6.0
        self.default_a = -2.0
        self.default_b = 2.0
        self.show_inv_axis_flag = False

        self.calc_mode = False


        self._init_ui()
        self._apply_theme(dark=True)

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_layout.addWidget(splitter)

        # 좌측 메인 캔버스 (중앙 정렬 + 수식 입력창 캔버스 상단 도킹)
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # [추가] 캔버스 상단 접이식 수식 입력 바
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(6)

        self.btn_toggle_editors = QPushButton("수식 입력 ▲")
        self.btn_toggle_editors.setCheckable(True)
        self.btn_toggle_editors.setChecked(True)
        self.btn_toggle_editors.setFixedWidth(100)
        self.btn_toggle_editors.clicked.connect(self._toggle_editors_panel)
        top_bar.addWidget(self.btn_toggle_editors)

        self.lbl_status_chip = QLabel("엔진 준비됨")
        self.lbl_status_chip.setStyleSheet("color: #9ca3af; font-size: 11px;")
        top_bar.addWidget(self.lbl_status_chip)
        top_bar.addStretch(1)

        # [신규] 상단 도구 모음 (표시/분석 토글 & 스케일 기준)
        self.chk_kp = QCheckBox("특징점")
        self.chk_kp.setChecked(True)
        self.chk_asymp = QCheckBox("점근선")
        self.chk_asymp.setChecked(True)
        self.chk_deriv = QCheckBox("도함수 f'(x)")
        self.chk_int = QCheckBox("정적분 영역")
        for chk in (self.chk_kp, self.chk_asymp, self.chk_deriv, self.chk_int):
            chk.stateChanged.connect(self._on_toggle_options)
            top_bar.addWidget(chk)

        self.combo_scale_target = QComboBox()
        self.combo_scale_target.addItems(["주함수 기준", "보조함수 기준", "1:1 정사각"])
        self.combo_scale_target.setFixedWidth(115)
        self.combo_scale_target.currentIndexChanged.connect(lambda: self.analyze_formula())
        top_bar.addWidget(self.combo_scale_target)

        self.btn_add_g = QPushButton("+ 보조함수 g(x)")
        self.btn_add_g.setCheckable(True)
        self.btn_add_g.setChecked(False)
        self.btn_add_g.clicked.connect(self._toggle_g_editor)
        top_bar.addWidget(self.btn_add_g)

        self.btn_theme = QPushButton("☀️ 라이트")
        self.btn_theme.setFixedWidth(82)
        self.btn_theme.clicked.connect(self._toggle_theme)
        top_bar.addWidget(self.btn_theme)
        left_layout.addLayout(top_bar)

        # [수정] 접고 펼 수 있는 수식 입력 컨테이너
        self.editor_container = QWidget()
        ed_lay = QVBoxLayout(self.editor_container)
        ed_lay.setContentsMargins(0, 0, 0, 0)
        ed_lay.setSpacing(4)

        self.editor1 = FormulaEditorWidget(
            self.dll_handle, curve_color="#f97316", default_analysis=True,
        )
        self.editor1.visibilityToggled.connect(lambda *_: self._on_curve_flags_changed())
        self.editor1.analysisToggled.connect(lambda *_: self._on_curve_flags_changed())

        self.editor2 = FormulaEditorWidget(
        self.dll_handle, curve_color="#38bdf8", default_analysis=False,  # 기존 색상/기본값은 유지
        )
        self.editor2.visibilityToggled.connect(lambda *_: self._on_curve_flags_changed())
        self.editor2.analysisToggled.connect(lambda *_: self._on_curve_flags_changed())
        self.editor1.set_latex("")
        self.editor2.set_latex("")
        self.editor2.hide()  # 초기에는 1개만 표시해 캔버스 극대화

        self.editor1.formulaConfirmed.connect(lambda *_: self.analyze_formula())
        self.editor2.formulaConfirmed.connect(lambda *_: self.analyze_formula())
        self.editor2.tabPressed.connect(self.editor1.setFocus)
        ed_lay.addWidget(self.editor1)
        ed_lay.addWidget(self.editor2)
        left_layout.addWidget(self.editor_container)

        # [추가] 계산기 모드 전용 워크스페이스 (평소엔 hidden)
        self.calc_workspace = QWidget()
        calc_ws_lay = QVBoxLayout(self.calc_workspace)
        calc_ws_lay.setContentsMargins(20, 20, 20, 20)
        calc_ws_lay.setSpacing(14)

        calc_header = QLabel(" CalcTech 공학 계산기 모드  (f(x)=... / g(x)=... 정의 후 위 식에서 int·sum·diff·lim·방정식 호출 가능  |  `canv` 입력 시 그래프 복귀)")
        calc_header.setStyleSheet("color: #f59e0b; font-size: 13px; font-weight: bold;")
        calc_ws_lay.addWidget(calc_header)

        self.lbl_calc_big_result = QLabel("결과 대기 중...")
        self.lbl_calc_big_result.setWordWrap(True)
        self.lbl_calc_big_result.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_calc_big_result.setMinimumHeight(90)
        self.lbl_calc_big_result.setStyleSheet(
            "background: #14171c; color: #34d399; border: 1px solid #374151; "
            "border-radius: 10px; font-size: 22px; font-weight: bold; padding: 14px;"
        )
        calc_ws_lay.addWidget(self.lbl_calc_big_result)

        self.calc_func1 = FormulaEditorWidget(self.dll_handle, curve_color="#f97316", default_analysis=False, show_toolbar=False)
        self.calc_func2 = FormulaEditorWidget(self.dll_handle, curve_color="#00acc1", default_analysis=False, show_toolbar=False)
        for cf in (self.calc_func1, self.calc_func2):
            cf.set_latex("")
            cf.formulaConfirmed.connect(lambda *_: self.analyze_formula())

        row_f1 = QHBoxLayout()
        lbl_cf1 = QLabel("함수 f:")
        lbl_cf1.setFixedWidth(56)
        lbl_cf1.setStyleSheet("color: #fb923c; font-weight: bold;")
        row_f1.addWidget(lbl_cf1)
        row_f1.addWidget(self.calc_func1, stretch=1)
        calc_ws_lay.addLayout(row_f1)

        row_f2 = QHBoxLayout()
        lbl_cf2 = QLabel("함수 g:")
        lbl_cf2.setFixedWidth(56)
        lbl_cf2.setStyleSheet("color: #22d3ee; font-weight: bold;")
        row_f2.addWidget(lbl_cf2)
        row_f2.addWidget(self.calc_func2, stretch=1)
        calc_ws_lay.addLayout(row_f2)
        calc_ws_lay.addStretch(1)

        self.calc_workspace.hide()
        left_layout.addWidget(self.calc_workspace, stretch=1)

        # Tab 키 3칸 순환 (위 식 -> 함수 f -> 함수 g -> 위 식)
        self.editor1.tabPressed.connect(
            lambda: self.calc_func1.setFocus() if self.calc_mode else (self.editor2.setFocus() if self.editor2.isVisible() else None)
        )
        self.calc_func1.tabPressed.connect(self.calc_func2.setFocus)
        self.calc_func2.tabPressed.connect(self.editor1.setFocus)

        self.calc_func1.installEventFilter(self)
        self.calc_func2.installEventFilter(self)
        self.editor1.installEventFilter(self)

        self.editor1.incompleteSlot.connect(
            lambda msg: self._show_incomplete_warning(
                self.editor1, msg, label="위 수식창" if self.calc_mode else "주함수 f"
            )
        )
        self.editor2.incompleteSlot.connect(
            lambda msg: self._show_incomplete_warning(self.editor2, msg, label="보조함수 g")
        )
        self.calc_func1.incompleteSlot.connect(
            lambda msg: self._show_incomplete_warning(self.calc_func1, msg, label="함수 f")
        )
        self.calc_func2.incompleteSlot.connect(
            lambda msg: self._show_incomplete_warning(self.calc_func2, msg, label="함수 g")
        )

        self._mension_target_widget = None
        self._mension_auto_closed = False
        self._injecting_mension = False

        self.mension_popup = QListWidget(self)
        self.mension_popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mension_popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mension_popup.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.mension_popup.setUniformItemSizes(True)
        self.mension_popup.itemClicked.connect(self._on_mension_item_clicked)
        self.mension_popup.hide()

        for child in self.editor1.findChildren(QWidget):
            child.installEventFilter(self)
        self.editor1.formulaConfirmed.connect(lambda *_: self.mension_popup.hide())

        # 그래프 캔버스
        self.canvas = CalcTechIntegratedCanvas(
            on_point_picked=self._on_canvas_point_picked,
            on_view_changed=self._on_canvas_view_changed,
            on_pip_toggled=self._on_pip_toggled,
        )
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        left_layout.addWidget(self.canvas, stretch=1)
        
        splitter.addWidget(left_panel)

        # 우측 제어 패널
        side_panel = QWidget()
        side_panel.setFixedWidth(370)
        side_layout = QVBoxLayout(side_panel)
        side_layout.setContentsMargins(6, 4, 4, 4)
        side_layout.setSpacing(8)

        # 1. 수식 입력 및 범위 제어 그룹
        grp_in = QGroupBox("1. 수식 및 탐색 구간")
        form_in = QFormLayout(grp_in)

        self.btn_analyze = QPushButton("분석 실행 (Enter)")
        self.btn_analyze.clicked.connect(lambda: self.analyze_formula())
        self.edit_xmin = QLineEdit(str(self.x_min))
        self.edit_xmax = QLineEdit(str(self.x_max))

        range_row = QHBoxLayout()
        range_row.addWidget(self.edit_xmin)
        range_row.addWidget(QLabel("~"))
        range_row.addWidget(self.edit_xmax)
        form_in.addRow("X 구간:", range_row)
        form_in.addRow(self.btn_analyze)
        side_layout.addWidget(grp_in)

        # 2. 적분 슬라이더 (상단 도킹으로 이관된 위젯은 유지하고 숨김)
        grp_layer = QGroupBox("2. 적분 구간 조절")
        lay_l = QVBoxLayout(grp_layer)
        self.slider_a = QSlider(Qt.Orientation.Horizontal)
        self.slider_a.setRange(0, 1000)
        self.slider_a.setValue(self._val_to_slider(self.default_a))
        self.slider_b = QSlider(Qt.Orientation.Horizontal)
        self.slider_b.setRange(0, 1000)
        self.slider_b.setValue(self._val_to_slider(self.default_b))
        self.slider_a.valueChanged.connect(self._on_slider_changed)
        self.slider_b.valueChanged.connect(self._on_slider_changed)
        self.lbl_a = QLabel(f"시작점 a = {self.default_a:.2f}")
        self.lbl_b = QLabel(f"끝점 b = {self.default_b:.2f}")
        lay_l.addWidget(self.lbl_a)
        lay_l.addWidget(self.slider_a)
        lay_l.addWidget(self.lbl_b)
        lay_l.addWidget(self.slider_b)
        side_layout.addWidget(grp_layer)

        # 3. 정밀 분석 리포트
        grp_rep = QGroupBox("3. 정밀 분석 리포트 (특징점 · 점근선 · 정적분)")
        lay_r = QVBoxLayout(grp_rep)
        self.txt_report = QTextEdit()
        self.txt_report.setReadOnly(True)
        self.txt_report.setFont(QFont("Consolas", 9))
        lay_r.addWidget(self.txt_report)
        side_layout.addWidget(grp_rep, stretch=1)

        # 캔버스 최대화를 위해 우측 패널은 필요 시 열 수 있도록 숨김
        side_panel.hide()
        splitter.addWidget(side_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
    
    def _is_g_enabled(self) -> bool:
        return (not self.calc_mode) and self.btn_add_g.isChecked() and (not self.editor2.isHidden())

    def _show_inv_error(self, msg: str, focus_on_error: bool = True, popup: bool = True):
        first_line = msg.splitlines()[0] if msg else "역함수를 생성할 수 없습니다."
        self.editor2.set_warning(True)
        self.lbl_status_chip.setText(first_line)
        self.lbl_status_chip.setStyleSheet("color: #fbbf24; font-size: 11px; font-weight: bold;")
        if popup:
            QMessageBox.warning(self, "역함수 생성 불가", msg)
        if focus_on_error and self.editor2.isVisible():
            self.editor2.setFocus()

    def _set_calc_display(self, text: str, level: str = "result"):
        if level == "warn":
            self.lbl_calc_big_result.setStyleSheet(
                "background: #231c10; color: #fbbf24; border: 1.5px solid #f59e0b; "
                "border-radius: 10px; font-size: 15px; font-weight: bold; padding: 14px;"
            )
        elif level == "info":
            self.lbl_calc_big_result.setStyleSheet(
                "background: #14171c; color: #9ca3af; border: 1px solid #374151; "
                "border-radius: 10px; font-size: 14px; font-weight: bold; padding: 14px;"
            )
        else:
            self.lbl_calc_big_result.setStyleSheet(
                "background: #14171c; color: #34d399; border: 1px solid #374151; "
                "border-radius: 10px; font-size: 22px; font-weight: bold; padding: 14px;"
            )
        self.lbl_calc_big_result.setText(text)

    def _show_incomplete_warning(self, editor, msg: str, label: str = "", focus_editor: bool = True):
        prefix = f"[{label}] " if label else ""
        full_msg = f"{prefix}{msg} 빈칸을 채운 뒤 다시 Enter를 눌러주세요."
        if editor is not None:
            editor.set_warning(True)
        if self.calc_mode:
            self.editor1.clear_calc_result()
            self._set_calc_display(full_msg, level="warn")
        self.lbl_status_chip.setText(full_msg)
        self.lbl_status_chip.setStyleSheet("color: #fbbf24; font-size: 11px; font-weight: bold;")
        # 에디터의 ed_state와 커서는 건드리지 않고 그대로 포커스만 유지
        if focus_editor and editor is not None and editor.isVisible():
            editor.setFocus()

    def _visible_calc_editors(self) ->  list:
        """현재 계산기 모드에서 실제로 떠 있는 입력창 목록 (표시된 위젯만 반환)"""
        editors = [self.editor1]
        for attr in ("calc_func1", "calc_func2"):
            ed = getattr(self, attr, None)
            if ed is not None and ed.isVisible():
                editors.append(ed)
        return editors

    def _handle_global_escape(self):
        if not self.calc_mode:
            return
        editors = self._visible_calc_editors()
        focused = self.focusWidget()
        current_ed = next((e for e in editors if e is focused or e.isAncestorOf(focused)), self.editor1)

        if current_ed.has_content():
            current_ed.set_warning(False)
            current_ed.set_latex("")
            current_ed.setFocus()
            return

        if all(not e.has_content() for e in editors):
            self.exit_calculator_mode()
        else:
            current_ed.set_warning(False)
            current_ed.set_latex("")

    def enter_calculator_mode(self):
        if hasattr(self, "mension_popup"): self.mension_popup.hide()
        self.calc_mode = True
        self.canvas.calc_mode = True
        self.editor2.hide()
        self.canvas.hide()
        self.calc_workspace.show()
        self.editor1.set_latex("")
        if hasattr(self, "calc_func1"):
            self.calc_func1.set_latex("")
            self.calc_func2.set_latex("")
        self.lbl_calc_big_result.setText("수식을 입력하세요 (예: lim(x, 0, sin(x)/x), x^2 - 4 = 0, int(0, oo, e^(-x), dx))")
        self.lbl_status_chip.setText("계산기 모드 (`canv` 입력 또는 빈 화면 Esc로 복귀)")
        self.editor1.setFocus()

    def exit_calculator_mode(self):
        self.calc_mode = False
        self.canvas.calc_mode = False
        self.calc_workspace.hide()
        self.canvas.show()
        if hasattr(self, "btn_add_g") and self.btn_add_g.isChecked():
            self.editor2.show()
        self.editor1.set_latex("")
        self.lbl_status_chip.setText("엔진 준비됨")
        self.editor1.setFocus()

    def _is_editor1_event(self, obj) -> bool:
        return obj is self.editor1 or (isinstance(obj, QWidget) and self.editor1.isAncestorOf(obj))

    def _hide_mension_if_unfocused(self):
        fw = self.focusWidget()
        if (fw is None or not self._is_editor1_event(fw)) and not self.mension_popup.underMouse():
            self.mension_popup.hide()

    def _show_mension_popup(self, items: list[tuple[str, str]]):
        if not items or self.calc_mode or not self.editor1.isVisible():
            self.mension_popup.hide()
            return
        self.mension_popup.clear()
        for kw, desc in items:
            it = QListWidgetItem(f"[{kw}]   {desc}")
            it.setData(Qt.ItemDataRole.UserRole, kw)
            self.mension_popup.addItem(it)
        self.mension_popup.setCurrentRow(0)

        fm = self.mension_popup.fontMetrics()
        max_text_w = max(
            fm.horizontalAdvance(self.mension_popup.item(i).text())
            for i in range(self.mension_popup.count())
        )
        popup_w = max(360, min(self.editor1.width(), max_text_w + 36))
        row_h = max(28, self.mension_popup.sizeHintForRow(0), fm.height() + 14)
        popup_h = row_h * self.mension_popup.count() + 10

        pos = self.editor1.mapTo(self, QPoint(0, self.editor1.height()))
        px = max(8, min(self.width() - popup_w - 8, pos.x() + 4))
        py = min(self.height() - popup_h - 8, pos.y() + 2)
        self.mension_popup.setGeometry(px, py, popup_w, popup_h)
        self.mension_popup.show()
        self.mension_popup.raise_()

    def _open_mension_popup_if_at_end(self):
        if self.calc_mode:
            return
        ok, expr = self.editor1.try_get_plain_expr()
        if not ok:
            return
        expr = expr.rstrip()
        if expr.endswith("[]"):
            base = expr[:-2].strip()
            self._mension_auto_closed = True
        elif expr.endswith("["):
            base = expr[:-1].strip()
            self._mension_auto_closed = False
        else:
            return
        if not base:
            return
        self._show_mension_popup(MENSION_POPUP_ITEMS)

    def _sync_mension_popup(self):
        if not self.mension_popup.isVisible():
            return
        ok, expr = self.editor1.try_get_plain_expr()
        if not ok:
            self.mension_popup.hide()
            return
        expr = expr.rstrip()
        pat = r"\[([a-zA-Z0-9_=+\-κ]*)\]$" if self._mension_auto_closed else r"\[([a-zA-Z0-9_=+\-κ]*)$"
        m = re.search(pat, expr)
        if not m:
            self.mension_popup.hide()
            return
        typed = m.group(1).lower()
        filtered = [item for item in MENSION_POPUP_ITEMS if typed in item[0].lower()]
        if not filtered:
            self.mension_popup.hide()
            return
        self._show_mension_popup(filtered)

    def _on_mension_item_clicked(self, item: QListWidgetItem):
        kw = item.data(Qt.ItemDataRole.UserRole)
        if kw:
            self._apply_mension_keyword(kw)

    def _send_key_to_editor(self, target: QWidget, key: int, text: str = ""):
        press = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text)
        release = QKeyEvent(QEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier, text)
        QApplication.sendEvent(target, press)
        QApplication.sendEvent(target, release)

    def _apply_mension_keyword(self, keyword: str):
        self.mension_popup.hide()
        target = self._mension_target_widget or self.editor1
        ok, expr = self.editor1.try_get_plain_expr()
        if not ok:
            return
        expr = expr.rstrip()

        pat = r"\[([a-zA-Z0-9_=+\-κ]*)\]$" if self._mension_auto_closed else r"\[([a-zA-Z0-9_=+\-κ]*)$"
        m = re.search(pat, expr)
        typed = m.group(1) if m else ""

        target.setFocus()
        self._injecting_mension = True
        try:
            for _ in range(len(typed)):
                self._send_key_to_editor(target, Qt.Key.Key_Backspace)

            for ch in keyword:
                k_code = Qt.Key.Key_Equal if ch == "=" else getattr(Qt.Key, f"Key_{ch.upper()}", 0)
                self._send_key_to_editor(target, k_code, ch)

            if not self._mension_auto_closed:
                self._send_key_to_editor(target, Qt.Key.Key_BracketRight, "]")
            else:
                self._send_key_to_editor(target, Qt.Key.Key_Right)
        finally:
            self._injecting_mension = False

    def eventFilter(self, obj, event):
        if self._injecting_mension:
            return super().eventFilter(obj, event)

        if event.type() == QEvent.Type.KeyPress:
            key = event.key()

            # 1) 멘션 팝업이 열려 있을 때 키보드 선택/닫기/실시간 필터링
            if self.mension_popup.isVisible() and self._is_editor1_event(obj):
                if key == Qt.Key.Key_Down:
                    self.mension_popup.setCurrentRow((self.mension_popup.currentRow() + 1) % self.mension_popup.count())
                    return True
                if key == Qt.Key.Key_Up:
                    self.mension_popup.setCurrentRow((self.mension_popup.currentRow() - 1) % self.mension_popup.count())
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                    cur_item = self.mension_popup.currentItem()
                    if cur_item is not None:
                        self._apply_mension_keyword(cur_item.data(Qt.ItemDataRole.UserRole))
                    return True
                if key == Qt.Key.Key_Escape:
                    self.mension_popup.hide()
                    return True
                QTimer.singleShot(0, self._sync_mension_popup)
                return False

            # 2) 그래프 모드에서 editor1 맨 끝에 '[' 입력 시 멘션 팝업 열기
            if (
                not self.calc_mode
                and self._is_editor1_event(obj)
                and (key == Qt.Key.Key_BracketLeft or event.text() == "[")
                and not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
            ):
                self._mension_target_widget = obj
                QTimer.singleShot(0, self._open_mension_popup_if_at_end)
                return False

            # 3) 기존 계산기 모드 Esc 동작 유지
            if key == Qt.Key.Key_Escape and self.calc_mode:
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    self.exit_calculator_mode()
                else:
                    self._handle_global_escape()
                return True

        elif event.type() == QEvent.Type.FocusOut and self.mension_popup.isVisible() and self._is_editor1_event(obj):
            QTimer.singleShot(0, self._hide_mension_if_unfocused)

        return super().eventFilter(obj, event)

    def _val_to_slider(self, val):
        return int(np.clip((val - self.x_min) / max(self.x_max - self.x_min, 1e-6) * 1000, 0, 1000))

    def _slider_to_x(self, sval):
        return self.x_min + (sval / 1000.0) * (self.x_max - self.x_min)
        
    def _strip_mension_directives(self, expr: str) -> str:
        """수식 내 저택 예약어 태그([inv], [taylor:5] 등)만 깔끔히 제거"""
        cleaned = expr
        while True:
            next_expr, target_mid, _, _ = extract_mension_directive(cleaned)
            if target_mid is None:
                break
            cleaned = next_expr
        return cleaned

    def _on_pip_toggled(self, is_active: bool):
        if not is_active:
            self.editor1.remove_mension_brackets(MENSION_KEYWORD_MAP)
            self.lbl_status_chip.setText("그래프 탐색 모드")
            if self.combo_scale_target.currentIndex() == 2:
                self.combo_scale_target.blockSignals(True)
                self.combo_scale_target.setCurrentIndex(0)
                self.combo_scale_target.blockSignals(False)
                self.analyze_formula(allow_mension=False)

    def _toggle_editors_panel(self, checked: bool):
        self.editor_container.setVisible(checked)
        self.btn_toggle_editors.setText("수식 입력 ▲" if checked else "수식 입력 ▼")

    def _toggle_g_editor(self, checked: bool):
        self.editor2.setVisible(checked)
        self.btn_add_g.setText("− 보조함수 닫기" if checked else "+ 보조함수 g(x)")
        if not checked:
            self.editor2.reset_editor()
            self.editor1.setFocus()
            self.analyze_formula()

    def _on_curve_flags_changed(self):
        self.canvas.show_f = self.editor1.is_curve_visible
        self.canvas.analyze_f = self.editor1.is_analysis_active
        self.canvas.show_g = self.editor2.is_curve_visible and self._is_g_enabled()
        self.canvas.analyze_g = self.editor2.is_analysis_active and self._is_g_enabled()
        self.canvas.update()

    def _toggle_theme(self):
        new_dark = not self.canvas.dark_mode
        self._apply_theme(new_dark)
        self.btn_theme.setText("라이트" if new_dark else "다크")

    def _apply_theme(self, dark: bool):
        self.canvas.dark_mode = dark
        if dark:
            self.setStyleSheet("""
                QMainWindow, QWidget { background-color: #181a1f; color: #e5e7eb; font-family: 'Malgun Gothic'; }
                QGroupBox { border: 1px solid #374151; border-radius: 6px; margin-top: 8px; padding-top: 10px; font-weight: bold; }
                QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #93c5fd; }
                QLineEdit, QComboBox, QTextEdit { background: #1f2937; border: 1px solid #4b5563; border-radius: 4px; padding: 4px; color: #f3f4f6; }
                QPushButton { background: #2563eb; border: none; border-radius: 5px; padding: 6px 12px; color: white; font-weight: bold; }
                QPushButton:hover { background: #1d4ed8; }
            """)
        else:
            self.setStyleSheet("""
                QMainWindow, QWidget { background-color: #f8fafc; color: #0f172a; font-family: 'Malgun Gothic'; }
                QGroupBox { border: 1px solid #cbd5e1; border-radius: 6px; margin-top: 8px; padding-top: 10px; font-weight: bold; }
                QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #1d4ed8; }
                QLineEdit, QComboBox, QTextEdit { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 4px; color: #0f172a; }
                QPushButton { background: #2563eb; border: none; border-radius: 5px; padding: 6px 12px; color: white; font-weight: bold; }
                QPushButton:hover { background: #1e40af; }
            """)
        if hasattr(self, "mension_popup"):
            if dark:
                self.mension_popup.setStyleSheet(
                    "QListWidget { background: #1f2937; border: 1px solid #60a5fa; border-radius: 6px; padding: 4px; color: #e5e7eb; font-size: 12px; }"
                    "QListWidget::item { padding: 6px 10px; border-radius: 4px; }"
                    "QListWidget::item:selected { background: #2563eb; color: #ffffff; }"
                )
            else:
                self.mension_popup.setStyleSheet(
                    "QListWidget { background: #ffffff; border: 1px solid #2563eb; border-radius: 6px; padding: 4px; color: #0f172a; font-size: 12px; }"
                    "QListWidget::item { padding: 6px 10px; border-radius: 4px; }"
                    "QListWidget::item:selected { background: #2563eb; color: #ffffff; }"
                )
        self.canvas.update()

    def analyze_formula(
        self,
        init_a=None,
        init_b=None,
        preserve_y=None,
        allow_mension: bool = True,
        focus_on_error: bool = True,
        from_view_change: bool = False,
    ):
        # 1) editor1 안전 조회 (ValueError 방지)
        ok1, raw1 = self.editor1.try_get_plain_expr()
        if not ok1:
            self._show_incomplete_warning(
                self.editor1,
                raw1,
                label="위 수식창" if self.calc_mode else "주함수 f",
                focus_editor=focus_on_error,
            )
            return
        raw1 = raw1.strip()
        print("[PLAIN]", repr(raw1))
        self.editor1.set_warning(False)

        # calc / canv 명령어는 다른 슬롯에 빈칸이 있어도 먼저 통과시켜 복귀 가능하게 처리
        if raw1.lower() == "calc":
            self.enter_calculator_mode()
            return
        if raw1.lower() == "canv":
            self.exit_calculator_mode()
            return

        # 2) 계산기 모드: 하단 f(x), g(x) 정의 수집 후 상단 식을 1회만 평가
        if self.calc_mode:
            if from_view_change: return
            func_defs: dict[str, tuple[str, str]] = {}
            for slot_label, cf in (("함수 f", self.calc_func1), ("함수 g", self.calc_func2)):
                ok_cf, cf_raw = cf.try_get_plain_expr()
                if not ok_cf:
                    self._show_incomplete_warning(
                        cf, cf_raw, label=slot_label, focus_editor=focus_on_error
                    )
                    return
                cf.set_warning(False)
                cf_raw = cf_raw.strip()
                if not cf_raw:
                    continue
                if cf_raw.lower() == "canv":
                    self.exit_calculator_mode()
                    return
                parsed_def = _parse_calc_func_def(cf_raw)
                if parsed_def is None:
                    msg = f"[{slot_label}] f(x) = ... 또는 g(t) = ... 형식으로 정의하세요."
                    cf.set_warning(True)
                    self.editor1.clear_calc_result()
                    self._set_calc_display(msg, level="warn")
                    self.lbl_status_chip.setText(msg)
                    self.lbl_status_chip.setStyleSheet(
                        "color: #fbbf24; font-size: 11px; font-weight: bold;"
                    )
                    if focus_on_error and cf.isVisible():
                        cf.setFocus()
                    return
                fname, param, body = parsed_def
                func_defs[fname] = (param, body)
            if not raw1:
                self.editor1.clear_calc_result()
                if func_defs:
                    self._set_calc_display(
                        "함수 정의 저장됨. 위 수식창에 계산식을 입력하세요.", level="info"
                    )
                else:
                    self._set_calc_display(
                        "수식을 입력하세요 (`canv` 입력 또는 빈 화면 Esc로 복귀)", level="info"
                    )
                return

            ref_m = self.current_pkt.get("meta1") if self.current_pkt else None
            try:
                calc_res = evaluate_calculator_input(raw1, ref_m, func_defs=func_defs)
            except Exception as exc:
                err_text = str(exc)
                self.editor1.clear_calc_result()
                self._set_calc_display(err_text, level="warn")
                self.lbl_status_chip.setText(err_text)
                self.lbl_status_chip.setStyleSheet(
                    "color: #fbbf24; font-size: 11px; font-weight: bold;"
                )
                return

            if calc_res is None:
                msg = "계산 가능한 수치식·적분·급수·미분·극한·방정식이 아닙니다."
                self._last_int_calc_raw = None
                self._last_int_calc_res = None
                self.editor1.clear_calc_result()
                self.canvas.calc_mode = False
                self.canvas.calc_result = None
                self._set_calc_display(msg, level="warn")
                self.lbl_status_chip.setText(msg)
                self.lbl_status_chip.setStyleSheet(
                    "color: #fbbf24; font-size: 11px; font-weight: bold;"
                )
                return
            if calc_res["kind"] == "integral":
                self._last_int_calc_raw = raw1
                self._last_int_calc_res = calc_res
                a_b, b_b = calc_res["int_bounds"]
                self.chk_int.blockSignals(True)
                self.chk_int.setChecked(True)
                self.chk_int.blockSignals(False)
                self.canvas.show_integral = True
                is_inf_a, is_inf_b = math.isinf(a_b), math.isinf(b_b)
                if is_inf_a or is_inf_b:
                    self.edit_xmin.setText("-8" if is_inf_a else f"{a_b - 2:g}")
                    self.edit_xmax.setText("8" if is_inf_b else f"{b_b + 2:g}")
                else:
                    pad = max(abs(b_b - a_b) * 0.35, 1.5)
                    self.edit_xmin.setText(f"{min(a_b, b_b) - pad:g}")
                    self.edit_xmax.setText(f"{max(a_b, b_b) + pad:g}")
            else:
                self._last_int_calc_raw = None
                self._last_int_calc_res = None

            exact_s = calc_res["symbolic"]
            num_v = calc_res["numeric"]
            if isinstance(num_v, (int, float)) and math.isfinite(num_v):
                approx_s = f"{num_v:.10g}"
                disp = f"= {exact_s}" + (f"   (≈ {approx_s})" if approx_s != exact_s else "")
            else:
                disp = f"= {exact_s}"

            self.canvas.calc_mode = True
            self.canvas.calc_result = calc_res
            self.editor1.set_calc_result(exact_s, num_v)
            self._set_calc_display(disp, level="result")
            self.lbl_status_chip.setText("계산기 모드 (`canv` 입력 또는 빈 화면 Esc로 복귀)")
            self.lbl_status_chip.setStyleSheet("color: #9ca3af; font-size: 11px;")
            return

        # 3) 일반 그래프 모드: 멘션 지시어 파싱 및 editor2 안전 조회
        raw1, target_mid, target_sub, target_n = extract_mension_directive(raw1)
        if not allow_mension:
            target_mid = None

        raw2 = ""
        if self._is_g_enabled():
            ok2, raw2 = self.editor2.try_get_plain_expr()
            if not ok2:
                self._show_incomplete_warning(
                    self.editor2, raw2, label="보조함수 g", focus_editor=focus_on_error
                )
                return
            raw2 = raw2.strip()
            self.editor2.set_warning(False)

        # (D) 보조함수 창에 inv / inv(x) 입력 시 역함수 검증 및 자동 생성
        inv_status_note = ""
        inv_warn_line = ""
        inv_axis_active = False
        if _is_inv_shortcut(raw2):
            if not raw1:
                _, err_msg, _, _ = build_inverse_formula(None, None)
                self._show_inv_error(
                    err_msg,
                    focus_on_error=focus_on_error and not from_view_change,
                    popup=not from_view_change,
                )
                return

            int_spec = parse_integral_defined_function(raw1)
            if int_spec is not None:
                _, err_msg, _, _ = build_inverse_formula(int_spec, None)
                self._show_inv_error(
                    err_msg,
                    focus_on_error=focus_on_error and not from_view_change,
                    popup=not from_view_change,
                )
                inv_warn_line = err_msg.splitlines()[0]
                raw2 = ""
            else:
                try:
                    tmp_meta1 = parse_equation_meta(raw1, default_func="f")
                    x_min_tmp = float(self.edit_xmin.text())
                    x_max_tmp = float(self.edit_xmax.text())
                    if x_max_tmp <= x_min_tmp:
                        raise ValueError("x_max는 x_min보다 커야 합니다.")
                except ValueError as e:
                    if not from_view_change:
                        QMessageBox.warning(self, "입력 오류", str(e))
                    return

                pkt_main = None
                try:
                    pkt_main = self.engine.run_piecewise_pipeline(
                        raw_f_rhs=tmp_meta1["rhs_display"],
                        indep_var_f=tmp_meta1["indep_var"],
                        raw_g_rhs=None,
                        x_range=(x_min_tmp, x_max_tmp),
                        num_points=1600,
                        canvas_width_px=self.canvas.width(),
                        pi_mode=False,
                        scale_target=0,
                    )
                    ok_inv, inv_expr, inv_disp, inv_latex = build_inverse_formula(tmp_meta1, pkt_main)
                except Exception as e:
                    if not from_view_change:
                        QMessageBox.warning(self, "역함수 분석 오류", str(e))
                    return
                finally:
                    if pkt_main is not None:
                        pkt_main["cleanup_fn"]()

                if not ok_inv:
                    self._show_inv_error(
                        inv_expr,
                        focus_on_error=focus_on_error and not from_view_change,
                        popup=not from_view_change,
                    )
                    inv_warn_line = inv_expr.splitlines()[0]
                    raw2 = ""
                else:
                    inv_axis_active = True
                    raw2 = inv_expr
                    inv_status_note = f"  |  역함수: {inv_disp}"
                    self.editor2.set_warning(False)
                    if not from_view_change:
                        self.editor2.set_latex(inv_expr)
                    if self.combo_scale_target.currentIndex() != 2:
                        self.combo_scale_target.blockSignals(True)
                        self.combo_scale_target.setCurrentIndex(2)
                        self.combo_scale_target.blockSignals(False)
        # 정적분 정의 함수 / 단일 계산식 처리
        if raw1 and not raw2:
            int_func_spec = parse_integral_defined_function(raw1)
            if int_func_spec is not None:
                try:
                    x_min = float(self.edit_xmin.text())
                    x_max = float(self.edit_xmax.text())
                except ValueError:
                    x_min, x_max = -6.0, 6.0
                if x_max <= x_min:
                    x_min, x_max = -6.0, 6.0
                try:
                    pkt = build_integral_func_packet(int_func_spec, x_range=(x_min, x_max))
                except Exception as exc:
                    QMessageBox.warning(self, "정적분 함수 오류", str(exc))
                    return
                self.editor1.clear_calc_result()
                self.canvas.calc_mode = False
                self.canvas.calc_result = None
                old_pkt = self.current_pkt
                self.current_pkt = pkt
                self.x_min, self.x_max = x_min, x_max
                self.default_a = x_min + (x_max - x_min) * 0.3
                self.default_b = x_min + (x_max - x_min) * 0.7
                sc = pkt["scale"]
                if preserve_y is not None:
                    sc.y_min, sc.y_max = preserve_y
                    sc.y_tick_step = max((sc.y_max - sc.y_min) / 8.0, 1e-4)
                else:
                    self.canvas.is_panned = False
                self.canvas.set_packet(pkt)
                if old_pkt is not None:
                    old_pkt["cleanup_fn"]()
                self.canvas.show_inv_axis = inv_axis_active
                self.canvas._sync_pip_bar()
                self._on_slider_changed()
                self._update_report(pkt)
                if inv_warn_line:
                    self.lbl_status_chip.setText(inv_warn_line)
                    self.lbl_status_chip.setStyleSheet("color: #fbbf24; font-size: 11px; font-weight: bold;")
                else:
                    self.lbl_status_chip.setText(
                        f"분석 완료  |  특징점 {len(pkt['keypoints_f'])}개 · 점근선 {len(pkt['asymptotes_f'])}개{inv_status_note}"
                    )
                    self.lbl_status_chip.setStyleSheet("color: #9ca3af; font-size: 11px;")
                if target_mid is not None:
                    if getattr(PIP_MANSION_MAP.get(target_mid), "auto_1to1", False) and self.combo_scale_target.currentIndex() != 2:
                        self.combo_scale_target.blockSignals(True)
                        self.combo_scale_target.setCurrentIndex(2)
                        self.combo_scale_target.blockSignals(False)
                    self.canvas.show_pip = True
                    self.canvas.pip_sub_mode = target_sub
                    self.canvas.pip_target = "f"
                    self.canvas._switch_pip_mension(target_mid, custom_n=target_n)
                    init_t = 0.5 * (sc.x_min + sc.x_max)
                    self.canvas._trigger_pip_at(init_t, pkt["eval_fn"](init_t))
                return

            ref_m = self.current_pkt.get("meta1") if self.current_pkt else None
            try:
                calc_res = evaluate_calculator_input(raw1, ref_m)
            except ValueError as e:
                QMessageBox.warning(self, "수식 계산 오류", str(e))
                return
            if calc_res is not None:
                self.editor1.set_calc_result(calc_res["symbolic"], calc_res["numeric"])
                self.canvas.calc_mode = True
                self.canvas.calc_result = calc_res
                if calc_res["kind"] == "integral":
                    a_b, b_b = calc_res["int_bounds"]
                    raw1 = calc_res["plot_expr"]
                    self.chk_int.blockSignals(True)
                    self.chk_int.setChecked(True)
                    self.chk_int.blockSignals(False)
                    self.canvas.show_integral = True

                    # 사용자가 줌/팬 중이 아닐 때만 X범위 자동 맞춤
                    if not from_view_change:
                        is_inf_a, is_inf_b = math.isinf(a_b), math.isinf(b_b)
                        if is_inf_a or is_inf_b:
                            self.edit_xmin.setText("-8" if is_inf_a else f"{a_b - 2:g}")
                            self.edit_xmax.setText("8" if is_inf_b else f"{b_b + 2:g}")
                        else:
                            pad = max((abs(b_b - a_b)) * 0.35, 1.5)
                            self.edit_xmin.setText(f"{min(a_b, b_b) - pad:g}")
                            self.edit_xmax.setText(f"{max(a_b, b_b) + pad:g}")
                            if math.isfinite(a_b) and math.isfinite(b_b):
                                init_a, init_b = min(a_b, b_b), max(a_b, b_b)
                else:
                    self.lbl_status_chip.setText(f"수식 계산 완료: {calc_res['symbolic']}")
                    self.lbl_status_chip.setStyleSheet("color: #9ca3af; font-size: 11px;")
                    self.canvas.update()
                    return
            
            else:
                self.editor1.clear_calc_result()
                self.canvas.calc_mode = False
                self.canvas.calc_result = None
        else:
            self.editor1.clear_calc_result()
            self.canvas.calc_mode = False
            self.canvas.calc_result = None

        if not raw1 and not raw2:
            old_pkt = self.current_pkt
            self.current_pkt = None
            self.canvas.show_inv_axis = False
            self.canvas.set_packet(None)
            if old_pkt is not None:
                old_pkt["cleanup_fn"]()
            self.lbl_status_chip.setText("엔진 준비됨")
            return

        # 4) 주함수(함수 1)와 보조함수(함수 2) 독립 파싱
        try:
            if raw1:
                meta1 = parse_equation_meta(raw1, default_func="f")
                meta2 = (
                    parse_equation_meta(
                        raw2,
                        default_func="g",
                        locked_indep=meta1["indep_var"],
                        locked_dep=meta1["dep_var"],
                    )
                    if raw2
                    else None
                )
            else:
                meta1 = None
                meta2 = parse_equation_meta(raw2, default_func="g")
        except ValueError as e:
            QMessageBox.warning(self, "변수 일치 오류", str(e))
            return

        try:
            x_min = float(self.edit_xmin.text())
            x_max = float(self.edit_xmax.text())
            if x_max <= x_min:
                raise ValueError("x_max는 x_min보다 커야 합니다.")
        except Exception as e:
            QMessageBox.warning(self, "입력 오류", str(e))
            return

        self.x_min, self.x_max = x_min, x_max

        scale_target = self.combo_scale_target.currentIndex()
        if target_mid is not None and getattr(PIP_MANSION_MAP.get(target_mid), "auto_1to1", False):
            if scale_target != 2:
                self.combo_scale_target.blockSignals(True)
                self.combo_scale_target.setCurrentIndex(2)
                self.combo_scale_target.blockSignals(False)
                scale_target = 2
        try:
            pkt = self.engine.run_piecewise_pipeline(
                raw_f_rhs=meta1["rhs_display"] if meta1 else None,
                indep_var_f=meta1["indep_var"] if meta1 else "x",
                raw_g_rhs=meta2["rhs_display"] if meta2 else None,
                indep_var_g=meta2["indep_var"] if meta2 else "x",
                x_range=(x_min, x_max),
                num_points=1600,
                canvas_width_px=self.canvas.width(),
                pi_mode=False,
                scale_target=scale_target,
            )
        except Exception as e:
            QMessageBox.critical(self, "엔진 실행 오류", str(e))
            return

        # 1회 계산으로 도함수 수식 문자열 메타에 저장 (render 루프 무부하)
        if meta1:
            _augment_transcendental_asymptotes_and_kps(pkt, meta1, target="f")
            meta1["deriv_display"] = compute_symbolic_derivative_str(
                meta1["rhs_display"], meta1["indep_var"]
            )
        if meta2:
            _augment_transcendental_asymptotes_and_kps(pkt, meta2, target="g")
            meta2["deriv_display"] = compute_symbolic_derivative_str(
                meta2["rhs_display"], meta2["indep_var"]
            )
        pkt["meta1"] = meta1
        pkt["meta2"] = meta2

        # 체크박스 라벨을 주함수 변수(f'(x) 또는 f'(t))로 동기화
        if meta1:
            self.chk_deriv.setText(f"도함수 {format_deriv_label(meta1['func_label'])}")
        elif meta2:
            self.chk_deriv.setText(f"도함수 {format_deriv_label(meta2['func_label'])}")

        old_pkt = self.current_pkt
        self.current_pkt = pkt

        sc = pkt["scale"]
        if preserve_y is not None:
            sc.y_min, sc.y_max = preserve_y
            sc.y_tick_step = max((sc.y_max - sc.y_min) / 8.0, 1e-4)
        else:
            self.canvas.is_panned = False
            self.canvas.integral_anchors.clear()
            self.canvas.integral_hover_x = None
            self.canvas.integral_cached = None

        a_val = init_a if init_a is not None else max(sc.x_min + 0.5, min(self.default_a, sc.x_max - 0.5))
        a_val = float(a_val) if a_val not in (None, "") else 0.0
        init_b = float(init_b) if init_b not in (None, "") else None
        default_b = float(self.default_b)

        b_val = init_b if init_b is not None else max(a_val + 0.5, min(default_b, sc.x_max - 0.5))
        self.default_a, self.default_b = a_val, b_val

        self.slider_a.blockSignals(True)
        self.slider_b.blockSignals(True)
        self.slider_a.setValue(self._val_to_slider(a_val))
        self.slider_b.setValue(self._val_to_slider(b_val))
        self.slider_a.blockSignals(False)
        self.slider_b.blockSignals(False)

        self.canvas.show_f = self.editor1.is_curve_visible
        self.canvas.show_g = self.editor2.is_curve_visible and self.editor2.isVisible()
        self.canvas.analyze_f = self.editor1.is_analysis_active
        self.canvas.analyze_g = self.editor2.is_analysis_active and self.editor2.isVisible()

        inv_axis_active = bool(self.show_inv_axis_flag) or inv_axis_active
        if not inv_axis_active and meta1 is not None and meta2 is not None:
            lbl2 = str(meta2.get("func_label", ""))
            lbl1 = str(meta1.get("func_label", ""))
            is_inv_pair = bool(
                re.search(r"\^\s*(?:\(-1\)|\{-1\}|-1)", lbl1)
                or re.search(r"\^\s*(?:\(-1\)|\{-1\}|-1)", lbl2)
        )
            inv_axis_active = is_inv_pair

        
        self.canvas.show_inv_axis = inv_axis_active
        self.canvas.set_packet(pkt, int_a=a_val, int_b=b_val)
        if old_pkt is not None:
            old_pkt["cleanup_fn"]()
        self.canvas._sync_pip_bar()
        self._on_slider_changed()
        self._update_report(pkt)
        if inv_warn_line:
            self.lbl_status_chip.setText(inv_warn_line)
            self.lbl_status_chip.setStyleSheet("color: #fbbf24; font-size: 11px; font-weight: bold;")
        else:
            self.lbl_status_chip.setStyleSheet("color: #9ca3af; font-size: 11px;")

        # 파이프라인 완료 및 set_packet() 직후 PIP 즉시 트리거
        if target_mid is not None:
            self.canvas.show_pip = True
            self.canvas.pip_sub_mode = target_sub
            self.canvas.pip_target = "f" if meta1 is not None else "g"
            self.canvas._switch_pip_mension(target_mid, custom_n=target_n)

            # 현재 화면 중앙을 초기 기준점 t로 잡아 즉시 렌더링
            init_t = 0.5 * (sc.x_min + sc.x_max)
            ev_init = pkt["eval_fn"] if meta1 is not None else pkt["eval_g_fn"]
            self.canvas._trigger_pip_at(init_t, ev_init(init_t))

    def _on_canvas_view_changed(self, new_xmin, new_xmax, new_ymin, new_ymax, reanalyze: bool):
        self.x_min, self.x_max = new_xmin, new_xmax
        self.edit_xmin.setText(f"{new_xmin:.4g}")
        self.edit_xmax.setText(f"{new_xmax:.4g}")
        if reanalyze:
            cur_a = self._slider_to_x(self.slider_a.value())
            cur_b = self._slider_to_x(self.slider_b.value())
            self.analyze_formula(
            init_a=cur_a,
            init_b=cur_b,
            preserve_y=(new_ymin, new_ymax),
            allow_mension=False,
            from_view_change=True,
        )   

    def _on_canvas_point_picked(self, x_val):
        t_val = float(np.clip(x_val, self.x_min, self.x_max))
        self.canvas.param_t = t_val
        self.canvas._refresh_floating_pips()

    def _on_toggle_options(self):
        self.canvas.show_keypoints = self.chk_kp.isChecked()
        self.canvas.show_asymptotes = self.chk_asymp.isChecked()
        self.canvas.show_derivative = self.chk_deriv.isChecked()
        self.canvas.show_integral = self.chk_int.isChecked()
        self.canvas.update()

    def _on_slider_changed(self):
        a = self._slider_to_x(self.slider_a.value())
        b = self._slider_to_x(self.slider_b.value())

        self.lbl_a.setText(f"시작점 a = {a:.2f}")
        self.lbl_b.setText(f"끝점 b = {b:.2f}")

        self.canvas._refresh_floating_pips()

    def _update_report(self, pkt):
        lines = [
            f"[실행 커널] {pkt['engine']}",
            f"[파싱 LaTeX] {pkt['f_latex']}",
            f"[주기 판별] {pkt['period_label']}",
            f"[X 스케일] [{pkt['scale'].x_min:.3f}, {pkt['scale'].x_max:.3f}] (π 눈금={bool(pkt['scale'].resolved_pi_x)})",
            f"[Y 스케일] [{pkt['scale'].y_min:.3f}, {pkt['scale'].y_max:.3f}] (1:1 잠금={bool(pkt['scale'].is_1to1_locked)})",
            "",
            f"■ 확정 점근선 ({len(pkt['asymptotes'])}개):",
        ]
        if not pkt["asymptotes"]:
            lines.append("  - 없음")
        for a in pkt["asymptotes"]:
            t_name = {0: "수직", 1: "수평", 2: "사선", 3: "곡선"}.get(a["type"], "기타")
            lines.append(f"  - [{t_name}] {a['equation']}")

        lines.append("")
        lines.append(f"■ 핵심 특징점 ({len(pkt['keypoints'])}개):")
        if not pkt["keypoints"]:
            lines.append("  - 없음")
        for kp in pkt["keypoints"][:25]:
            k_name = KP_TYPE_STYLES.get(kp["type"], ("점", "", ""))[0]
            lines.append(f"  - [{k_name}] ({kp['x']:.4f}, {kp['y']:.4f})  {kp['label']}")
        if len(pkt["keypoints"]) > 25:
            lines.append(f"  ... 외 {len(pkt['keypoints']) - 25}개")

        self.txt_report.setPlainText("\n".join(lines))

    def closeEvent(self, event):
        if self.current_pkt is not None:
            self.current_pkt["cleanup_fn"]()
            self.current_pkt = None
        super().closeEvent(event)

if __name__ == "__main__":
    import faulthandler
    faulthandler.enable()
    app = QApplication(sys.argv)
    win = CalcTechMainWindow()
    win.show()
    sys.exit(app.exec())
