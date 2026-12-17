//모듈1B: 편집 가능 AST 생성 모듈
#include "CalcTech공용두꺼비집.h"
#pragma region 은닉함수 선언부
typedef struct {
    const char* keyword;   // 사용자가 입력하는 영문 스펠링
    const char* latex_str; // 화면 미리보기용 LaTeX 코드
    const char* plain_str; // 모듈 1A 파서 전달용 문자열
} SymbolSpec;
typedef struct {
    const char* keyword;
    ENType target_type;
    int slot_count;
} StructCmdSpec;
typedef struct {
    EditorNode* node;
    int offset;
    double x;      // 누적 시각적 가로 위치
    int y_tier;    // -1: 아래(분모/아래끝), 0: 기준선, +1: 위(분자/지수/위끝)
} CursorStop;
static EditorNode* create_editor_node(ENType type);
static void text_node_insert_char(EditorNode* node, char ch);
static void free_editor_node_recursive(EditorNode* node);
static EditorNode* get_head_sibling(EditorNode* node);
static void insert_node_after(EditorNode* target, EditorNode* new_node);
static void insert_pow_with_base(EditorState* state);
static int get_default_slot_count(ENType type);
static int is_simple_number_or_single_var(const char* s, int len);
static int node_needs_pow_base_parens(const EditorNode* base);
static void insert_auto_paren(EditorState* state);
static int handle_close_paren(EditorState* state);
static void replace_node_in_place(EditorNode* old_node, EditorNode* new_node);
static void ed_append_str(char* buf, size_t buf_size, const char* str);
static void serialize_node_to_latex(const EditorState* state, const EditorNode* node, char* buf, size_t buf_size);
static void text_node_delete_char_before(EditorNode* node);
static const SymbolSpec* find_greek_symbol(const char* word);
static int check_and_transform_keyword(EditorState* state, EditorNode* node);
static const StructCmdSpec* find_struct_cmd(const char* word);
static EditorNode* create_struct_node(ENType type, int slot_count);
static void delete_struct_node(EditorState* state, EditorNode* target);
static void collect_cursor_stops(const EditorNode* node, double* cur_x, int y_tier, CursorStop* stops, int* count, int max_stops);
static void replace_parent_slot_ptr(EditorNode* parent, EditorNode* old_child, EditorNode* new_child);
static void handle_key_left(EditorState* state);
static void insert_node_before(EditorNode* target, EditorNode* new_node);
static void unlink_empty_text_with_next(EditorNode* node);
static void handle_key_right(EditorState* state);
static void handle_key_backspace(EditorState* state);
static int is_at_term_start(const EditorState* state);
static void insert_plain_char(EditorState* state, char ch);
static void text_node_insert_char_raw(EditorNode* node, char ch);

#pragma endregion

#pragma region 자동심볼 치환 사전
//그리스 문자 (e.g. alpha -> \alpha, 실제 편집기에서는 그리스 문자 alpha가 출력 예정)
static const SymbolSpec GREEK_SYMBOL_TABLE[] = {
    // 상수 (inf만 등록하여 infty와의 접두사 충돌 방지)
    { "inf",     "\\infty",   "inf" },
    // 그리스 소문자 (감마함수를 대문자 Gamma로 분리하여 소문자 gamma 포함)
    { "alpha",   "\\alpha",   "alpha" },
    { "beta",    "\\beta",    "beta" },
    { "gamma",   "\\gamma",   "gamma" },
    { "delta",   "\\delta",   "delta" },
    { "epsilon", "\\epsilon", "epsilon" },
    { "zeta",    "\\zeta",    "zeta" },
    { "eta",     "\\eta",     "eta" },
    { "theta",   "\\theta",   "theta" },
    { "iota",    "\\iota",    "iota" },
    { "kappa",   "\\kappa",   "kappa" },
    { "lambda",  "\\lambda",  "lambda" },
    { "mu",      "\\mu",      "mu" },
    { "nu",      "\\nu",      "nu" },
    { "xi",      "\\xi",      "xi" },
    { "pi",      "\\pi",      "pi" },
    { "rho",     "\\rho",     "rho" },
    { "sigma",   "\\sigma",   "sigma" },
    { "tau",     "\\tau",     "tau" },
    { "upsilon", "\\upsilon", "upsilon" },
    { "phi",     "\\phi",     "phi" },
    { "chi",     "\\chi",     "chi" },
    { "psi",     "\\psi",     "psi" },
    { "omega",   "\\omega",   "omega" },

    // 그리스 대문자 (LaTeX 고유 명령어가 존재하는 문자)
    { "Delta",   "\\Delta",   "Delta" },
    { "Theta",   "\\Theta",   "Theta" },
    { "Lambda",  "\\Lambda",  "Lambda" },
    { "Xi",      "\\Xi",      "Xi" },
    { "Pi",      "\\Pi",      "Pi" },
    { "Sigma",   "\\Sigma",   "Sigma" },
    { "Upsilon", "\\Upsilon", "Upsilon" },
    { "Phi",     "\\Phi",     "Phi" },
    { "Psi",     "\\Psi",     "Psi" },
    { "Omega",   "\\Omega",   "Omega" }
};
static const int GREEK_SYMBOL_COUNT = sizeof(GREEK_SYMBOL_TABLE) / sizeof(GREEK_SYMBOL_TABLE[0]);
static const SymbolSpec* find_greek_symbol(const char* word) { //문자열을 입력하여 사전과 대조한 다음
    for (int i = 0; i < GREEK_SYMBOL_COUNT; i++) {
        if (strcmp(word, GREEK_SYMBOL_TABLE[i].keyword) == 0) {
            return &GREEK_SYMBOL_TABLE[i]; //알파벳이 모두 같으면 치환된 문자를 반환
        } //물론 앞부분이 같은 문자는 구분할 수 없지만 그런 문자는 없음
    }
    return NULL;
}

//대형 수학 연산자 (e,g. sum -> 시그마 기호, int -> 정적분, indef_int -> 부정적분)
static const StructCmdSpec STRUCT_CMD_TABLE[] = {
    { "frac",      ED_NODE_FRAC,      2 },
    { "sqrt",      ED_NODE_SQRT,      1 },
    { "nthroot",   ED_NODE_NTHROOT,   2 },
    { "abs",       ED_NODE_ABS,       1 },
    //{ "inv",       ED_NODE_INV,       1 },
    { "logbase",   ED_NODE_LOGBASE,   2 },
    { "indef_int", ED_NODE_INDEF_INT, 2 },
    { "diff",      ED_NODE_DIFF,      3 },
    { "lim",       ED_NODE_LIM,       3 },
    { "sum",       ED_NODE_SUM,       3 },
    { "prod",       ED_NODE_PROD,       3 },
    { "int",       ED_NODE_INT,       4 },
    {"restricted", ED_NODE_RESTRICTED, 2}
};
static const int STRUCT_CMD_COUNT = sizeof(STRUCT_CMD_TABLE) / sizeof(STRUCT_CMD_TABLE[0]);
static const StructCmdSpec* find_struct_cmd(const char* word) {
    for (int i = 0; i < STRUCT_CMD_COUNT; i++) {
        if (strcmp(word, STRUCT_CMD_TABLE[i].keyword) == 0) {
            return &STRUCT_CMD_TABLE[i];
        }
    }
    return NULL;
}
#pragma endregion

#pragma region 내부 헬퍼 함수 (노드 생성/해제 및 동적 문자열 관리)

// 새 EditorNode 생성 (빵틀 찍어내기)
static EditorNode* create_editor_node(ENType type) {
    EditorNode* node = (EditorNode*)calloc(1, sizeof(EditorNode));
    if (!node) return NULL;

    node->type = type;
    if (type == ED_NODE_TEXT || type == ED_NODE_SYMBOL) {
        node->text_cap = 16;
        node->text = (char*)calloc(node->text_cap, sizeof(char));
        node->text_len = 0;
    }
    return node;
}
static EditorNode* create_struct_node(ENType type, int slot_count) {
    EditorNode* node = create_editor_node(type);
    if (!node) return NULL;

    node->child_count = slot_count;
    for (int i = 0; i < slot_count; i++) {
        EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
        if (ph) {
            ph->parent = node;
            node->children[i] = ph;
        }
    }
    return node;
}

// 동적 텍스트 버퍼의 cursor_offset 위치에 문자 1개 삽입
static void text_node_insert_char(EditorNode* node, char ch) {
    if (!node || node->type != ED_NODE_TEXT) return;

    // 용량 부족 시 2배 확장
    if (node->text_len + 2 >= node->text_cap) {
        int new_cap = (node->text_cap == 0) ? 16 : node->text_cap * 2;
        char* new_buf = (char*)realloc(node->text, new_cap);
        if (!new_buf) return;
        node->text = new_buf;
        node->text_cap = new_cap;
    }

    // 커서 뒤의 문자열을 한 칸씩 뒤로 밀기
    memmove(node->text + node->cursor_offset + 1,
        node->text + node->cursor_offset,
        node->text_len - node->cursor_offset + 1);

    node->text[node->cursor_offset] = ch;
    node->cursor_offset++;
    node->text_len++;
}

// 재귀적 노드 메모리 해제
static void free_editor_node_recursive(EditorNode* node) {
    if (!node) return;

    // 자식 슬롯 해제 (분자/분모, 밑/지수 등)
    for (int i = 0; i < node->child_count; i++) {
        if (node->children[i]) {
            free_editor_node_recursive(node->children[i]);
        }
    }

    // 오른쪽 형제 노드 연쇄 해제
    if (node->next) {
        free_editor_node_recursive(node->next);
    }

    if (node->text) {
        free(node->text);
    }
    free(node);
}

// 형제 노드 연결 리스트의 시작점(Head) 찾기
static EditorNode* get_head_sibling(EditorNode* node) {
    if (!node) return NULL;
    while (node->prev) {
        node = node->prev;
    }
    return node;
}

// 노드 A 바로 오른쪽(next)에 노드 B 끼워 넣기
static void insert_node_after(EditorNode* target, EditorNode* new_node) {
    if (!target || !new_node) return;

    new_node->parent = target->parent;
    new_node->prev = target;
    new_node->next = target->next;

    if (target->next) {
        target->next->prev = new_node;
    }
    target->next = new_node;
}

// 노드 A(old_node) -> B(new_node), 공백 노드에 뭘 채워넣을때 사용
static void replace_node_in_place(EditorNode* old_node, EditorNode* new_node) {
    if (!old_node || !new_node) return;

    new_node->parent = old_node->parent; 
    new_node->prev = old_node->prev;
    new_node->next = old_node->next;

    if (old_node->prev) old_node->prev->next = new_node;
    if (old_node->next) old_node->next->prev = new_node;

    // 지우려는 노드가 그리스 문자/ 대형 연산자일때 심볼 통쨰로 지우는 분기
    replace_parent_slot_ptr(old_node->parent, old_node, new_node);

    old_node->next = NULL; // 연쇄 해제 방지
    free_editor_node_recursive(old_node);
}

//심볼 치환 함수
static int check_and_transform_keyword(EditorState* state, EditorNode* node) {
    if (!node || node->type != ED_NODE_TEXT || node->cursor_offset <= 0) return 0;

    int end = node->cursor_offset;
    int start = end;
    while (start > 0 && (isalpha((unsigned char)node->text[start - 1]) || node->text[start - 1] == '_')) {
        start--;
    }

    int word_len = end - start;
    if (word_len < 2 || word_len > 15) return 0;

    char word[16] = { 0 };
    memcpy(word, node->text + start, word_len);

    // 1순위: 그리스 문자/상수 기호
    const SymbolSpec* sym_spec = find_greek_symbol(word);
    if (sym_spec) {
        memmove(node->text + start, node->text + end, node->text_len - end + 1);
        node->text_len -= word_len;
        node->cursor_offset = start;

        EditorNode* sym_node = create_editor_node(ED_NODE_SYMBOL);
        if (!sym_node) return 0;
        strcpy_s(sym_node->text, sym_node->text_cap, sym_spec->keyword);
        sym_node->text_len = word_len;

        if (node->text_len == 0) replace_node_in_place(node, sym_node);
        else insert_node_after(node, sym_node);

        state->current = sym_node;
        return 1;
    }

    // 2순위: 대형 2D 수식 구조
    const StructCmdSpec* cmd_spec = find_struct_cmd(word);
    if (cmd_spec) {
        memmove(node->text + start, node->text + end, node->text_len - end + 1);
        node->text_len -= word_len;
        node->cursor_offset = start;

        EditorNode* st_node = create_struct_node(cmd_spec->target_type, cmd_spec->slot_count);
        if (!st_node) return 0;

        if (node->text_len == 0) replace_node_in_place(node, st_node);
        else insert_node_after(node, st_node);

        state->current = st_node->children[0]; // 첫 번째 빈칸으로 커서 진입
        return 1;
    }

    return 0;
}

// 대형 연산자 생성시 자식 노드 슬롯의 시작주소를 보존하는 함수
static void replace_parent_slot_ptr(EditorNode* parent, EditorNode* old_child, EditorNode* new_child) {
    if (!parent) return;
    for (int i = 0; i < parent->child_count; i++) {
        if (parent->children[i] == old_child) {
            parent->children[i] = new_child;
            break;
        }
    }
}

// 구조 노드(분수, 루트, 시그마, 정적분 등)를 안전하게 제거하고 커서를 앞 노드로 복구
static void delete_struct_node(EditorState* state, EditorNode* target) {
    if (!state || !target) return;

    if (target->prev) {
        EditorNode* prev_node = target->prev;
        prev_node->next = target->next;
        if (target->next) target->next->prev = prev_node;
        target->next = NULL;
        free_editor_node_recursive(target);

        state->current = prev_node;
        if (prev_node->type == ED_NODE_TEXT && prev_node->text_len == 0 &&
            !prev_node->prev && !prev_node->next) {
            EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
            if (ph) {
                replace_node_in_place(prev_node, ph);
                prev_node = ph;
            }
        }
        state->current = prev_node;
        if (prev_node->type == ED_NODE_TEXT) {
            prev_node->cursor_offset = prev_node->text_len;
        }

    }
    else if (target->next) {
        EditorNode* next_node = target->next;

        replace_parent_slot_ptr(target->parent, target, next_node);
        next_node->prev = NULL;
        target->next = NULL;
        free_editor_node_recursive(target);

        state->current = next_node;
        if (state->current->type == ED_NODE_TEXT) {
            state->current->cursor_offset = 0;
        }
    }
    else {
        // 해당 줄(또는 루트)의 유일한 노드였다면 빈칸(□)으로 복원
        EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
        replace_node_in_place(target, ph);
        state->current = ph;
    }
}

// '^' 입력 시 직전 항(변수, 숫자, 심볼, 괄호 등)을 밑(children[0])으로 흡수하고 커서를 지수(children[1])로 이동
static void insert_pow_with_base(EditorState* state) {
    if (!state || !state->current) return;
    EditorNode* cur = state->current;

    // Case 1: 텍스트 노드 내부에서 커서 바로 앞의 토큰(변수 또는 숫자)을 떼어내 밑으로 설정
    if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
        int end = cur->cursor_offset;
        int start = end;
        char last_ch = cur->text[end - 1];

        if (isalpha((unsigned char)last_ch)) {
            // 예: "2x"에서 '^' 입력 시 "x"만 밑으로 분리 (2 * x^2)
            while (start > 0 && isalpha((unsigned char)cur->text[start - 1])) start--;
        }
        else if (isdigit((unsigned char)last_ch)) {
            // 예: "3+10"에서 '^' 입력 시 "10"을 밑으로 분리
            while (start > 0 && (isdigit((unsigned char)cur->text[start - 1]) || cur->text[start - 1] == '.')) start--;
        }

        if (start < end) {
            EditorNode* pow_node = create_struct_node(ED_NODE_POW, 2);
            if (!pow_node) return;
            free_editor_node_recursive(pow_node->children[0]); // 기본 빈칸 해제 후 실제 밑 노드 연결

            // 1-A. 텍스트 노드 전체가 밑이 되는 경우 (예: "x"만 입력 후 '^')
            if (start == 0 && end == cur->text_len) {
                EditorNode* parent = cur->parent;
                EditorNode* prev = cur->prev;
                EditorNode* next = cur->next;

                pow_node->parent = parent;
                pow_node->prev = prev;
                pow_node->next = next;
                if (prev) prev->next = pow_node;
                if (next) next->prev = pow_node;
                replace_parent_slot_ptr(parent, cur, pow_node);

                cur->parent = pow_node;
                cur->prev = NULL;
                cur->next = NULL;
                pow_node->children[0] = cur;
            }
            // 1-B. 앞부분이 남는 경우 (예: "2x" -> "2"는 남기고 "x"만 분리)
            else {
                int base_len = end - start;
                EditorNode* base_node = create_editor_node(ED_NODE_TEXT);
                for (int i = 0; i < base_len; i++) {
                    text_node_insert_char(base_node, cur->text[start + i]);
                }
                base_node->parent = pow_node;
                pow_node->children[0] = base_node;

                // 기존 텍스트 노드에서 분리된 부분 제거
                memmove(cur->text + start, cur->text + end, cur->text_len - end + 1);
                cur->text_len -= base_len;
                cur->cursor_offset = start;

                insert_node_after(cur, pow_node);
            }

            state->current = pow_node->children[1]; // 지수 칸으로 커서 직행
            return;
        }
    }

    // Case 2: 직전 노드가 심볼(\alpha)이나 괄호((x+1)) 등 완성된 단일 노드인 경우 통째로 밑으로 흡수
    EditorNode* target = NULL;
    if (cur->type == ED_NODE_SYMBOL || (cur->type != ED_NODE_ROOT && cur->type != ED_NODE_PLACEHOLDER && cur->type != ED_NODE_TEXT)) {
        target = cur;
    }
    else if (cur->type == ED_NODE_TEXT && cur->cursor_offset == 0 && cur->prev) {
        target = cur->prev;
    }
    if (target && target->type != ED_NODE_PLACEHOLDER) {
        EditorNode* pow_node = create_struct_node(ED_NODE_POW, 2);
        if (!pow_node) return;
        free_editor_node_recursive(pow_node->children[0]);

        EditorNode* parent = target->parent;
        EditorNode* prev = target->prev;
        EditorNode* next = target->next;

        pow_node->parent = parent;
        pow_node->prev = prev;
        pow_node->next = next;
        if (prev) prev->next = pow_node;
        if (next) next->prev = pow_node;
        replace_parent_slot_ptr(parent, target, pow_node);

        target->parent = pow_node;
        target->prev = NULL;
        target->next = NULL;
        pow_node->children[0] = target;

        state->current = pow_node->children[1]; // 지수 칸으로 커서 직행
        return;
    }

    // Case 3: 앞에 아무것도 없는 맨 앞이나 빈칸에서 '^'를 누른 경우 기존처럼 빈 슬롯 2개 생성
    editor_insert_struct(state, ED_NODE_POW);
}
static void text_node_insert_char_raw(EditorNode* node, char ch) { text_node_insert_char(node, ch); }
static void insert_plain_char(EditorState* state, char ch) {
    EditorNode* cur = state->current;

    if (cur->type == ED_NODE_PLACEHOLDER) {
        EditorNode* text_node = create_editor_node(ED_NODE_TEXT);
        text_node_insert_char_raw(text_node, ch);
        replace_node_in_place(cur, text_node);
        state->current = text_node;
        check_and_transform_keyword(state, text_node);
        return;
    }

    if (cur->type == ED_NODE_TEXT) {
        text_node_insert_char_raw(cur, ch);
        check_and_transform_keyword(state, cur);
        return;
    }

    EditorNode* txt = create_editor_node(ED_NODE_TEXT);
    if (!txt) return;
    text_node_insert_char_raw(txt, ch);
    insert_node_after(cur, txt);
    state->current = txt;
    check_and_transform_keyword(state, txt);
}
static int is_at_term_start(const EditorState* state) {
    if (!state || !state->current) return 0;
    const EditorNode* cur = state->current;

    // 1. 빈 슬롯의 맨 앞인 경우
    if (cur->type == ED_NODE_PLACEHOLDER && cur->prev == NULL) {
        return 1;
    }

    // 2. 텍스트 노드에서 공백을 건너뛴 직전 문자가 '=', '+', '-', '(', ',' 인 경우
    if (cur->type == ED_NODE_TEXT) {
        int idx = cur->cursor_offset - 1;
        while (idx >= 0 && cur->text[idx] == ' ') idx--;
        if (idx < 0) return (cur->prev == NULL); // 텍스트 맨 앞(앞 노드 없음)

        char prev_ch = cur->text[idx];
        return (prev_ch == '=' || prev_ch == '+' || prev_ch == '-' ||
            prev_ch == '(' || prev_ch == ',');
    }

    return 0;
}

// 방향키 및 삭제 키 기본 이동 골격
static void handle_key_left(EditorState* state) {
    EditorNode* cur = state->current;
    // 1. 텍스트 노드 내부라면 오프셋만 왼쪽으로 이동
    if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
        cur->cursor_offset--;
    }
    // 2. 구조 노드 자체(탈출 직후 위치)에 있다면 마지막 슬롯의 끝으로 재진입
    else if (cur->child_count > 0 && cur->children[0] != NULL) {
        int last_idx = 0;
        while (last_idx + 1 < cur->child_count && cur->children[last_idx + 1] != NULL) {
            last_idx++;
        }
        EditorNode* target = cur->children[last_idx];
        while (target && target->next) {
            target = target->next;
        }
        state->current = target;
        if (target && target->type == ED_NODE_TEXT) {
            target->cursor_offset = target->text_len;
        }
    }
    // 3. 왼쪽 형제 노드가 있다면 그 노드의 끝으로 이동
    else if (cur->prev) {
        state->current = cur->prev;
        if (state->current->type == ED_NODE_TEXT) {
            state->current->cursor_offset = state->current->text_len;
        }
    }
    // 4. 구조 노드 안쪽 슬롯에 들어있을 때 이전 슬롯으로 이동
    else if (cur->parent && cur->parent->type != ED_NODE_ROOT) {
        EditorNode* head = get_head_sibling(cur);
        int moved = 0;
        for (int i = 1; i < cur->parent->child_count && cur->parent->children[i] != NULL; i++) {
            if (cur->parent->children[i] == head) {
                EditorNode* prev_slot = cur->parent->children[i - 1];
                while (prev_slot && prev_slot->next) prev_slot = prev_slot->next;
                state->current = prev_slot;
                if (prev_slot->type == ED_NODE_TEXT) prev_slot->cursor_offset = prev_slot->text_len;
                // 상위 슬롯으로 빠져나갈 때 임시 빈 TEXT 노드 정리
                if (cur->type == ED_NODE_TEXT && cur->text_len == 0) {
                    unlink_empty_text_with_next(cur);
                }
                moved = 1;
                break;
            }
        }
        // 5. 첫 번째 슬롯(children[0]) 맨 앞이었다면 구조 노드 바깥 왼쪽으로 탈출
        if (!moved) {
            if (cur->parent->prev) {
                state->current = cur->parent->prev;
                if (state->current->type == ED_NODE_TEXT) {
                    state->current->cursor_offset = state->current->text_len;
                }
            }
            else {
                // 왼쪽 형제가 없으면 구조 노드 바로 앞에 임시 빈 TEXT 노드 삽입
                EditorNode* lead = create_editor_node(ED_NODE_TEXT);
                if (lead) {
                    insert_node_before(cur->parent, lead);
                    state->current = lead;
                }
            }
        }
    }
    // 6. 루트 맨 앞이 심볼(\pi 등)인 경우에도 심볼 앞으로 이동 가능하게 처리
    else if (cur->type == ED_NODE_SYMBOL && !cur->prev) {
        EditorNode* lead = create_editor_node(ED_NODE_TEXT);
        if (lead) {
            insert_node_before(cur, lead);
            state->current = lead;
        }
    }
}
static void handle_key_right(EditorState* state) {
    EditorNode* cur = state->current;
    // 1. 텍스트 노드 내부라면 오프셋만 오른쪽으로 이동
    if (cur->type == ED_NODE_TEXT && cur->cursor_offset < cur->text_len) {
        cur->cursor_offset++;
    }
    // 2. 오른쪽 형제 노드가 있다면 이동 (구조 노드면 첫 슬롯 진입)
    else if (cur->next) {
        EditorNode* next_node = cur->next;
        if (next_node->child_count > 0 && next_node->children[0] != NULL) {
            state->current = next_node->children[0];
        }
        else {
            state->current = next_node;
        }
        if (state->current->type == ED_NODE_TEXT) {
            state->current->cursor_offset = 0;
        }
        // 임시 빈 TEXT 노드를 오른쪽으로 빠져나갈 때 정리
        if (cur->type == ED_NODE_TEXT && cur->text_len == 0) {
            unlink_empty_text_with_next(cur);
        }
    }
    // 3. 구조 노드 내부에서 다음 칸으로 이동, 마지막 칸 끝이면 구조 바깥으로 탈출
    else if (cur->parent && cur->parent->type != ED_NODE_ROOT) {
        EditorNode* head = get_head_sibling(cur);
        int moved = 0;
        for (int i = 0; i < cur->parent->child_count - 1; i++) {
            if (cur->parent->children[i] == head && cur->parent->children[i + 1]) {
                state->current = cur->parent->children[i + 1];
                if (state->current->type == ED_NODE_TEXT) state->current->cursor_offset = 0;
                moved = 1;
                break;
            }
        }
        if (!moved) {
            state->current = cur->parent;
        }
    }
}
static void handle_key_backspace(EditorState* state) {
    EditorNode* cur = state->current;

    // 1. 일반 텍스트 내부 글자 삭제
    if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
        memmove(cur->text + cur->cursor_offset - 1,
            cur->text + cur->cursor_offset,
            cur->text_len - cur->cursor_offset + 1);
        cur->text_len--;
        cur->cursor_offset--;

        if (cur->text_len == 0) {
            if (cur->prev) {
                EditorNode* target = cur->prev;
                target->next = cur->next;
                if (cur->next) cur->next->prev = target;
                cur->next = NULL;
                free_editor_node_recursive(cur);
                state->current = target;
                if (target->type == ED_NODE_TEXT) target->cursor_offset = target->text_len;
            }
            else {
                EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
                replace_node_in_place(cur, ph);
                state->current = ph;
            }
        }
    }

    // 2. 커서가 구조 노드(분수, 시그마, 정적분 등) 바로 뒤에 있을 때
    else if (cur->type != ED_NODE_ROOT && (cur->children[0] != NULL || cur->type == ED_NODE_SYMBOL)) { delete_struct_node(state, cur); }

    // 3. 텍스트 맨 앞(offset == 0)이나 빈칸에서 왼쪽 형제가 구조 노드일 때
    else if ((cur->type == ED_NODE_TEXT && cur->cursor_offset == 0 && cur->prev) ||
        (cur->type == ED_NODE_PLACEHOLDER && cur->prev)) {
        if (cur->prev->children[0] != NULL) {delete_struct_node(state, cur->prev); }
        else if (cur->prev->type == ED_NODE_SYMBOL) { delete_struct_node(state, cur->prev); }
    }

    // 4. 대형 연산자를 막 생성한 직후(첫 빈칸 안)에서 바로 백스페이스를 눌렀을 때 취소 삭제
    else if (cur->type == ED_NODE_PLACEHOLDER && !cur->prev && !cur->next &&
        cur->parent && cur->parent->type != ED_NODE_ROOT) {
        int all_empty = 1;
        for (int i = 0; i < cur->parent->child_count && cur->parent->children[i] != NULL; i++) {
            EditorNode* slot = cur->parent->children[i];
            if (slot->type != ED_NODE_PLACEHOLDER || slot->next != NULL) {
                all_empty = 0;
                break;
            }
        }
        if (all_empty) {
            delete_struct_node(state, cur->parent);
        }
    }
}

// 노드 target 바로 왼쪽(prev)에 new_node 삽입 (슬롯 첫 노드면 부모 children 포인터 갱신)
static void insert_node_before(EditorNode* target, EditorNode* new_node) {
    if (!target || !new_node) return;

    new_node->parent = target->parent;
    new_node->prev = target->prev;
    new_node->next = target;

    if (target->prev) {
        target->prev->next = new_node;
    }
    else {
        replace_parent_slot_ptr(target->parent, target, new_node);
    }
    target->prev = new_node;
}

// 커서가 벗어날 때 next가 있는 임시 빈 TEXT 노드를 안전하게 제거
static void unlink_empty_text_with_next(EditorNode* node) {
    if (!node || node->type != ED_NODE_TEXT || node->text_len != 0 || !node->next) return;

    EditorNode* next_node = node->next;
    next_node->prev = node->prev;

    if (node->prev) {
        node->prev->next = next_node;
    }
    else {
        replace_parent_slot_ptr(node->parent, node, next_node);
    }
    node->next = NULL; // 연쇄 해제 방지
    free_editor_node_recursive(node);
}

// 커서 바로 앞의 문자 1개 삭제
static void text_node_delete_char_before(EditorNode* node) {
    if (!node || node->type != ED_NODE_TEXT || node->cursor_offset <= 0) return;

    memmove(node->text + node->cursor_offset - 1,
        node->text + node->cursor_offset,
        node->text_len - node->cursor_offset + 1);

    node->cursor_offset--;
    node->text_len--;
}
static void collect_cursor_stops(const EditorNode* node, double* cur_x, int y_tier,
    CursorStop* stops, int* count, int max_stops) {
    if (!node || *count >= max_stops) return;
    if (node->type == ED_NODE_PLACEHOLDER) {
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.6, y_tier };
        }
        *cur_x += 1.2;
    }
    else if (node->type == ED_NODE_TEXT) {
        for (int i = 0; i <= node->text_len; i++) {
            if (*count < max_stops) {
                stops[(*count)++] = (CursorStop){ (EditorNode*)node, i, *cur_x + (double)i, y_tier };
            }
        }
        *cur_x += (node->text_len > 0) ? (double)node->text_len : 0.5;
    }
    else if (node->type == ED_NODE_SYMBOL) {
        *cur_x += 1.5;
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x, y_tier };
        }
    }
    else if (node->type == ED_NODE_FRAC) {
        double start_x = *cur_x;
        double top_x = start_x, bot_x = start_x;
        collect_cursor_stops(node->children[0], &top_x, y_tier + 1, stops, count, max_stops);
        collect_cursor_stops(node->children[1], &bot_x, y_tier - 1, stops, count, max_stops);
        *cur_x = (top_x > bot_x) ? top_x : bot_x;
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.2, y_tier };
        }
        *cur_x += 0.4;
    }
    else if (node->type == ED_NODE_POW || node->type == ED_NODE_NTHROOT) {
        collect_cursor_stops(node->children[0], cur_x, y_tier, stops, count, max_stops);
        collect_cursor_stops(node->children[1], cur_x, y_tier + 1, stops, count, max_stops);
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.2, y_tier };
        }
        *cur_x += 0.4;
    }
    else if (node->type == ED_NODE_INT || node->type == ED_NODE_SUM || node->type == ED_NODE_PROD) {
        *cur_x += 1.2; // 기호 폭
        double sub_x = *cur_x, sup_x = *cur_x;
        collect_cursor_stops(node->children[0], &sub_x, y_tier - 1, stops, count, max_stops);
        collect_cursor_stops(node->children[1], &sup_x, y_tier + 1, stops, count, max_stops);
        *cur_x = (sub_x > sup_x) ? sub_x : sup_x;
        collect_cursor_stops(node->children[2], cur_x, y_tier, stops, count, max_stops);
        if (node->children[3]) {
            *cur_x += 0.8; // 'd' 기호
            collect_cursor_stops(node->children[3], cur_x, y_tier, stops, count, max_stops);
        }
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.2, y_tier };
        }
        *cur_x += 0.4;
    }
    else if (node->type == ED_NODE_PIECEWISE) {
        double start_x = *cur_x + 0.8;
        double max_row_x = start_x;
        int rows = node->child_count / 2;
        for (int r = 0; r < rows; r++) {
            double row_x = start_x;
            int row_tier = (r == 0) ? (y_tier + 1) : ((r == rows - 1) ? (y_tier - 1) : y_tier);
            collect_cursor_stops(node->children[r * 2], &row_x, row_tier, stops, count, max_stops);
            row_x += 0.6;
            collect_cursor_stops(node->children[r * 2 + 1], &row_x, row_tier, stops, count, max_stops);
            if (row_x > max_row_x) max_row_x = row_x;
        }
        *cur_x = max_row_x;
        if (*count < max_stops) stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.2, y_tier };
        *cur_x += 0.4;
    }
    else {
        // 일반 1~3슬롯 구조 노드 (SQRT, PAREN, ABS, INV, LOGBASE, DIFF, LIM 등)
        *cur_x += 1.0;
        for (int i = 0; i < node->child_count && node->children[i] != NULL; i++) {
            int sub_tier = (node->type == ED_NODE_LIM && i == 0) ? (y_tier - 1) : y_tier;
            collect_cursor_stops(node->children[i], cur_x, sub_tier, stops, count, max_stops);
            *cur_x += 0.4;
        }
        if (*count < max_stops) {
            stops[(*count)++] = (CursorStop){ (EditorNode*)node, 0, *cur_x + 0.2, y_tier };
        }
        *cur_x += 0.4;
    }
    if (node->next) {
        collect_cursor_stops(node->next, cur_x, y_tier, stops, count, max_stops);
    }
}

// 슬롯의 개수를 능동적으로 결정하는 내부 헬퍼
static int get_default_slot_count(ENType type) {
    switch (type) {
    case ED_NODE_FRAC: case ED_NODE_POW: case ED_NODE_NTHROOT: case ED_NODE_LOGBASE:
    case ED_NODE_INDEF_INT: case ED_NODE_RESTRICTED: return 2;
    case ED_NODE_DIFF: case ED_NODE_LIM: case ED_NODE_SUM:case ED_NODE_PROD: return 3;
    case ED_NODE_INT: return 4;
    default: return 1; }
}

// 문자열 버퍼에 안전하게 이어 붙이는 내부 헬퍼
static void ed_append_str(char* buf, size_t buf_size, const char* str) {
    if (!buf || !str || buf_size == 0) return;
    size_t cur_len = strlen(buf);
    if (cur_len < buf_size - 1) {
        strncat_s(buf, buf_size, str, _TRUNCATE);
    }
}

// 괄호 자동 완성 헬퍼
static int is_simple_number_or_single_var(const char* s, int len) {
    if (!s || len <= 0) return 0;
    if (len == 1 && isalpha((unsigned char)s[0])) return 1;
    int has_digit = 0;
    for (int i = 0; i < len; i++) {
        if (isdigit((unsigned char)s[i])) has_digit = 1;
        else if (s[i] != '.') return 0;
    }
    return has_digit;
}
static int node_needs_pow_base_parens(const EditorNode* base) {
    if (!base) return 0;
    if (base->next == NULL) {
        if (base->type == ED_NODE_PLACEHOLDER ||
            base->type == ED_NODE_SYMBOL ||
            base->type == ED_NODE_PAREN ||
            base->type == ED_NODE_ABS) {
            return 0; // 이미 시각적으로 묶였거나 단일 기호/빈칸
        }
        if (base->type == ED_NODE_TEXT) {
            return !is_simple_number_or_single_var(base->text, base->text_len);
        }
        return 1; // FRAC, POW, SQRT 등
    }
    return 1; // 여러 노드가 이어진 복합식
}
static void insert_auto_paren(EditorState* state) {
    if (!state || !state->current) return;
    EditorNode* paren_node = create_struct_node(ED_NODE_PAREN, 1);
    if (!paren_node) return;

    EditorNode* cur = state->current;
    if (cur->type == ED_NODE_PLACEHOLDER ||
        (cur->type == ED_NODE_TEXT && cur->text_len == 0 && cur->next)) {
        replace_node_in_place(cur, paren_node);
    }
    else if (cur->type == ED_NODE_TEXT) {
        if (cur->cursor_offset == 0) {
            insert_node_before(cur, paren_node);
        }
        else if (cur->cursor_offset == cur->text_len) {
            insert_node_after(cur, paren_node);
        }
        else {
            // 텍스트 중간에서 '(' 입력 시 좌/우 분할
            int split = cur->cursor_offset;
            EditorNode* right_txt = create_editor_node(ED_NODE_TEXT);
            if (!right_txt) {
                free_editor_node_recursive(paren_node);
                return;
            }
            for (int i = split; i < cur->text_len; i++) {
                text_node_insert_char(right_txt, cur->text[i]);
            }
            right_txt->cursor_offset = 0;
            cur->text[split] = '\0';
            cur->text_len = split;
            insert_node_after(cur, paren_node);
            insert_node_after(paren_node, right_txt);
        }
    }
    else {
        insert_node_after(cur, paren_node);
    }

    state->current = paren_node->children[0];
}
static int handle_close_paren(EditorState* state) {
    if (!state || !state->current) return 0;
    EditorNode* p = state->current;

    if (p->type == ED_NODE_TEXT && p->cursor_offset < p->text_len) {
        return 0;
    }

    // 현재 슬롯 끝에서 상위 노드로 올라가며 가장 가까운 ED_NODE_PAREN 탈출
    // 예: sin(t^2|) 상태에서 ')' 입력 시 바로 sin(t^2)| 로 이동
    while (p && p->parent && p->parent->type != ED_NODE_ROOT) {
        if (p->next != NULL) break;

        if (p->parent->type == ED_NODE_PAREN) {
            EditorNode* paren_node = p->parent;
            if (p->type == ED_NODE_TEXT && p->text_len == 0 && p->prev) {
                p->prev->next = NULL;
                p->next = NULL;
                free_editor_node_recursive(p);
            }
            state->current = paren_node;
            return 1;
        }

        int last_idx = p->parent->child_count - 1;
        if (last_idx >= 0 && p->parent->children[last_idx] == get_head_sibling(p)) {
            p = p->parent;
        }
        else {
            break;
        }
    }
    return 0;
}

// 재귀 순회하며 커서('|')와 빈칸('\square')이 포함된 LaTeX 생성
static void serialize_node_to_latex(const EditorState* state, const EditorNode* node, char* buf, size_t buf_size) {
    if (!node) return;

    // 1. 빈칸(Placeholder) 처리
    if (node->type == ED_NODE_PLACEHOLDER) {
        if (state->current == node) {
            ed_append_str(buf, buf_size, "[|]"); // 현재 커서가 들어간 빈칸
        }
        else {
            ed_append_str(buf, buf_size, "[]");  // 아직 비어있는 일반 빈칸
        }
    }
    // 2. 일반 텍스트(숫자, 변수, 연산자) 처리 -> 커서 오프셋 위치에 '|' 삽입
    else if (node->type == ED_NODE_TEXT) {
        int is_cur = (state->current == node);
        char temp[2] = { 0, 0 };

        for (int i = 0; i <= node->text_len; i++) {
            if (is_cur && i == node->cursor_offset) {
                ed_append_str(buf, buf_size, "|");
            }
            if (i < node->text_len) {
                temp[0] = node->text[i];
                ed_append_str(buf, buf_size, temp);
            }
        }
    }
    // 3. 구조 노드 처리 (분수, 거듭제곱, 제곱근, 괄호, 심볼)
    else if (node->type == ED_NODE_FRAC) {
        ed_append_str(buf, buf_size, "\\frac{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}");
        if (state->current == node) ed_append_str(buf, buf_size, "|"); // 구조 바로 뒤 커서
    }
    else if (node->type == ED_NODE_POW) {
        int wrap = node_needs_pow_base_parens(node->children[0]);
        ed_append_str(buf, buf_size, wrap ? "{\\left(" : "{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, wrap ? "\\right)}^{" : "}^{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_SQRT) {
        ed_append_str(buf, buf_size, "\\sqrt{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_PAREN) {
        ed_append_str(buf, buf_size, "\\left(");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_SYMBOL) {
        const SymbolSpec* spec = find_greek_symbol(node->text);
        ed_append_str(buf, buf_size, spec ? spec->latex_str : node->text);
        ed_append_str(buf, buf_size, " ");  // 커서 위치와 상관없이 항상 명령어 뒤에 공백 1칸 확보
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_ABS) {
        ed_append_str(buf, buf_size, "\\left| ");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, " \\right|");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_INV) {
        ed_append_str(buf, buf_size, "f^{-1}\\left(");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_NTHROOT) {
        ed_append_str(buf, buf_size, "\\sqrt[");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "]{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_LOGBASE) {
        ed_append_str(buf, buf_size, "\\log_{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}\\left(");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_INDEF_INT) {
        ed_append_str(buf, buf_size, "\\int ");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, " \\, d");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_DIFF) {
        ed_append_str(buf, buf_size, "\\frac{d^{");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, "}}{d");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "^{");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, "}}\\left(");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_LIM) {
        ed_append_str(buf, buf_size, "\\lim_{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, " \\to ");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}\\left(");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_SUM) {
        ed_append_str(buf, buf_size, "\\sum_{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}^{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}\\left(");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_PROD) {
        ed_append_str(buf, buf_size, "\\prod_{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}^{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "}\\left(");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
        }
    else if (node->type == ED_NODE_INT) {
        ed_append_str(buf, buf_size, "\\int_{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}^{");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "} ");
        serialize_node_to_latex(state, node->children[2], buf, buf_size);
        ed_append_str(buf, buf_size, " \\, d");
        serialize_node_to_latex(state, node->children[3], buf, buf_size);
        if (state->current == node) ed_append_str(buf, buf_size, "|");
    }
    else if (node->type == ED_NODE_RESTRICTED) {
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, " \\; \\left(");
        serialize_node_to_latex(state, node->children[1], buf, buf_size);
        ed_append_str(buf, buf_size, "\\right)");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
        }
    else if (node->type == ED_NODE_PIECEWISE) {
        int rows = node->child_count / 2;
        if (rows < 2) rows = 2;

        ed_append_str(buf, buf_size, "\\left\\{ \\substack{ ");
        for (int r = 0; r < rows; r++) {
            if (r > 0) ed_append_str(buf, buf_size, " \\\\ ");
            serialize_node_to_latex(state, node->children[r * 2], buf, buf_size);
            ed_append_str(buf, buf_size, " \\; \\left(");
            serialize_node_to_latex(state, node->children[r * 2 + 1], buf, buf_size);
            ed_append_str(buf, buf_size, "\\right)");
        }
        ed_append_str(buf, buf_size, " } \\right.");
        if (state->current == node) ed_append_str(buf, buf_size, "|");
        }
    if (node->next) serialize_node_to_latex(state, node->next, buf, buf_size);
}

// 모듈 1A 전달용 일반 수식 문자열 생성 (빈칸이 하나라도 있으면 0 반환)
static int serialize_node_to_plain(const EditorNode* node, char* buf, size_t buf_size) {
    if (!node) return 1;
    if (node->type == ED_NODE_PLACEHOLDER) {
        return 0; // 미완성 빈칸 발견 -> 수식 확정 불가
    }
    else if (node->type == ED_NODE_TEXT) {
        ed_append_str(buf, buf_size, node->text);
    }
    else if (node->type == ED_NODE_FRAC) {
        ed_append_str(buf, buf_size, "frac(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_POW) {
        ed_append_str(buf, buf_size, "(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")^(");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_SQRT) {
        ed_append_str(buf, buf_size, "sqrt(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_PAREN) {
        ed_append_str(buf, buf_size, "(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_SYMBOL) {
        const SymbolSpec* spec = find_greek_symbol(node->text);
        ed_append_str(buf, buf_size, spec ? spec->plain_str : node->text);
    }
    else if (node->type == ED_NODE_ABS) {
        ed_append_str(buf, buf_size, "abs(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_INV) {
        ed_append_str(buf, buf_size, "inv(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_NTHROOT) {
        ed_append_str(buf, buf_size, "((");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")^(1/(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")))");
    }
    else if (node->type == ED_NODE_LOGBASE) {
        ed_append_str(buf, buf_size, "logbase(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_INDEF_INT) {
        ed_append_str(buf, buf_size, "indef_int(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_DIFF) {
        ed_append_str(buf, buf_size, "diff(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[2], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_LIM) {
        ed_append_str(buf, buf_size, "lim(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[2], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_SUM) {
        char lower_buf[128] = { 0 };
        if (!serialize_node_to_plain(node->children[0], lower_buf, sizeof(lower_buf))) return 0;
        char* eq = strchr(lower_buf, '=');
        ed_append_str(buf, buf_size, "sum(");
        if (eq) {
            *eq = '\0';
            ed_append_str(buf, buf_size, lower_buf);
            ed_append_str(buf, buf_size, ", ");
            ed_append_str(buf, buf_size, eq + 1);
        }
        else {
            ed_append_str(buf, buf_size, "k, ");
            ed_append_str(buf, buf_size, lower_buf);
        }
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[2], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_PROD) {
        char lower_buf[128] = { 0 };
        if (!serialize_node_to_plain(node->children[0], lower_buf, sizeof(lower_buf))) return 0;
        char* eq = strchr(lower_buf, '=');
        ed_append_str(buf, buf_size, "prod(");
        if (eq) {
            *eq = '\0';
            ed_append_str(buf, buf_size, lower_buf);
            ed_append_str(buf, buf_size, ", ");
            ed_append_str(buf, buf_size, eq + 1);
        }
        else {
            ed_append_str(buf, buf_size, "k, ");
            ed_append_str(buf, buf_size, lower_buf);
        }
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[2], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
        }
    else if (node->type == ED_NODE_INT) {
        ed_append_str(buf, buf_size, "int(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[2], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[3], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_RESTRICTED) {
        ed_append_str(buf, buf_size, "restrict(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ", ");
        if (!serialize_node_to_plain(node->children[1], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
    }
    else if (node->type == ED_NODE_PIECEWISE) {
        ed_append_str(buf, buf_size, "piecewise(");
        for (int i = 0; i < node->child_count; i++) {
            if (i > 0) ed_append_str(buf, buf_size, ", ");
            if (!serialize_node_to_plain(node->children[i], buf, buf_size)) return 0;
        }
        ed_append_str(buf, buf_size, ")");
    }
    if (node->next) {
        return serialize_node_to_plain(node->next, buf, buf_size);
    }
    return 1;
}

#pragma endregion

#pragma region 수식 편집부 (생성, 삽입, 커서 이동, 직렬화)

EditorState* editor_create(void) {
    EditorState* state = (EditorState*)calloc(1, sizeof(EditorState));
    if (!state) return NULL;

    EditorNode* root = create_editor_node(ED_NODE_ROOT);
    EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
    if (!root || !ph) {
        free(root);
        free(ph);
        free(state);
        return NULL;
    }

    ph->parent = root;
    root->children[0] = ph;
    root->child_count = 1; 
    state->root = root;

    state->current = ph;
    return state;
}

void editor_free(EditorState* state) {
    if (!state) return;
    if (state->root) {
        free_editor_node_recursive(state->root);
    }
    free(state);
}

// 일반 문자/숫자/연산자 입력 처리
void editor_insert_piecewise(EditorState* state, int pieces) {
    if (!state || !state->current) return;
    if (pieces < 2) pieces = 2;
    if (pieces > 4) pieces = 4;

    EditorNode* cur = state->current;
    EditorNode* pw_node = create_struct_node(ED_NODE_PIECEWISE, pieces * 2);
    if (!pw_node) return;

    if (cur->type == ED_NODE_PLACEHOLDER) replace_node_in_place(cur, pw_node);
    else insert_node_after(cur, pw_node);

    state->current = pw_node->children[0];
}
void editor_insert_char(EditorState* state, char ch) {
    if (!state || !state->current) return;
    // LaTeX 수식 파서를 깨뜨리는 예약 특수문자(#, $, %, &, ~, \, {, }) 입력 차단
    if (ch == '#' || ch == '$' || ch == '%' || ch == '&' ||
        ch == '~' || ch == '\\' || ch == '{' || ch == '}') return;
    EditorNode* cur = state->current;
   
    // 함수 분기 (왼쪽 대괄호에 숫자를 입력시 숫자만큼 조건을 추가하되, 최대 4개까지만)
    if (state->pending_bracket) {
        state->pending_bracket = 0;
        if (ch == '1') { editor_insert_struct(state, ED_NODE_RESTRICTED); return; }
        if (ch >= '2' && ch <= '4') { editor_insert_piecewise(state, ch - '0'); return; }
        insert_plain_char(state, '[');
    }
    if (ch == '[') {
        if (is_at_term_start(state)) {
            state->pending_bracket = 1;
            return;
        }
        // 항 내부에 입력된 '['는 즉시 일반 대괄호로 삽입
        insert_plain_char(state, '[');
        return;
    }
    
    if (ch == '(') { insert_auto_paren(state); return; }
    if (ch == ')') { handle_close_paren(state); return; } // 짝 없는 ')' 무시

    // 0. /, ^를 입력해도 2D 분수 노드 삽입
    if (ch == '/') {editor_insert_struct(state, ED_NODE_FRAC); return; }
    if (ch == '^') { insert_pow_with_base(state); return; }
   
    // 1. 빈칸(Placeholder)에 첫 글자 입력 시
    if (cur->type == ED_NODE_PLACEHOLDER) {
        EditorNode* text_node = create_editor_node(ED_NODE_TEXT);
        text_node_insert_char(text_node, ch);
        replace_node_in_place(cur, text_node);
        state->current = text_node;
        check_and_transform_keyword(state, text_node);
        return;
    }

    // 2. 기존 텍스트 노드에 이어서 입력 시
    if (cur->type == ED_NODE_TEXT) {
        text_node_insert_char(cur, ch);
        check_and_transform_keyword(state, cur);
        return;
    }

    // 3. 심볼(\alpha 등) 또는 구조 노드(x^2, 분수 등) 탈출 직후 이어서 입력 시
    // 오른쪽 형제로 새 TEXT 노드를 생성해 연결
    EditorNode* txt = create_editor_node(ED_NODE_TEXT);
    if (!txt) return;
    text_node_insert_char(txt, ch);
    insert_node_after(cur, txt);
    state->current = txt;
    check_and_transform_keyword(state, txt);
}

// 구조 노드 삽입 (분수, 거듭제곱, 제곱근 등)
void editor_insert_struct(EditorState* state, ENType struct_type) {
    if (!state || !state->current) return;
    if (struct_type == ED_NODE_PIECEWISE) { editor_insert_piecewise(state, 2); return; }

    //슬롯 개수 설정 (분수,지수,분기면 2/ 루트같은 연산자는 1)
    int slot_count = get_default_slot_count(struct_type);

    EditorNode* s_node = create_struct_node(struct_type, slot_count);
    if (!s_node) return;

    EditorNode* cur = state->current;
    if (cur->type == ED_NODE_PLACEHOLDER ||
        (cur->type == ED_NODE_TEXT && cur->text_len == 0 && cur->next)) {
        replace_node_in_place(cur, s_node);
    }
    else {
        insert_node_after(cur, s_node);
    }

    state->current = s_node->children[0];
}

// 방향키 및 삭제 키 기본 이동 골격
void editor_handle_key(EditorState* state, EditorKeyCode key) {
    if (!state || !state->current) return;
    EditorNode* cur = state->current;

    switch (key) {
    case ED_KEY_LEFT: handle_key_left(state); break;
    case ED_KEY_RIGHT: handle_key_right(state); break;
    case ED_KEY_UP:
        // 분모(children[1])에 있을 때 위 방향키 -> 분자(children[0])로 점프
        if (cur->parent && cur->parent->type == ED_NODE_FRAC &&
            cur->parent->children[1] == get_head_sibling(cur)) {
            state->current = cur->parent->children[0];  break;
        }
        else if (cur->parent && cur->parent->type == ED_NODE_PIECEWISE) {
            EditorNode* head = get_head_sibling(cur);
            for (int i = 2; i < cur->parent->child_count; i++) {
                if (cur->parent->children[i] == head) { state->current = cur->parent->children[i - 2]; break; }
            }
        } break;
    case ED_KEY_DOWN:
        // 분자(children[0])에 있을 때 아래 방향키 -> 분모(children[1])로 점프
        if (cur->parent && cur->parent->type == ED_NODE_FRAC &&
            cur->parent->children[0] == get_head_sibling(cur)) {
            state->current = cur->parent->children[1]; break;
        }
        else if (cur->parent && cur->parent->type == ED_NODE_PIECEWISE) {
            EditorNode* head = get_head_sibling(cur);
            for (int i = 0; i + 2 < cur->parent->child_count; i++) {
                if (cur->parent->children[i] == head) { state->current = cur->parent->children[i + 2]; break; }
            }
        } break;

    case ED_KEY_BACKSPACE: handle_key_backspace(state); break;
    default: break;
    }
}
void editor_click_at(EditorState* state, double nx, double ny) {
    if (!state || !state->root || !state->root->children[0]) return;

    CursorStop stops[512];
    int count = 0;
    double total_x = 0.0;

    collect_cursor_stops(state->root->children[0], &total_x, 0, stops, &count, 512);
    if (count == 0 || total_x <= 0.0) return;

    // 클릭된 y 비율을 층위(-1, 0, +1)로 양자화
    int target_tier = 0;
    if (ny > 0.18) target_tier = 1;
    else if (ny < -0.18) target_tier = -1;

    int best_idx = 0;
    double best_dist = 1e9;

    for (int i = 0; i < count; i++) {
        double norm_x = stops[i].x / total_x;
        double dx = norm_x - nx;
        // 수직 층위가 다르면 가중치 페널티를 주어 분자/분모 오선택 방지
        double dy = (double)(stops[i].y_tier - target_tier) * 0.45;
        double dist = dx * dx + dy * dy;

        if (dist < best_dist) {
            best_dist = dist;
            best_idx = i;
        }
    }

    state->current = stops[best_idx].node;
    if (state->current->type == ED_NODE_TEXT) {
        state->current->cursor_offset = stops[best_idx].offset;
    }
}
#pragma endregion

#pragma region 직렬화 엔진 (LaTeX 미리보기 및 IA 전달용 수식 추출)

void editor_to_latex(const EditorState* state, char* out_buf, size_t buf_size) {
    //cf. ast_to_latex: 문법이 완전한 수식에 대해서만 LaTeX코드를 생성할 수 있음
    if (!out_buf || buf_size == 0) return;
    out_buf[0] = '\0';
    if (!state || !state->root || !state->root->children[0]) return;
    serialize_node_to_latex(state, state->root->children[0], out_buf, buf_size);
}

int editor_to_plain_expr(const EditorState* state, char* out_buf, size_t buf_size) {
    if (!out_buf || buf_size == 0) return 0;
    out_buf[0] = '\0';
    if (!state || !state->root || !state->root->children[0]) return 0;

    return serialize_node_to_plain(state->root->children[0], out_buf, buf_size);
}

/* cf.editor_to_latex->모듈5B의 실시간 2D 미리보기 캔버스에 활용
    editor_to_plain_expr -> Enter를 눌러 수식 확정 후 함수 호출 형태로 변환한 다음 1A로 전달*/

/* Pipeline Summarize : 모듈1B(편집 트리) → editor_to_plain_expr(평문 변환)
→ 모듈1A(ASTNode 조립) → 모듈4 브릿지 -> 모듈2(eval_ast 등 수치연산) & 모듈3(축 스케일·특징점 추출 )
-> 모듈4(DCM패킹) -> 모듈5A(PyQt6 캔버스 렌더링)*/

#pragma endregion
