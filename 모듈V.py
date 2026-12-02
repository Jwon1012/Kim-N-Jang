import ctypes
from ctypes import c_bool, c_char, c_char_p, c_double, c_int, POINTER, Structure
import os
import platform
import subprocess
import matplotlib.pyplot as plt
from matplotlib.widgets import Button, Slider
import numpy as np

# SymPy: 모듈 IV의 점근선 1차 후보(분모=0 수직선, 다항식 나눗셈 사선/곡선) 추출용
try:
    import sympy as sp

    HAS_SYMPY = True
except ImportError:
    HAS_SYMPY = False

# OS별 한글 폰트 설정
if platform.system() == "Windows":
    plt.rc("font", family="Malgun Gothic")
elif platform.system() == "Darwin":
    plt.rc("font", family="AppleGothic")
plt.rcParams["axes.unicode_minus"] = False


# ==============================================================================
# 1. C 구조체 및 열거형 매핑 ("CalcTech공용두꺼비집.h" 기준)
# ==============================================================================
class ASTNode(Structure):
    pass  # 불투명 포인터(Opaque Pointer)로 다룸


class ScaleOption(Structure):
    _fields_ = [
        ("x_unit_mode", c_int),  # 0: AUTO, 1: DECIMAL, 2: PI
        ("scale_target", c_int),  # 0: AUTO_UNION, 1: FOLLOW_F, 2: FOLLOW_G, 3: LOCK_1TO1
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
        ("direction", c_int),  # 0: 양방향, -1: 좌측/-∞, +1: 우측/+∞
        ("is_confirmed", c_bool),
        ("final_residual", c_double),
        ("equation", c_char * 96),
    ]


KP_TYPE_NAMES = {
    0: ("X절편", "#2ca02c", "o"),
    1: ("Y절편", "#9467bd", "s"),
    2: ("극대", "#d62728", "^"),
    3: ("극소", "#1f77b4", "v"),
    4: ("변곡점", "#ff7f0e", "D"),
    5: ("교점", "#e377c2", "*"),
    6: ("특이점(Hole)", "#7f7f7f", "o"),
}


# ==============================================================================
# 2. C 모듈(모듈 I ~ IV) 자동 컴파일 및 ctypes 바인딩 로더
# ==============================================================================
class CalcTechEngine:

    def __init__(self, c_sources=None, lib_name=None):
        if c_sources is None:
            c_sources = ["모듈I.c", "모듈II.c", "모듈III.c", "모듈IV.c"]

        is_win = platform.system() == "Windows"
        if lib_name is None:
            lib_name = "calctech.dll" if is_win else "./libcalctech.so"

        # 공유 라이브러리가 없으면 자동 빌드 시도
        if not os.path.exists(lib_name):
            self._build_shared_library(c_sources, lib_name, is_win)

        self.lib = ctypes.CDLL(os.path.abspath(lib_name))
        self._bind_functions()

    def _build_shared_library(self, sources, out_lib, is_win):
        existing = [s for s in sources if os.path.exists(s)]
        if not existing:
            raise FileNotFoundError(
                f"C 소스 파일을 찾을 수 없습니다: {sources}\n"
                "모듈I.c ~ 모듈IV.c 및 CalcTech공용두꺼비집.h와 같은 폴더에서 실행하세요."
            )
        cmd = ["gcc", "-O2", "-shared", "-fPIC", *existing, "-o", out_lib]
        if not is_win:
            cmd.append("-lm")
        print(f"[CalcTech] C 모듈 자동 컴파일 실행: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)

    def _bind_functions(self):
        # [모듈 I & IV 브릿지] 수식 파싱 및 AST 해제
        self.lib.calctech_parse_formula.argtypes = [c_char_p]
        self.lib.calctech_parse_formula.restype = POINTER(ASTNode)

        self.lib.ast_to_latex.argtypes = [POINTER(ASTNode), c_char_p, ctypes.c_size_t]
        self.lib.ast_to_latex.restype = None

        self.lib.free_ast.argtypes = [POINTER(ASTNode)]
        self.lib.free_ast.restype = None

        # [모듈 II] 단일 평가, 수치 적분, 2000격자 일괄 미적분 샘플링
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

        # [모듈 III] 동적 축 스케일링, 특징점 추출, 주기 탐지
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

        # [모듈 IV] 점근선 1차 후보 검증 및 2차 초월함수 점근선 발굴 브릿지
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

    # --------------------------------------------------------------------------
    # 모듈 V 전용 심볼릭 1차 점근선 후보 추출기 (모듈 IV에 전달할 재료 생성)
    # --------------------------------------------------------------------------
    def _extract_symbolic_asymptote_candidates(self, expr_str):
        vert_xs = []
        nonvert_exprs = []
        nonvert_types = []

        if not HAS_SYMPY:
            return vert_xs, nonvert_exprs, nonvert_types

        try:
            x = sp.Symbol("x", real=True)
            # C 문법 '^' 를 SymPy 거듭제곱 '**' 로 변환
            sym_expr = sp.sympify(expr_str.replace("^", "**"))
            num, den = sp.fraction(sp.together(sym_expr))

            # 1) 분모 = 0 실근 -> 수직 점근선 후보 x 값
            if den != 1:
                sols = sp.solve(sp.Eq(den, 0), x)
                for s in sols:
                    if s.is_real:
                        vert_xs.append(float(s.evalf()))

            # 2) 다항식 나눗셈(유리함수) -> 사선/곡선 점근선 1차 후보식
            if sym_expr.is_rational_function(x) and den != 1:
                q, r = sp.div(sp.Poly(num, x), sp.Poly(den, x))
                q_expr = q.as_expr()
                deg = sp.degree(q_expr, x)
                if deg == 0:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(1)  # ASYMP_HORIZONTAL
                elif deg == 1:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(2)  # ASYMP_OBLIQUE
                elif deg >= 2:
                    nonvert_exprs.append(str(q_expr).replace("**", "^"))
                    nonvert_types.append(3)  # ASYMP_CURVILINEAR
        except Exception:
            pass

        return vert_xs, nonvert_exprs, nonvert_types

    # --------------------------------------------------------------------------
    # [핵심 파이프라인] 수식 문자열 -> 모듈 I~IV 연속 실행 -> 시각화 패킷 반환
    # --------------------------------------------------------------------------
    def run_pipeline(
        self,
        f_expr: str,
        g_expr: str = None,
        x_range=(-6.0, 6.0),
        num_points=2000,
        canvas_width_px=1000,
    ):
        x_min, x_max = float(x_range[0]), float(x_range[1])

        # [단계 1: 모듈 I] 문자열 수식 -> AST 트리 변환 및 LaTeX 생성
        f_root = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
        if not f_root:
            raise ValueError(f"[모듈 I 오류] 수식을 파싱할 수 없습니다: {f_expr}")

        g_root = None
        if g_expr and g_expr.strip():
            g_root = self.lib.calctech_parse_formula(g_expr.encode("utf-8"))

        latex_buf = ctypes.create_string_buffer(512)
        self.lib.ast_to_latex(f_root, latex_buf, 512)
        f_latex = latex_buf.value.decode("utf-8", errors="replace")

        try:
            # [단계 2: 모듈 II] 2000개 격자 일괄 미분·적분·함숫값 계산
            x_arr = np.zeros(num_points, dtype=np.float64)
            y_arr = np.zeros(num_points, dtype=np.float64)
            dy_arr = np.zeros(num_points, dtype=np.float64)
            d2y_arr = np.zeros(num_points, dtype=np.float64)
            int_arr = np.zeros(num_points, dtype=np.float64)

            c_dbl_p = POINTER(c_double)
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

            # [단계 3: 모듈 III] 동적 축 스케일링, 주기 탐지, 특징점 추출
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

            # [단계 4: 모듈 IV] 점근선 1차 후보 전달 -> C 엔진 검증 및 2차 초월함수 점근선 발굴
            vert_xs, nv_exprs, nv_types = self._extract_symbolic_asymptote_candidates(
                f_expr
            )

            c_vert_arr = (
                (c_double * len(vert_xs))(*vert_xs) if vert_xs else None
            )
            c_nv_exprs = (
                (c_char_p * len(nv_exprs))(
                    *[e.encode("utf-8") for e in nv_exprs]
                )
                if nv_exprs
                else None
            )
            c_nv_types = (
                (c_int * len(nv_types))(*nv_types) if nv_types else None
            )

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
                a_val = asymp_buf[i].value
                # 사선/곡선 점근선인 경우 화면에 점선으로 그릴 y좌표 배열도 C AST로 계산
                curve_y = None
                if a_type in (2, 3) and "=" in eq_str:
                    rhs = eq_str.split("=", 1)[1].strip()
                    cand_ast = self.lib.calctech_parse_formula(rhs.encode("utf-8"))
                    if cand_ast:
                        curve_y = np.array(
                            [self.lib.eval_ast(cand_ast, float(xv)) for xv in x_arr],
                            dtype=float,
                        )
                        self.lib.free_ast(cand_ast)

                asymptotes.append({
                    "type": a_type,
                    "value": a_val,
                    "confirmed": asymp_buf[i].is_confirmed,
                    "equation": eq_str,
                    "curve_y": curve_y,
                })

            # [단계 5: 모듈 II 심프슨 정적분 콜백] 슬라이더 조작 시 C 정적분기 직접 호출
            def c_simpson_integrate(a, b):
                f_tmp = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
                if not f_tmp:
                    return float("nan")
                val = self.lib.num_integrate(f_tmp, float(a), float(b), 1000)
                self.lib.free_ast(f_tmp)
                return val

            def c_eval_func(xv):
                f_tmp = self.lib.calctech_parse_formula(f_expr.encode("utf-8"))
                if not f_tmp:
                    return float("nan")
                val = self.lib.eval_ast(f_tmp, float(xv))
                self.lib.free_ast(f_tmp)
                return val

            return {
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
                "integrate_fn": c_simpson_integrate,
                "eval_fn": c_eval_func,
            }
        finally:
            self.lib.free_ast(f_root)
            if g_root:
                self.lib.free_ast(g_root)


# ==============================================================================
# 3. 모듈 V 통합 인터랙티브 시각화 렌더러 (모듈 I~IV 분석 결과 총집합)
# ==============================================================================
def render_calctech_interactive(
    engine: CalcTechEngine,
    f_expr: str,
    g_expr: str = None,
    x_range=(-6.0, 6.0),
    init_a=-1.5,
    init_b=2.0,
):
    pkt = engine.run_pipeline(f_expr=f_expr, g_expr=g_expr, x_range=x_range)
    x = pkt["x"]
    y = pkt["y"]
    dy = pkt["dy"]
    yg = pkt["yg"]
    sc = pkt["scale"]

    fig, ax = plt.subplots(figsize=(11, 7.5))
    plt.subplots_adjust(bottom=0.25)

    # 1. 주함수 f(x), 도함수 f'(x), 보조함수 g(x) 플롯
    ax.plot(x, y, label=f"f(x) = {f_expr}", color="#1f77b4", linewidth=2.5)
    ax.plot(
        x,
        dy,
        label="도함수 f'(x) [모듈 II]",
        color="#ff7f0e",
        linestyle="--",
        linewidth=1.5,
        alpha=0.85,
    )
    if yg is not None:
        ax.plot(
            x,
            yg,
            label=f"g(x) = {g_expr}",
            color="#9467bd",
            linestyle="-.",
            linewidth=2.0,
        )

    # 2. [모듈 IV] 확정된 점근선(수직 / 수평 / 사선·곡선) 렌더링
    for asymp in pkt["asymptotes"]:
        if not asymp["confirmed"]:
            continue
        eq = asymp["equation"]
        a_type = asymp["type"]
        if a_type == 0:  # 수직 점근선 x = a
            ax.axvline(
                asymp["value"],
                color="#d62728",
                linestyle=":",
                linewidth=1.6,
                label=f"점근선: {eq}",
            )
        elif a_type == 1:  # 수평 점근선 y = b
            ax.axhline(
                asymp["value"],
                color="#8c564b",
                linestyle=":",
                linewidth=1.6,
                label=f"점근선: {eq}",
            )
        elif asymp["curve_y"] is not None:  # 사선/곡선 점근선 y = g(x)
            ax.plot(
                x,
                asymp["curve_y"],
                color="#8c564b",
                linestyle=":",
                linewidth=1.6,
                label=f"점근선: {eq}",
            )

    # 3. [모듈 III] 특징점(극점, 절편, 변곡점, 교점, Hole) 마커 및 좌표 라벨 표시
    plotted_types = set()
    for kp in pkt["keypoints"]:
        t_id = kp["type"]
        t_name, color, marker = KP_TYPE_NAMES.get(t_id, ("특징점", "black", "o"))
        lbl = t_name if t_id not in plotted_types else None
        plotted_types.add(t_id)

        if t_id == 6:  # Hole(제거 가능 특이점)은 속이 빈 원으로 표시
            ax.scatter(
                [kp["x"]],
                [kp["y"]],
                facecolors="white",
                edgecolors=color,
                s=70,
                zorder=6,
                linewidths=2,
                label=lbl,
            )
        else:
            ax.scatter(
                [kp["x"]],
                [kp["y"]],
                color=color,
                marker=marker,
                s=65,
                zorder=6,
                label=lbl,
            )
        ax.annotate(
            kp["label"],
            (kp["x"], kp["y"]),
            textcoords="offset points",
            xytext=(6, 6),
            fontsize=8.5,
            color=color,
            fontweight="bold",
        )

    # 4. [모듈 III] 동적 축 스케일링(AScale) 적용
    ax.set_xlim(sc.x_min, sc.x_max)
    ax.set_ylim(sc.y_min, sc.y_max)
    ax.axhline(0, color="black", linewidth=0.9)
    ax.axvline(0, color="black", linewidth=0.9)
    ax.grid(True, linestyle=":", alpha=0.6)

    period_info = (
        f" | 주기: {pkt['period_label']}"
        if pkt["period_label"] != "None"
        else ""
    )
    ax.set_title(
        f"CalcTech 통합 분석기 — LaTeX: ${pkt['f_latex']}${period_info}",
        fontsize=13,
        fontweight="bold",
    )
    ax.set_xlabel("x" + (" (π 라디안 모드)" if sc.resolved_pi_x else ""), fontsize=11)
    ax.set_ylabel("y", fontsize=11)

    # 5. [모듈 II] C 심프슨 1/3 정적분 영역 초기화 및 슬라이더 연동
    def build_fill_data(a, b):
        lo, hi = (a, b) if a <= b else (b, a)
        x_int = np.linspace(lo, hi, 300)
        y_int = np.array([pkt["eval_fn"](v) for v in x_int], dtype=float)
        val = pkt["integrate_fn"](a, b)
        return x_int, y_int, val

    x_int, y_int, init_val = build_fill_data(init_a, init_b)
    fill_poly = ax.fill_between(x_int, y_int, 0, color="#2ca02c", alpha=0.30)
    line_a = ax.axvline(init_a, color="#2ca02c", linestyle="-.", linewidth=1.2)
    line_b = ax.axvline(init_b, color="#d62728", linestyle="-.", linewidth=1.2)

    info_text = ax.text(
        0.02,
        0.96,
        f"정적분 구간: [{init_a:.2f}, {init_b:.2f}]\nC 심프슨 1/3 결과: {init_val:.6f}",
        transform=ax.transAxes,
        fontsize=10.5,
        verticalalignment="top",
        bbox=dict(
            boxstyle="round,pad=0.5",
            facecolor="#f0f9f0",
            edgecolor="#2ca02c",
            alpha=0.92,
        ),
    )
    ax.legend(loc="upper right", fontsize=8.8, ncol=2)

    ax_a = plt.axes([0.18, 0.12, 0.64, 0.03])
    ax_b = plt.axes([0.18, 0.07, 0.64, 0.03])
    slider_a = Slider(
        ax_a, "시작점 (a)", sc.x_min, sc.x_max, valinit=init_a, color="#2ca02c"
    )
    slider_b = Slider(
        ax_b, "끝점 (b)", sc.x_min, sc.x_max, valinit=init_b, color="#d62728"
    )

    def update(val):
        nonlocal fill_poly
        a, b = slider_a.val, slider_b.val
        fill_poly.remove()
        nx, ny, ival = build_fill_data(a, b)
        fill_color = "#2ca02c" if a <= b else "#d62728"
        fill_poly = ax.fill_between(nx, ny, 0, color=fill_color, alpha=0.30)
        line_a.set_xdata([a, a])
        line_b.set_xdata([b, b])
        info_text.set_text(
            f"정적분 구간: [{a:.2f}, {b:.2f}]\nC 심프슨 1/3 결과: {ival:.6f}"
        )
        fig.canvas.draw_idle()

    slider_a.on_changed(update)
    slider_b.on_changed(update)

    ax_reset = plt.axes([0.85, 0.07, 0.09, 0.08])
    btn_reset = Button(ax_reset, "초기화", hovercolor="0.9")
    btn_reset.on_clicked(lambda event: (slider_a.reset(), slider_b.reset()))

    plt.show()