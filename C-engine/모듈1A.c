#include "CalcTech공용두꺼비집.h"
//모듈1A: 일반 AST 생성 모듈
#pragma region 예약어 & 은닉 함수 관리부
typedef struct {
    const char* name; //예약어 text
    ASTNodeType type; //단일 인자 / 다중 인자
    int expected_args; //요구되는 인자 개수
    int max_args;        // 최대 허용 인자 개수 (for 조건별 함수)
} KeywordSpec;

extern const KeywordSpec KEYWORD_TABLE[]; // {"함수명", 노드타입, 인자개수}
extern const int KEYWORD_COUNT;

//모듈I: 사용자가 입력한 수식을 AST로 변환하기
const KeywordSpec KEYWORD_TABLE[] = {
    // [0] 상수 키워드 (expected_args = 0, 자식 노드 없음)
    { "inf",       NODE_NUMBER,     0, 0 }, // 무한대 (\infty)
    { "infty",     NODE_NUMBER,     0, 0 }, // LaTeX 표기용 무한대
    { "pi",        NODE_NUMBER,     0, 0 }, // 원주율 (\pi)

    // [1] 단일 인자 함수 (expected_args = 1)
    { "exp",       NODE_FUNCTION,   1, 1 }, // Exponential
    { "ln",        NODE_FUNCTION,   1, 1 }, // 자연로그
    { "log",       NODE_FUNCTION,   1, 1 }, // 상용로그
    { "abs",       NODE_FUNCTION,   1, 1 }, // 절댓값 (\left| x \right|)
    { "prime",     NODE_FUNCTION,   1, 1 }, // 뉴턴/라그랑주 미분 (f'(x))
    { "sin",       NODE_FUNCTION,   1, 1 },
    { "cos",       NODE_FUNCTION,   1, 1 },
    { "tan",       NODE_FUNCTION,   1, 1},
    { "sec",       NODE_FUNCTION,   1, 1}, //삼각함수의 역수
    { "csc",       NODE_FUNCTION,   1, 1},
    { "cot",       NODE_FUNCTION,   1, 1},
    { "asin",      NODE_FUNCTION,   1, 1}, //역삼각함수
    { "acos",      NODE_FUNCTION,   1, 1},
    { "atan",      NODE_FUNCTION,   1, 1},
    { "asec",      NODE_FUNCTION,   1, 1},
    { "acsc",      NODE_FUNCTION,   1, 1},
    { "acot",      NODE_FUNCTION,   1, 1},
    { "sinh",      NODE_FUNCTION,   1, 1}, //쌍곡선함수
    { "cosh",      NODE_FUNCTION,   1, 1},
    { "tanh",      NODE_FUNCTION,   1, 1},
    { "sqrt",      NODE_FUNCTION,   1, 1}, //제곱근 (0.5제곱으로 작성해도 무관)
    {"Gamma", NODE_FUNCTION,    1, 1}, //팩토리얼 함수

    // [2] 다중 인자 함수 및 대형 수학 연산자 (expected_args >= 2)
    { "frac",      NODE_SPECIAL_OP, 2, 2 }, // args[0]: 분자, args[1]: 분모
    { "logbase",   NODE_SPECIAL_OP, 2, 2 }, 
    { "indef_int", NODE_SPECIAL_OP, 2, 2 }, 
    { "diff",      NODE_SPECIAL_OP, 3 , 3}, // args[0]: 피미분식, args[1]: 변수, args[2]: 미분횟수 (라이프니츠)
    { "lim",       NODE_SPECIAL_OP,3, 3 }, 
    { "sum",       NODE_SPECIAL_OP, 4, 4 },
    { "prod",       NODE_SPECIAL_OP, 4, 4 },
    { "int",       NODE_SPECIAL_OP, 4, 4 }, 
    { "piecewise", NODE_SPECIAL_OP, 2, 8 },  // args[0]: 아래끝, args[1]: 위끝, args[2]: 피적분함수, args[3]: 적분변수
    { "restrict", NODE_SPECIAL_OP, 2, 2 }  // args[0]: 아래끝, args[1]: 위끝, args[2]: 피적분함수, args[3]: 적분변수
};
const int KEYWORD_COUNT = sizeof(KEYWORD_TABLE) / sizeof(KEYWORD_TABLE[0]);

// keyword 탐색 함수
static const KeywordSpec* find_keyword(const char* text)
{
    for (int i = 0; i < KEYWORD_COUNT; i++)
    {
        if (strcmp(text, KEYWORD_TABLE[i].name) == 0) return &KEYWORD_TABLE[i];
    }
    return NULL;
}

// 예약어 여부 검사 함수
static int is_keyword(const char* str) { return find_keyword(str) != NULL; }

// 파서 표현 함수군
//parse_additive -> parse_comparison -> parse_expression
static ASTNode* parse_comparison(Parser* p);
static ASTNode* parse_additive(Parser* p);
static ASTNode* parse_unary(Parser* p);
static ASTNode* parse_power(Parser* p);
static void append_str(char* out_buf, size_t max_len, const char* str);
#pragma endregion

#pragma region 토큰 리스트 생성부
// 토큰 리스트 메모리 초기화
static void init_token_list(TokenList* list) {
    list->capacity = 16; //리스트 용량
    list->count = 0;
    list->tokens = (Token*)malloc(sizeof(Token) * list->capacity);
    //sizeof(Token): 토큰 방 1개 만드는데 필요한 땅 크기
    //*list->capacity: 를 16개로 우선 설정
    //malloc: 땅 16개를 우선 뚫어놨으니 시작 주소 가져가라는 의미 (memory + allocation)
    //Token*: 해당 땅을 0번째 메모리부터 Token전용으로 독점하겠다는 의미
}

// 토큰 동적 추가 (용량 초과 시 메모리 2배 확장)
static void add_token(TokenList* list, TokenType type, const char* text)
{
    if (list->count >= list->capacity)
    {
        list->capacity *= 2;
        Token* temp = (Token*)realloc(list->tokens, sizeof(Token) * list->capacity);
        //realloc: 땅이 꽉 차면 땅 개수를 list->capacity만큼 올리겠다는 의미
        if (temp == NULL) return;
        list->tokens = temp;
    }
    list->tokens[list->count].type = type;
    strncpy_s(list->tokens[list->count].text, sizeof(list->tokens[list->count].text), text, 31);
    list->tokens[list->count].text[31] = '\0';
    list->count++;
}

// 4. [핵심] 문자열 수식을 토큰 리스트로 분리하는 1단계 Lexer 함수
TokenList tokenize(const char* expr) {
    TokenList list;
    init_token_list(&list);
    const char* p = expr; //expr의 0번째 주소를 p에게 할당

    while (*p != '\0') {
        // [규칙 A] 공백 문자는 건너뛰기
        if (isspace((unsigned char)*p)) { p++; continue; }

        // [규칙 B] 숫자 읽기 (정수 및 소수점 처리 - 연산자 우선순위 괄호 보완)
        if (isdigit((unsigned char)*p) || *p == '.')
        {
            char buf[256] = { 0 };
            int idx = 0;
            while ((isdigit((unsigned char)*p) || *p == '.') && idx < 255) buf[idx++] = *p++;
            add_token(&list, TOKEN_NUMBER, buf);
            continue;
        }

        // [규칙 C] 변수 및 함수 이름 읽기
        if (isalpha((unsigned char)*p))
        {
            char buf[256] = { 0 };
            int idx = 0;
            while ((isalpha((unsigned char)*p) || *p == '_') && idx < 255) buf[idx++] = *p++;
            buf[idx] = '\0';

            if (is_keyword(buf)) add_token(&list, TOKEN_KEYWORD, buf);
            else if (strcmp(buf, "and") == 0) add_token(&list, TOKEN_OPERATOR, "&");
            else if (strcmp(buf, "or") == 0)  add_token(&list, TOKEN_OPERATOR, "|");
            else
            {
                for (int i = 0; i < idx; i++)
                {
                    if (buf[i] == '_') continue;
                    char single_var[2] = { buf[i], '\0' };
                    add_token(&list, TOKEN_VARIABLE, single_var);
                }
            }
            continue;
        }
#pragma region [규칙 D] 이항연산자 기호 처리
        
        // 2글자 비교/논리 연산자 (<=, >=, ==, !=, &&, ||)
        if ((*p == '&' && *(p + 1) == '&') || (*p == '|' && *(p + 1) == '|')) {
            char buf[2] = { *p, '\0' };
            add_token(&list, TOKEN_OPERATOR, buf);
            p += 2;
            continue;
        }

        //1글자 연산자 검사
        if ((*p == '<' || *p == '>' || *p == '=' || *p == '!') && *(p + 1) == '=') {
            char buf[3] = { *p, *(p + 1), '\0' };
            add_token(&list, TOKEN_OPERATOR, buf);
            p += 2;
            continue;
        }


        if (*p == '+' || *p == '-' || *p == '*' || *p == '/' || *p == '^' || 
            *p == '=' || *p == '<' || *p == '>' || *p == '&' || *p == '|') {
            char buf[2] = { *p++, '\0' };
            add_token(&list, TOKEN_OPERATOR, buf);
            continue;
        }

#pragma endregion

        // [규칙 E] 여는 괄호 '('
        if (*p == '(')
        {
            char buf[2] = { *p++, '\0' };
            add_token(&list, TOKEN_LPAREN, buf);
            continue;
        }

        // [규칙 F] 닫는 괄호 ')'
        if (*p == ')')
        {
            char buf[2] = { *p++, '\0' };
            add_token(&list, TOKEN_RPAREN, buf);
            continue;
        }

        // [규칙 G] 다중 인자 구분용 쉼표 ','
        if (*p == ',')
        {
            char buf[2] = { *p++, '\0' };
            add_token(&list, TOKEN_COMMA, buf);
            continue;
        }

        // 처리 불가능한 문자는 포인터를 한 칸 넘김
        p++;
    }

    // 토큰 리스트의 끝을 알리는 EOF 토큰 추가
    add_token(&list, TOKEN_EOF, "EOF");
    return list;
}

// 5. 토큰 리스트 출력 (마지막 EOF 제외하고 출력)
void print_tokens(const TokenList* list)
{
    printf("[");
    int print_count = list->count;
    if (print_count > 0 && list->tokens[print_count - 1].type == TOKEN_EOF) print_count--;
    for (int i = 0; i < print_count; i++)
    {
        printf("'%s'", list->tokens[i].text);
        if (i < print_count - 1) printf(", ");
    }
    printf("]\n");
}

// 6. 동적 메모리 해제
void free_token_list(TokenList* list)
{
    if (list->tokens != NULL) { free(list->tokens);list->tokens = NULL; }
    list->count = 0; list->capacity = 0;
}

#pragma endregion

#pragma region AST생성부

// 연산자 우선순위 반환 (숫자가 클수록 먼저 계산)
int get_op_precedence(const ASTNode* node) {
    if (node == NULL || node->type != NODE_BINARY_OP) return 99; // 숫자, 변수, 함수는 괄호 불필요
    if (strcmp(node->value, "=") == 0) return 0;
    if (strcmp(node->value, "+") == 0 || strcmp(node->value, "-") == 0) return 1;
    if (strcmp(node->value, "*") == 0 || strcmp(node->value, "/") == 0) return 2;
    if (strcmp(node->value, "^") == 0) return 3;
    if (strcmp(node->value, "|") == 0) return -3;
    if (strcmp(node->value, "&") == 0) return -2;
    if (strcmp(node->value, "<") == 0 || strcmp(node->value, ">") == 0 ||
        strcmp(node->value, "<=") == 0 || strcmp(node->value, ">=") == 0 ||
        strcmp(node->value, "==") == 0 || strcmp(node->value, "!=") == 0) return -1;
    return 99;
}

// 노드 동적 생성 함수 (malloc)
static ASTNode * create_ast_node(ASTNodeType type, const char* value)
{
    ASTNode* node = (ASTNode*)malloc(sizeof(ASTNode));
    if (node == NULL) return NULL;

    node->type = type;
    strncpy_s(node->value, sizeof(node->value), value, _TRUNCATE);

    node->left = NULL; node->right = NULL;
    node->arg_count = 0; //반드시 0으로 초기화 (미초기화 시 쓰레기 값으로 크래시 발생)

    for (int i = 0; i < sizeof(node->args)/sizeof(node->args[0]); i++) node->args[i] = NULL;
    return node;
}

// AST 트리 동적 메모리 해제 함수 (재귀 해제)
void free_ast(ASTNode* node)
{
    if (node == NULL) return;
    free_ast(node->left); free_ast(node->right);

    if (node->type == NODE_SPECIAL_OP)
    {
        for (int i = 0; i < node->arg_count; i++) free_ast(node->args[i]);
    }
    free(node);
}

static Token* peek(Parser* p)
{
    if (p->current < p->list->count)
    {
        return &(p->list->tokens[p->current]);
    }
    return NULL;
}

static Token* advance(Parser* p)
{
    Token* t = peek(p);
    if (t != NULL) p->current++;
    return t;
}

// [최고 우선순위] 숫자, 변수, 괄호, 함수, 단항 부호 처리
static ASTNode* parse_factor(Parser* p)
{
    Token* t = peek(p);
    if (t == NULL || t->type == TOKEN_EOF) return NULL;

    // (1) 여는 괄호 '(' 처리
    if (t->type == TOKEN_LPAREN)
    {
        advance(p); // '(' 소비
        ASTNode* node = parse_expression(p);
        if (peek(p) && peek(p)->type == TOKEN_RPAREN)
        {
            advance(p); // ')' 소비
        }
        return node;
    }

    // (2) 숫자 토큰 처리
    if (t->type == TOKEN_NUMBER)
    {
        advance(p);
        return create_ast_node(NODE_NUMBER, t->text);
    }

    // (3) 일반 변수 처리
    if (t->type == TOKEN_VARIABLE)
    {
        Token* var_token = advance(p);
        return create_ast_node(NODE_VARIABLE, var_token->text);
    }

    // (4) 예약어(함수 / 다중 인자 특수 연산자) 처리
    if (t->type == TOKEN_KEYWORD)
    {
        Token* kw_token = advance(p);
        const KeywordSpec* spec = find_keyword(kw_token->text);
        if (spec == NULL)
        {
            printf("[Error] KEYWORD_TABLE에 등록되지 않은 예약어: %s\n", kw_token->text);
            return NULL;
        }

        ASTNode* node = create_ast_node(spec->type, spec->name);

        // 예약어 뒤에 '('가 없으면 괄호 없는 형태(예: sin x)인 경우 인자 1개만 파싱
        if (peek(p) == NULL || peek(p)->type != TOKEN_LPAREN)
        {
            if (spec->type == NODE_FUNCTION)
            {
                ASTNode* arg_expr = parse_unary(p);
                node->left = arg_expr;
                if (arg_expr != NULL) node->args[node->arg_count++] = arg_expr;
            }
            return node;
        }

        advance(p); // '(' 소비

        // 닫는 괄호 ')' 또는 EOF를 만날 때까지 인자 파싱
        while (peek(p) != NULL && peek(p)->type != TOKEN_RPAREN && peek(p)->type != TOKEN_EOF)
        {
            ASTNode* arg_expr = parse_expression(p);

            if (arg_expr == NULL)
            {
                advance(p);
                break;
            }

            if (node->arg_count < spec->expected_args && node->arg_count < 8)
            {
                if (spec->type == NODE_FUNCTION)
                {
                    node->left = arg_expr;
                }
                node->args[node->arg_count++] = arg_expr;
            }
            else free_ast(arg_expr);

            if (peek(p) != NULL && peek(p)->type == TOKEN_COMMA)
            {
                advance(p); // ',' 소비 후 다음 인자 계속 파싱
            }
            else break;
        }

        if (peek(p) != NULL && peek(p)->type == TOKEN_RPAREN)
        {
            advance(p); // ')' 소비
        }
        return node;
    }
    advance(p);
    return NULL;
}

// 2. [우선순위 3] 거듭제곱 연산자 ( ^ ) 처리 (우결합: 2^3^2 -> 2^(3^2))
static ASTNode* parse_unary(Parser* p)
{
    Token* t = peek(p);
    if (t != NULL && t->type == TOKEN_OPERATOR &&
        (strcmp(t->text, "-") == 0 || strcmp(t->text, "+") == 0))
    {
        Token* op = advance(p);
        ASTNode* operand = parse_unary(p); // -x^2 -> -(x^2), --x -> -(-x)
        if (strcmp(op->text, "+") == 0) return operand;

        ASTNode* neg_node = create_ast_node(NODE_BINARY_OP, "-");
        neg_node->left = NULL;
        neg_node->right = operand;
        return neg_node;
    }
    return parse_power(p);
}

static ASTNode* parse_power(Parser* p)
{
    ASTNode* left = parse_factor(p); // 밑에는 단항 부호가 오지 않음
    Token* t = peek(p);
    if (t != NULL && t->type == TOKEN_OPERATOR && strcmp(t->text, "^") == 0)
    {
        advance(p);
        ASTNode* right = parse_unary(p); // 지수부(예: 2^-x)는 단항 부호 허용
        ASTNode* op_node = create_ast_node(NODE_BINARY_OP, "^");
        op_node->left = left;
        op_node->right = right;
        return op_node;
    }
    return left;
}

// 3. [우선순위 2] 곱셈 및 나눗셈 연산자 ( * , / ) 및 암묵적 곱셈 (2x, 2sin(x)) 처리
static ASTNode* parse_term(Parser* p)
{
    ASTNode* left = parse_unary(p);

    Token* t = peek(p);
    while (t != NULL)
    {
        // 명시적 '*' 또는 '/' 연산자
        if (t->type == TOKEN_OPERATOR && (strcmp(t->text, "*") == 0 || strcmp(t->text, "/") == 0))
        {
            Token* op_token = advance(p);
            ASTNode* right = parse_unary(p);

            ASTNode* op_node = create_ast_node(NODE_BINARY_OP, op_token->text);
            op_node->left = left;
            op_node->right = right;
            left = op_node;
        }
        // 암묵적 곱셈: 숫자/변수/괄호 바로 뒤에 변수, 함수, 여는 괄호가 올 때 (예: 2x, 3sin(x))
        else if (t->type == TOKEN_VARIABLE || t->type == TOKEN_KEYWORD || t->type == TOKEN_LPAREN)
        {
            ASTNode* right = parse_unary(p);
            ASTNode* op_node = create_ast_node(NODE_BINARY_OP, "*");
            op_node->left = left; op_node->right = right;
            left = op_node;
        }
        else break;
        t = peek(p);
    }
    return left;
}

// 4. [우선순위 1] 덧셈 및 뺄셈 연산자 ( + , - ) 처리 [파서의 진입점]
static ASTNode* parse_additive(Parser* p)
{
    ASTNode* left = parse_term(p);
    Token* t = peek(p);
    while (t != NULL && t->type == TOKEN_OPERATOR &&
        (strcmp(t->text, "+") == 0 || strcmp(t->text, "-") == 0))
    {
        Token* op_token = advance(p);
        ASTNode* right = parse_term(p);
        ASTNode* op_node = create_ast_node(NODE_BINARY_OP, op_token->text);
        op_node->left = left;
        op_node->right = right;
        left = op_node;
        t = peek(p);
    }
    return left;
}

static ASTNode* parse_comparison(Parser* p)
{
    ASTNode* left = parse_additive(p);
    Token* t = peek(p);
    while (t != NULL && t->type == TOKEN_OPERATOR &&
        (strcmp(t->text, "<") == 0 || strcmp(t->text, ">") == 0 ||
            strcmp(t->text, "<=") == 0 || strcmp(t->text, ">=") == 0 ||
            strcmp(t->text, "==") == 0 || strcmp(t->text, "!=") == 0))
    {
        Token* op_token = advance(p);
        ASTNode* right = parse_additive(p);
        ASTNode* op_node = create_ast_node(NODE_BINARY_OP, op_token->text);
        op_node->left = left;
        op_node->right = right;
        left = op_node;
        t = peek(p);
    }
    return left;
}

ASTNode* parse_expression(Parser* p)
{
    ASTNode* left = parse_comparison(p);
    Token* t = peek(p);

    while (t != NULL && t->type == TOKEN_OPERATOR &&
        (strcmp(t->text, "&") == 0 || strcmp(t->text, "|") == 0))
    {
        Token* op_token = advance(p);
        ASTNode* right = parse_comparison(p);
        ASTNode* op_node = create_ast_node(NODE_BINARY_OP, op_token->text);
        op_node->left = left;
        op_node->right = right;
        left = op_node;
        t = peek(p);
    }

    if (t != NULL && t->type == TOKEN_OPERATOR && strcmp(t->text, "=") == 0)
    {
        Token* op_token = advance(p);
        ASTNode* right = parse_expression(p);
        ASTNode* op_node = create_ast_node(NODE_BINARY_OP, op_token->text);
        op_node->left = left;
        op_node->right = right;
        return op_node;
    }
    return left;
}

// 가로형 AST 출력 함수
static void print_ast_horizontal(ASTNode* node, char* prefix, int is_left)
{
    if (node == NULL) return;

    printf("%s", prefix);
    printf("%s", is_left ? "├── " : "└── ");

    if (node->type == NODE_NUMBER) {
        printf("[Num: %s]\n", node->value); // [수정] Var -> Num
    }
    else if (node->type == NODE_VARIABLE) {
        printf("[Var: %s]\n", node->value);
    }
    else if (node->type == NODE_FUNCTION) {
        printf("[Func: %s]\n", node->value);
    }
    else if (node->type == NODE_SPECIAL_OP) {
        printf("[SpecialOp: %s]\n", node->value);
    }
    else {
        printf("[BinaryOp: %s]\n", node->value);
    }

    char next_prefix[512];
    snprintf(next_prefix, sizeof(next_prefix), "%s%s", prefix, is_left ? "│   " : "    ");

    if (node->type == NODE_SPECIAL_OP)
    {
        for (int i = 0; i < node->arg_count; i++)
        {
            int has_next = (i < node->arg_count - 1);
            print_ast_horizontal(node->args[i], next_prefix, has_next);
        }
    }
    else
    {
        int has_left = (node->left != NULL);
        int has_right = (node->right != NULL);

        if (has_left || has_right)
        {
            if (has_left) {
                print_ast_horizontal(node->left, next_prefix, has_right);
            }
            if (has_right) {
                print_ast_horizontal(node->right, next_prefix, 0);
            }
        }
    }
}

// 최초 호출용 래퍼 함수
void print_ast_tree(ASTNode* root)
{
    if (root == NULL) {
        printf("(빈 트리)\n");
        return;
    }

    // [수정] 모든 루트 노드 타입(함수, 특수연산자 포함) 출력 지원
    if (root->type == NODE_BINARY_OP) {
        printf("[Op: %s]\n", root->value);
    }
    else if (root->type == NODE_NUMBER) {
        printf("[Num: %s]\n", root->value);
    }
    else if (root->type == NODE_FUNCTION) {
        printf("[Func: %s]\n", root->value);
    }
    else if (root->type == NODE_SPECIAL_OP) {
        printf("[SpecialOp: %s]\n", root->value);
    }
    else {
        printf("[Var: %s]\n", root->value);
    }

    char prefix[512] = "";

    // [수정] 루트가 다중 인자 연산자(lim, sum, int)일 때도 자식 출력
    if (root->type == NODE_SPECIAL_OP) {
        for (int i = 0; i < root->arg_count; i++) {
            int has_next = (i < root->arg_count - 1);
            print_ast_horizontal(root->args[i], prefix, has_next);
        }
    }
    else {
        int has_left = (root->left != NULL);
        int has_right = (root->right != NULL);

        if (has_left) {
            print_ast_horizontal(root->left, prefix, has_right ? 1 : 0);
        }
        if (has_right) {
            print_ast_horizontal(root->right, prefix, 0);
        }
    }
}
#pragma endregion

#pragma region LaTeX 코드 생성

// [내부 도우미 함수] 버퍼 오버플로우를 막으면서 안전하게 문자열을 이어 붙이는 함수
static void append_str(char* buf, size_t max_len, const char* str) 
{
    if (buf == NULL || str == NULL) return;
    strncat_s(buf, max_len, str, _TRUNCATE);
}

// 필요 시 \left( ... \right) 로 감싸서 출력하는 도우미
void append_child_latex(const ASTNode* child, int parent_prec, int is_right_operand, char* out_buf, size_t max_len) {
    if (child == NULL) return;
    int child_prec = get_op_precedence(child);
    // 자식 우선순위가 낮거나, 우변인데 우선순위가 같은 경우(예: a - (b + c), (a^b)^c) 괄호 부여
    bool need_paren = (child_prec < parent_prec) || (is_right_operand && child_prec == parent_prec);

    if (need_paren) append_str(out_buf, max_len, "\\left(");
    ast_to_latex(child, out_buf, max_len);
    if (need_paren) append_str(out_buf, max_len, "\\right)");
}

// ★ AST 트리를 재귀적으로 순회하며 LaTeX 문자열 조립
void ast_to_latex(const ASTNode* node, char* out_buf, size_t max_len) 
{
    if (node == NULL || out_buf == NULL) return;

    // 1. 숫자(NODE_NUMBER) 또는 변수(NODE_VARIABLE)
    if (node->type == NODE_NUMBER || node->type == NODE_VARIABLE) 
    {
        if (strcmp(node->value, "inf") == 0 || strcmp(node->value, "infty") == 0) append_str(out_buf, max_len, "\\infty");
        else if (strcmp(node->value, "pi") == 0)  append_str(out_buf, max_len, "\\pi");
        else append_str(out_buf, max_len, node->value);
        return;
    }
    // 2. 이항 연산자 (+, -, *, /, ^, =, <, |) 및 단항 음수 (-x)
    if (node->type == NODE_BINARY_OP)
    {
        if (strcmp(node->value, "/") == 0)
        {
            append_str(out_buf, max_len, "\\frac{");
            ast_to_latex(node->left, out_buf, max_len);
            append_str(out_buf, max_len, "}{");
            ast_to_latex(node->right, out_buf, max_len);
            append_str(out_buf, max_len, "}");
        }
        else if (strcmp(node->value, "^") == 0)
        {
            // 밑(left)이 덧셈/곱셈/거듭제곱이면 괄호 부여: (x+1)^2, (x^2)^3
            append_child_latex(node->left, 3, 1, out_buf, max_len);
            append_str(out_buf, max_len, "^{");
            ast_to_latex(node->right, out_buf, max_len);
            append_str(out_buf, max_len, "}");
        }
        else if (strcmp(node->value, "*") == 0)
        {
            // 피연산자가 덧셈/뺄셈이면 괄호 부여: (x^2 - 2x) \cdot \exp(-x)
            append_child_latex(node->left, 2, 0, out_buf, max_len);
            append_str(out_buf, max_len, " \\cdot ");
            append_child_latex(node->right, 2, 0, out_buf, max_len);
        }
        else if (strcmp(node->value, "<=") == 0 || strcmp(node->value, ">=") == 0 ||
            strcmp(node->value, "!=") == 0 || strcmp(node->value, "&") == 0 ||
            strcmp(node->value, "|") == 0)
        {
            ast_to_latex(node->left, out_buf, max_len);
            if (strcmp(node->value, "<=") == 0)      append_str(out_buf, max_len, " \\le ");
            else if (strcmp(node->value, ">=") == 0) append_str(out_buf, max_len, " \\ge ");
            else if (strcmp(node->value, "!=") == 0) append_str(out_buf, max_len, " \\ne ");
            else if (strcmp(node->value, "&") == 0)  append_str(out_buf, max_len, " \\text{ and } ");
            else if (strcmp(node->value, "|") == 0)  append_str(out_buf, max_len, " \\text{ or } ");
            ast_to_latex(node->right, out_buf, max_len);
        }
        else
        {
            // 단항 마이너스(-x)인 경우 left가 NULL
            if (node->left == NULL && strcmp(node->value, "-") == 0)
            {
                append_str(out_buf, max_len, "-");
                append_child_latex(node->right, 2, 0, out_buf, max_len); // -(x + 1) 보호
            }
            else
            {
                int prec = get_op_precedence(node);
                append_child_latex(node->left, prec, 0, out_buf, max_len);
                append_str(out_buf, max_len, " ");
                append_str(out_buf, max_len, node->value);
                append_str(out_buf, max_len, " ");
                // 뺄셈 우변에 덧셈/뺄셈이 올 때 괄호 유지: a - (b + c)
                append_child_latex(node->right, prec, strcmp(node->value, "-") == 0 ? 1 : 0, out_buf, max_len);
            }
        }
        return;
    }
    // 3. 단일 인자 수학 함수 (sin, cos, ln, exp 등)
    if (node->type == NODE_FUNCTION)
    {
        if (strcmp(node->value, "sqrt") == 0) {
            append_str(out_buf, max_len, "\\sqrt{");
            ast_to_latex(node->left, out_buf, max_len);
            append_str(out_buf, max_len, "}");
            return;
        }
        if (strcmp(node->value, "abs") == 0) { //절댓값도 일종의 함수
            append_str(out_buf, max_len, "\\left|");
            ast_to_latex(node->left, out_buf, max_len);
            append_str(out_buf, max_len, "\\right|");
            return;
        }
        if (strcmp(node->value, "prime") == 0) { //prime은 뉴턴식 미분, 
            append_str(out_buf, max_len, "\\left("); //f'(x)로 쓸 수도 있지만 여러번 미분하는 케이스도 고려
            ast_to_latex(node->left, out_buf, max_len);
            append_str(out_buf, max_len, "\\right)'");
            return;
        }
        if (strcmp(node->value, "gamma") == 0) {
            append_str(out_buf, max_len, "\\left(");
            ast_to_latex(node->left, out_buf, max_len);
            append_str(out_buf, max_len, "-1\\right)!");
            return;
        }
        // 기존 일반 삼각·로그 함수 처리...
        append_str(out_buf, max_len, "\\");
        append_str(out_buf, max_len, node->value);
        append_str(out_buf, max_len, "\\left(");
        ast_to_latex(node->left, out_buf, max_len);
        append_str(out_buf, max_len, "\\right)");
        return;
    }
    // 4. 다중 인자 미적분 연산자 (lim, sum, int) & 분기 연산자
    if (node->type == NODE_SPECIAL_OP) 
    {
        // 함수 분기 연산자
        if (strcmp(node->value, "restrict") == 0 && node->arg_count == 2)
        {
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, " \\; \\left(");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "\\right)");
        }
        else if (strcmp(node->value, "piecewise") == 0 && node->arg_count >= 2)
        {
            append_str(out_buf, max_len, "\\left\\{ \\begin{array}{ll} ");
            for (int i = 0; i + 1 < node->arg_count; i += 2)
            {
                if (i > 0) append_str(out_buf, max_len, " \\\\ ");
                ast_to_latex(node->args[i], out_buf, max_len);
                append_str(out_buf, max_len, ", & ");
                ast_to_latex(node->args[i + 1], out_buf, max_len);
            }
            append_str(out_buf, max_len, " \\end{array} \\right.");
        }
        
        // 다중 인자 미적분 연산자
        else if (strcmp(node->value, "lim") == 0 && node->arg_count == 3) 
        {
            append_str(out_buf, max_len, "\\lim_{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, " \\to ");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "} ");
            ast_to_latex(node->args[2], out_buf, max_len);
        }
        else if (strcmp(node->value, "sum") == 0 && node->arg_count == 4) 
        {
            append_str(out_buf, max_len, "\\sum_{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, "=");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "}^{");
            ast_to_latex(node->args[2], out_buf, max_len);
            append_str(out_buf, max_len, "} ");
            ast_to_latex(node->args[3], out_buf, max_len);
        }
        else if (strcmp(node->value, "prod") == 0 && node->arg_count == 4)
        {
            append_str(out_buf, max_len, "\\prod_{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, "=");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "}^{");
            ast_to_latex(node->args[2], out_buf, max_len);
            append_str(out_buf, max_len, "} ");
            ast_to_latex(node->args[3], out_buf, max_len);
        }
        else if (strcmp(node->value, "int") == 0 && node->arg_count == 4) 
        {
            append_str(out_buf, max_len, "\\int_{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, "}^{");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "} ");
            ast_to_latex(node->args[2], out_buf, max_len);
            append_str(out_buf, max_len, " \\, d");
            ast_to_latex(node->args[3], out_buf, max_len);
        }
        else if (strcmp(node->value, "frac") == 0 && node->arg_count == 2) 
        {
            append_str(out_buf, max_len, "\\frac{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, "}{");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "}");
        }
        else if (strcmp(node->value, "logbase") == 0 && node->arg_count == 2) 
        {
            append_str(out_buf, max_len, "\\log_{");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, "}\\left(");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "\\right)");
        }
        else if (strcmp(node->value, "indef_int") == 0 && node->arg_count == 2) 
        {
            append_str(out_buf, max_len, "\\int ");
            ast_to_latex(node->args[0], out_buf, max_len);
            append_str(out_buf, max_len, " \\, d");
            ast_to_latex(node->args[1], out_buf, max_len);
        }
        else if (strcmp(node->value, "diff") == 0 && node->arg_count == 3) 
        {
            // \frac{d^{차수}}{d변수^{차수}} 피미분식
            append_str(out_buf, max_len, "\\frac{d^{");
            ast_to_latex(node->args[2], out_buf, max_len);
            append_str(out_buf, max_len, "}}{d");
            ast_to_latex(node->args[1], out_buf, max_len);
            append_str(out_buf, max_len, "^{");
            ast_to_latex(node->args[2], out_buf, max_len);
            append_str(out_buf, max_len, "}} ");
            ast_to_latex(node->args[0], out_buf, max_len);
        }
        return;
    }
}

#pragma endregion
