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

#pragma region DLL 외부 공개 API (생성, 삽입, 커서 이동, 직렬화)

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

// 방향키 및 삭제 키 기본 이동 골격
void editor_handle_key(EditorState* state, EditorKeyCode key) {
    if (!state || !state->current) return;
    EditorNode* cur = state->current;

    switch (key) {
    case ED_KEY_LEFT:
        // 텍스트 노드 내부라면 오프셋만 왼쪽으로 이동
        if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
            cur->cursor_offset--;
        }
        // 왼쪽 형제 노드가 있다면 그 노드의 끝으로 이동
        else if (cur->prev) {
            state->current = cur->prev;
            if (state->current->type == ED_NODE_TEXT) {
                state->current->cursor_offset = state->current->text_len;
            }
        }
        //구조 노드(분수, 루트, 시그마, 정적분 등)의 안쪽 슬롯에 들어있을 때, 왼쪽으로 한 슬롯씩 이전 칸으로 이동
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
            // 첫 번째 슬롯(children[0]) 맨 앞이었다면 구조 바깥 왼쪽 형제(예: "2sum"의 "2") 끝으로 탈출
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
        // 1. 텍스트 노드 내부에 지울 글자가 남아 있는 경우
        if (cur->type == ED_NODE_TEXT && cur->cursor_offset > 0) {
            text_node_delete_char_before(cur);

            // 마지막 글자까지 다 지워서 텍스트가 비어버렸을 때 처리
            if (cur->text_len == 0) {
                // 왼쪽에 형제 노드가 있다면 현재 노드를 삭제하고 앞 노드로 커서 이동
                if (cur->prev) {
                    EditorNode* target = cur->prev;
                    target->next = cur->next;
                    if (cur->next) cur->next->prev = target;
                    cur->next = NULL;
                    free_editor_node_recursive(cur);
                    state->current = target;
                    if (target->type == ED_NODE_TEXT) target->cursor_offset = target->text_len;
                }
                // 슬롯의 유일한 노드였다면 다시 빈칸(□)으로 복원
                else {
                    EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
                    replace_node_in_place(cur, ph);
                    state->current = ph;
                }
            }
        }
        // 2. 커서가 구조 노드(분수, 거듭제곱, 루트, 괄호) 자체 바로 뒤에 걸려 있을 때
        else if (cur->type == ED_NODE_FRAC || cur->type == ED_NODE_POW ||
            cur->type == ED_NODE_SQRT || cur->type == ED_NODE_PAREN) {
            EditorNode* ph = create_editor_node(ED_NODE_PLACEHOLDER);
            replace_node_in_place(cur, ph);
            state->current = ph;
        }
        // 3. 이미 빈칸(□) 상태에서 백스페이스를 누른 경우 -> 부모 구조 해체(언래핑)
        else if (cur->type == ED_NODE_PLACEHOLDER && cur->parent && cur->parent->type != ED_NODE_ROOT) {
            EditorNode* parent_struct = cur->parent;
            EditorNode* survivor = NULL;

            // 첫 번째 슬롯(분자, 밑, 루트 내부)에 유효한 식이 들어있다면 살려서 밖으로 꺼냄
            if (parent_struct->children[0] && parent_struct->children[0] != cur &&
                parent_struct->children[0]->type != ED_NODE_PLACEHOLDER) {
                survivor = parent_struct->children[0];
                parent_struct->children[0] = NULL;
            }
            else {
                survivor = create_editor_node(ED_NODE_PLACEHOLDER);
            }

            replace_node_in_place(parent_struct, survivor);
            state->current = survivor;
            if (survivor->type == ED_NODE_TEXT) survivor->cursor_offset = survivor->text_len;
        }
        // 4. 치환된 문자가 있는 상태에서 누른 경우 -> 문자 전체를 삭제
        else if (cur->type == ED_NODE_SYMBOL) {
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
