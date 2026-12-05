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

//대형 수학 연산자 (e,g. sum -> 시그마 기호, int -> 정적분, indef_int -> 부정적분 (위/아래끝 X))
static const StructCmdSpec STRUCT_CMD_TABLE[] = {
    { "frac",      ED_NODE_FRAC,      2 },
    { "sqrt",      ED_NODE_SQRT,      1 },
    { "nthroot",   ED_NODE_NTHROOT,   2 },
    { "abs",       ED_NODE_ABS,       1 },
    { "inv",       ED_NODE_INV,       1 },
    { "logbase",   ED_NODE_LOGBASE,   2 },
    { "indef_int", ED_NODE_INDEF_INT, 2 },
    { "diff",      ED_NODE_DIFF,      3 },
    { "lim",       ED_NODE_LIM,       3 },
    { "sum",       ED_NODE_SUM,       3 },
    { "int",       ED_NODE_INT,       4 }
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
    for (int i = 0; i < 4; i++) {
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

// 노드 A를 노드 B로 제자리 교체 (Placeholder를 실제 노드로 바꿀 때 사용)
static void replace_node_in_place(EditorNode* old_node, EditorNode* new_node) {
    if (!old_node || !new_node) return;

    new_node->parent = old_node->parent;
    new_node->prev = old_node->prev;
    new_node->next = old_node->next;

    if (old_node->prev) old_node->prev->next = new_node;
    if (old_node->next) old_node->next->prev = new_node;

    // 부모의 children 포인터가 old_node를 가리키고 있었다면 갱신
    if (old_node->parent) {
        for (int i = 0; i < 4; i++) {
            if (old_node->parent->children[i] == old_node) {
                old_node->parent->children[i] = new_node;
            }
        }
    }

    old_node->next = NULL; // 연쇄 해제 방지
    free_editor_node_recursive(old_node);
}

//커서 직전 키워드 감지 & 치환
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
void editor_insert_char(EditorState* state, char ch) {
    if (!state || !state->current) return;
    EditorNode* cur = state->current;
    if (state->sel_anchor) delete_selected_range(state);

    // 0. /를 입력해도 2D  분수 노드 삽입
    if (ch == '/') {
        editor_insert_struct(state, ED_NODE_FRAC);
        return;
    }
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

    // 3. 구조 노드 또는 기호 노드 바로 뒤에 커서가 있을 때 -> 새 텍스트 노드를 형제로 추가
    EditorNode* text_node = create_editor_node(ED_NODE_TEXT);
    text_node_insert_char(text_node, ch);
    insert_node_after(cur, text_node);
    state->current = text_node;
}

// 구조 노드 삽입 (분수, 거듭제곱, 제곱근 등)
void editor_insert_struct(EditorState* state, ENType struct_type) {
    if (!state || !state->current) return;

    EditorNode* cur = state->current;
    EditorNode* s_node = create_editor_node(struct_type);
    if (!s_node) return;

    // 슬롯 개수 설정 (분수/거듭제곱은 2칸, 루트/괄호는 1칸)
    int slot_count = (struct_type == ED_NODE_FRAC || struct_type == ED_NODE_POW) ? 2 : 1;
    for (int i = 0; i < slot_count; i++) {
        s_node->children[i] = create_editor_node(ED_NODE_PLACEHOLDER);
        s_node->children[i]->parent = s_node;
    }

    // 현재 위치가 빈칸(□)이면 그 자리를 대체, 아니면 오른쪽 형제로 삽입
    if (cur->type == ED_NODE_PLACEHOLDER) {
        replace_node_in_place(cur, s_node);
    }
    else {
        insert_node_after(cur, s_node);
    }

    // 구조 생성 직후 커서를 첫 번째 빈칸(분자, 밑, 루트 내부)으로 자동 이동
    state->current = s_node->children[0];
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
        if (prev_node->type == ED_NODE_TEXT) {
            prev_node->cursor_offset = prev_node->text_len;
        }
    }
    else if (target->next) {
        EditorNode* next_node = target->next;
        if (target->parent) {
            for (int i = 0; i < 4; i++) {
                if (target->parent->children[i] == target) {
                    target->parent->children[i] = next_node;
                    break;
                }
            }
        }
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

// 방향키 및 삭제 키 기본 이동 골격
void editor_handle_key(EditorState* state, EditorKeyCode key) {
    if (!state || !state->current) return;
    EditorNode* cur = state->current;
    state->sel_anchor = NULL;

    switch (key) {
    case ED_KEY_LEFT:
        // 1. 텍스트 노드 내부라면 오프셋만 왼쪽으로 이동
        if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
            cur->cursor_offset--;
        }
        // 2. 구조 노드 자체(탈출 직후 위치)에 있다면 마지막 슬롯의 끝으로 재진입
        else if (cur->children[0] != NULL) {
            int last_idx = 0;
            while (last_idx + 1 < 4 && cur->children[last_idx + 1] != NULL) {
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
        //3. 왼쪽 형제 노드가 있다면 그 노드의 끝으로 이동
        else if (cur->prev) {
            state->current = cur->prev;
            if (state->current->type == ED_NODE_TEXT) {
                state->current->cursor_offset = state->current->text_len;
            }
        }
        //4. 구조 노드(분수, 루트, 시그마, 정적분 등)의 안쪽 슬롯에 들어있을 때, 왼쪽으로 한 슬롯씩 이전 칸으로 이동
        else if (cur->parent && cur->parent->type != ED_NODE_ROOT) {
            EditorNode* head = get_head_sibling(cur);
            int moved = 0;
            for (int i = 1; i < 4 && cur->parent->children[i] != NULL; i++) {
                if (cur->parent->children[i] == head) {
                    EditorNode* prev_slot = cur->parent->children[i - 1];
                    while (prev_slot && prev_slot->next) prev_slot = prev_slot->next;
                    state->current = prev_slot;
                    if (prev_slot->type == ED_NODE_TEXT) prev_slot->cursor_offset = prev_slot->text_len;
                    moved = 1;
                    break;
                }
            }
            //5. 첫 번째 슬롯(children[0]) 맨 앞이었다면 구조 바깥 왼쪽 형제(예: "2sum"의 "2") 끝으로 탈출
            if (!moved && cur->parent->prev) {
                state->current = cur->parent->prev;
                if (state->current->type == ED_NODE_TEXT) {
                    state->current->cursor_offset = state->current->text_len;
                }
            }
        }        
    break;
    case ED_KEY_RIGHT:
        // 텍스트 노드 내부라면 오프셋만 오른쪽으로 이동
        if (cur->type == ED_NODE_TEXT && cur->cursor_offset < cur->text_len) {
            cur->cursor_offset++;
        }
        // 오른쪽 형제 노드가 있다면 그 노드의 시작으로 이동
        else if (cur->next) {
            state->current = cur->next;
            if (state->current->type == ED_NODE_TEXT) {
                state->current->cursor_offset = 0;
            }
        }
        // 구조 노드 내부에서 다음 칸으로 넘어가고, 마지막 칸까지 다 채웠으면 구조 바깥으로 탈출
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
                state->current = cur->parent; // 마지막 슬롯 끝이면 구조 바깥으로 탈출
            }
        }      
    break;
    case ED_KEY_UP:
        // 분모(children[1])에 있을 때 위 방향키 -> 분자(children[0])로 점프
        if (cur->parent && cur->parent->type == ED_NODE_FRAC &&
            cur->parent->children[1] == get_head_sibling(cur)) {
            state->current = cur->parent->children[0];
        }
        break;
    case ED_KEY_DOWN:
        // 분자(children[0])에 있을 때 아래 방향키 -> 분모(children[1])로 점프
        if (cur->parent && cur->parent->type == ED_NODE_FRAC &&
            cur->parent->children[0] == get_head_sibling(cur)) {
            state->current = cur->parent->children[1];
        }
        break;
    case ED_KEY_BACKSPACE:
        if (delete_selected_range(state)) break;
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
        else if (cur->type != ED_NODE_ROOT && cur->children[0] != NULL) {
            delete_struct_node(state, cur);
        }
        // 3. 텍스트 맨 앞(offset == 0)이나 빈칸에서 왼쪽 형제가 구조 노드일 때
        else if ((cur->type == ED_NODE_TEXT && cur->cursor_offset == 0 && cur->prev) ||
            (cur->type == ED_NODE_PLACEHOLDER && cur->prev)) {
            if (cur->prev->children[0] != NULL) {
                delete_struct_node(state, cur->prev);
            }
            else if (cur->prev->type == ED_NODE_SYMBOL) {
                delete_struct_node(state, cur->prev);
            }
        }
        // 4. 대형 연산자를 막 생성한 직후(첫 빈칸 안)에서 바로 백스페이스를 눌렀을 때 취소 삭제
        else if (cur->type == ED_NODE_PLACEHOLDER && !cur->prev && !cur->next &&
            cur->parent && cur->parent->type != ED_NODE_ROOT) {
            int all_empty = 1;
            for (int i = 0; i < 4 && cur->parent->children[i] != NULL; i++) {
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
        break;
    default: break;
    }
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
    else if (node->type == ED_NODE_INT || node->type == ED_NODE_SUM) {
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
    else {
        // 일반 1~3슬롯 구조 노드 (SQRT, PAREN, ABS, INV, LOGBASE, DIFF, LIM 등)
        *cur_x += 1.0;
        for (int i = 0; i < 4 && node->children[i] != NULL; i++) {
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

void editor_drag_start(EditorState* state, double nx, double ny) {
    if (!state) return;
    editor_click_at(state, nx, ny);
    state->sel_anchor = state->current;
    state->sel_anchor_offset = (state->current && state->current->type == ED_NODE_TEXT)
        ? state->current->cursor_offset : 0;
}

void editor_drag_update(EditorState* state, double nx, double ny) {
    if (!state || !state->sel_anchor) return;
    editor_click_at(state, nx, ny);
}

static int get_node_depth(const EditorNode* node) {
    int d = 0;
    while (node && node->parent) {
        d++;
        node = node->parent;
    }
    return d;
}

// 선택 영역이 존재하면 일괄 삭제하고 1 반환, 선택 영역이 없으면 0 반환
static int delete_selected_range(EditorState* state) {
    if (!state || !state->sel_anchor || !state->current) return 0;

    EditorNode* a = state->sel_anchor;
    EditorNode* b = state->current;
    int off_a = state->sel_anchor_offset;
    int off_b = (b->type == ED_NODE_TEXT) ? b->cursor_offset : 0;

    // 선택 영역 초기화
    state->sel_anchor = NULL;
    state->sel_anchor_offset = 0;

    // 1. 같은 텍스트 노드 내부 구간 드래그
    if (a == b) {
        if (a->type == ED_NODE_TEXT && off_a != off_b) {
            int start = (off_a < off_b) ? off_a : off_b;
            int end = (off_a > off_b) ? off_a : off_b;
            memmove(a->text + start, a->text + end, a->text_len - end + 1);
            a->text_len -= (end - start);
            a->cursor_offset = start;

            if (a->text_len == 0) {
                delete_struct_node(state, a);
            }
            return 1;
        }
        return 0; // 제자리 클릭이었던 경우 일반 백스페이스로 넘김
    }

    // 2. 서로 다른 노드 간 드래그 -> 최소 공통 조상(LCA)의 직계 자식 레벨로 승격
    int da = get_node_depth(a);
    int db = get_node_depth(b);
    while (da > db && a->parent) { a = a->parent; da--; }
    while (db > da && b->parent) { b = b->parent; db--; }
    while (a->parent != b->parent && a->parent && b->parent) {
        a = a->parent;
        b = b->parent;
    }

    // 한쪽이 다른 쪽의 조상이었던 경우 (예: 분수 안쪽에서 그 분수 자체로 드래그)
    if (a == b) {
        if (a->type != ED_NODE_ROOT) {
            delete_struct_node(state, a);
            return 1;
        }
        return 0;
    }

    // 3. 같은 부모 아래 형제 노드 순서(first -> last) 판별
    EditorNode* first = a;
    EditorNode* last = b;
    EditorNode* scan = a;
    int found = 0;
    while (scan) {
        if (scan == b) { found = 1; break; }
        scan = scan->next;
    }
    if (!found) {
        first = b;
        last = a;
    }

    // first ~ last 구간 일괄 제거
    EditorNode* parent = first->parent;
    EditorNode* before = first->prev;
    EditorNode* after = last->next;

    EditorNode* cur_del = first;
    while (cur_del) {
        EditorNode* next_del = (cur_del == last) ? NULL : cur_del->next;
        cur_del->prev = NULL;
        cur_del->next = NULL;
        free_editor_node_recursive(cur_del);
        cur_del = next_del;
    }

    if (before) {
        before->next = after;
        if (after) after->prev = before;
        state->current = before;
        if (before->type == ED_NODE_TEXT) before->cursor_offset = before->text_len;
    }
    else if (after) {
        if (parent) {
            for (int i = 0; i < 4; i++) {
                if (parent->children[i] == first) {
                    parent->children[i] = after;
                    break;
                }
            }
        }
        after->prev = NULL;
        state->current = after;
        if (after->type == ED_NODE_TEXT) after->cursor_offset = 0;
    }
    else if (parent) {
        EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
        ph->parent = parent;
        for (int i = 0; i < 4; i++) {
            if (parent->children[i] == first) {
                parent->children[i] = ph;
                break;
            }
        }
        state->current = ph;
    }
    return 1;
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

// 문자열 버퍼에 안전하게 이어 붙이는 내부 헬퍼
static void ed_append_str(char* buf, size_t buf_size, const char* str) {
    if (!buf || !str || buf_size == 0) return;
    size_t cur_len = strlen(buf);
    if (cur_len < buf_size - 1) {
        strncat_s(buf, buf_size, str, _TRUNCATE);
    }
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
        ed_append_str(buf, buf_size, "{");
        serialize_node_to_latex(state, node->children[0], buf, buf_size);
        ed_append_str(buf, buf_size, "}^{");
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
    // 4. 같은 줄에 있는 다음 형제 노드(next) 연쇄 출력
    if (node->next) {
        serialize_node_to_latex(state, node->next, buf, buf_size);
    }
}

void editor_to_latex(const EditorState* state, char* out_buf, size_t buf_size) {
    //cf. ast_to_latex: 문법이 완전한 수식에 대해서만 LaTeX코드를 생성할 수 있음
    if (!out_buf || buf_size == 0) return;
    out_buf[0] = '\0';
    if (!state || !state->root || !state->root->children[0]) return;

    serialize_node_to_latex(state, state->root->children[0], out_buf, buf_size);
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
    else if (node->type == ED_NODE_INV) {
        ed_append_str(buf, buf_size, "inv(");
        if (!serialize_node_to_plain(node->children[0], buf, buf_size)) return 0;
        ed_append_str(buf, buf_size, ")");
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
    if (node->next) {
        return serialize_node_to_plain(node->next, buf, buf_size);
    }
    return 1;
}

int editor_to_plain_expr(const EditorState* state, char* out_buf, size_t buf_size) {
    if (!out_buf || buf_size == 0) return 0;
    out_buf[0] = '\0';
    if (!state || !state->root || !state->root->children[0]) return 0;

    return serialize_node_to_plain(state->root->children[0], out_buf, buf_size);
}

#pragma endregion
