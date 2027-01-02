#pragma once
#include "lexer.h"
#include <cstdio>
#include <string>
#include <string_view>

namespace mc {
inline const char *message(uint error) {
    switch (error) {
        case BadChar: return "invalid or unsupported character";
        case BadLiteral: return "expected a single byte character, one wide character or a supported escape";
        case BadNumber: return "invalid or out-of-range integer literal";
        case BadReal: return "invalid floating-point literal";
        case RegisterAddress: return "cannot take the address of a register variable";
        case RowLimit: return "array row type limit exceeded";
        case UnionLimit: return "too many union subobjects in a designated initializer";
        case BadInline: return "inline requires a function declaration";
        case BadNoreturn: return "_Noreturn requires a function declaration";
        case BadOffset: return "expected a complete struct or union and a member path in offsetof";
        case UnclosedComment: return "unterminated block comment";
        case NoPreprocessor: return "unexpected # outside a preprocessor directive";
        case PPDirective: return "invalid or unsupported preprocessor directive";
        case PPLine: return "expected #line with a decimal number from 1 through 2147483647 and an optional filename";
        case PPName: return "expected a macro identifier";
        case PPParameters: return "invalid or unsupported macro parameter list";
        case PPVariadic: return "__VA_ARGS__ requires a variadic macro replacement list";
        case PPOptional: return "expected __VA_OPT__(...) in a variadic macro, without nested __VA_OPT__";
        case PPHash: return "macro stringification requires a parameter after #";
        case PPPaste: return "expected an operand on each side of ##";
        case PPBadPaste: return "token paste does not form a single preprocessing token";
        case PPRedefined: return "conflicting macro redefinition";
        case PPPredefined: return "cannot redefine or undefine a predefined macro";
        case PPArity: return "wrong number of macro arguments";
        case PPUnclosedCall: return "unterminated macro call";
        case PPExpression: return "invalid preprocessor expression";
        case PPBranch: return "misplaced conditional directive";
        case PPUnclosedIf: return "unterminated conditional directive";
        case PPInclude: return "expected a literal header name or a macro expanding to one";
        case PPIncludeDepth: return "include nesting limit exceeded";
        case PPNotFound: return "preprocessor could not find header";
        case PPEmbed: return "invalid #embed resource name, parameter or limit";
        case PPResource: return "preprocessor could not find embedded resource";
        case PPError: return "active #error directive";
        case PPLimit: return "preprocessor resource limit exceeded";
        case PPTooLarge: return "preprocessed source exceeds 16 MiB";
        case BadString: return "unterminated string or unsupported string escape";
        case MixedEncoding: return "incompatible string encoding prefixes";
        case BadType: return "incompatible or unsupported type";
        case BadGeneric: return "expected a complete object type or default and an expression in generic selection";
        case DuplicateGeneric: return "duplicate or ambiguous association in generic selection";
        case NoGeneric: return "no matching association or default in generic selection";
        case BadConstexpr: return "expected a constexpr object with an exactly representable constant initializer";
        case BadAssertion: return "expected an integer constant expression and optional string in static assertion";
        case AssertionFailed: return "static assertion failed";
        case BadPointer: return "invalid pointer operation";
        case BadLvalue: return "expected a modifiable lvalue";
        case BadArray: return "expected a positive constant array bound or initializer";
        case BadFlexible: return "invalid flexible array member or use of its enclosing record";
        case BadOverflow: return "overflow builtin requires integer operands and a writable integer result pointer";
        case BadChoice: return "expected an integer constant condition and two expressions in __builtin_choose_expr";
        case BadTypeOf: return "expected a supported type name or expression in typeof";
        case BadTypeQuery: return "expected two type names in __builtin_types_compatible_p";
        case BadStmtExpr: return "statement expressions require a GNU mode (such as -std=gnu99) inside a function";
        case StmtExprContext: return "statement expression is unsupported in this context";
        case BadAutoType: return "expected one initialized variable with C23 auto or GNU __auto_type";
        case BadRange: return "expected an ascending GNU range of scalar array elements";
        case BadAlignment: return "invalid alignment (expected a power of two through 4096 bytes)";
        case ThreadAlignment: return "invalid alignment for thread-local storage (maximum 16 bytes)";
        case BadAttribute: return "unsupported or malformed declaration attribute";
        case BadLinkLabel: return "invalid assembler label on declaration";
        case AttributeConflict: return "conflicting declaration attributes";
        case BadSection: return "invalid or incompatible Mach-O section name";
        case SectionLimit: return "more than 32 custom Mach-O sections";
        case BadWeak: return "weak linkage requires an external symbol";
        case BadAlias: return "alias requires a compatible definition in this translation unit";
        case AliasCycle: return "cyclic alias declaration";
        case BadAsm: return "invalid inline assembly statement";
        case BadAsmDefinition: return "invalid file-scope arm64 assembly definition";
        case BadAsmConstraint: return "unsupported or conflicting assembly constraint";
        case BadAsmOperand: return "invalid inline assembly operand";
        case BadAsmClobber: return "invalid or reserved assembly clobber";
        case BadAsmInstruction: return "invalid or unsupported arm64 assembly instruction";
        case AsmLimit: return "inline assembly exceeds template, operand, register or instruction limit";
        case VariableInit: return "variable length array cannot have an initializer";
        case VariableJump: return "jump enters the scope of a variable length array or statement expression";
        case ArrayLimit: return "fixed local aggregates exceed 524288 bytes";
        case SparseLimit: return "active designated local initializers exceed 65536 bytes";
        case ArrayInit: return "invalid or excess array initializer or aggregate member value";
        case BadReturn: return "return value does not match function type";
        case BadObject: return "conflicting declarations for object";
        case ExternDefinition: return "block-scope extern declaration cannot define an object or function";
        case DuplicateObject: return "duplicate object definition";
        case StaticInit: return "expected a constant initializer for static storage";
        case StaticLimit: return "static storage limit exceeded";
        case IncompleteObject: return "incomplete array type";
        case BadTypedef: return "expected a supported typedef declaration";
        case AliasConflict: return "conflicting declaration of typedef name";
        case AliasLimit: return "too many typedefs or enumerators in translation unit";
        case AliasAsValue: return "typedef name used as a value";
        case BadEnum: return "expected a supported enum declaration";
        case UnknownEnum: return "expected a previously defined enum tag";
        case EnumConflict: return "conflicting declaration of enumerator";
        case TagConflict: return "conflicting declaration of tag";
        case EnumValue: return "expected an integer constant expression for enumerator";
        case EnumRange: return "enumerator value is outside the range of int";
        case BadEnumBase: return "expected an integer type as the underlying enum type";
        case FixedEnumRange: return "enumerator value is outside the range of its fixed underlying type";
        case EnumWidth: return "enumeration requires an integer type wider than 64 bits";
        case EnumLimit: return "too many enum types in translation unit";
        case BadRecord: return "expected a struct or union with typed fields";
        case BadBitField: return "invalid bit-field type or width";
        case BitFieldAddress: return "cannot take the address or size of a bit-field or apply typeof to it";
        case RedefinedRecord: return "duplicate struct or union definition";
        case IncompleteRecord: return "incomplete struct or union type";
        case DuplicateField: return "duplicate struct or union field";
        case UnknownField: return "unknown struct or union field";
        case BadMember: return "use '.' on a struct or union, or '->' on a pointer to one";
        case RecordLimit: return "struct or union layout limit exceeded";
        case CallLimit: return "aggregate argument and result temporaries exceed 1 MiB";
        case RecordCopy: return "expected a compatible struct or union value";
        case BadTopLevel: return "expected a function declaration or object declaration";
        case ExpectedName: return "expected an identifier";
        case ExpectedParam: return "expected a typed parameter";
        case TooManyArgs: return "at most 32 parameters with declared types are supported";
        case BadVaStart: return "va_start requires the last named parameter of a variadic function";
        case BadVaArg: return "va_arg requires a modifiable va_list and a complete promoted argument type";
        case DuplicateLabel: return "duplicate statement label";
        case UnknownLabel: return "goto refers to an undefined label";
        case BadThreadStorage: return "invalid thread-local declaration (block scope requires static or extern)";
        case ThreadMismatch: return "conflicting thread-local storage in declarations";
        case UnknownLabelAddress: return "address of an undefined label";
        case BadLabelPointer: return "computed goto requires an object pointer";
        case MissingLabelAddress: return "computed goto requires a label address in this function";
        case BadDesignator: return "invalid initializer designator or array index";
        case BadSignature: return "conflicting function declarations";
        case CallbackLimit: return "more than 512 function pointer signatures";
        case BadCallback: return "invalid function pointer declaration or pointer to array";
        case DuplicateFunction: return "duplicate function definition";
        case MissingParamName: return "function definition requires named parameters";
        case IdentifierParameters: return "invalid identifier list or missing typed parameter declaration";
        case DuplicateName: return "duplicate name in this scope";
        case MissingBody: return "expected a function body";
        case GroupedDefinition: return "a function definition must stand alone";
        case StaticForInit: return "a for initializer requires automatic storage";
        case BadBrace: return "unmatched brace";
        case TooManySymbols: return "too many symbols in translation unit";
        case LargeFunction: return "function body exceeds 131072 tokens";
        case ExpectedSemi: return "expected ';'";
        case ExpectedWhile: return "expected 'while' after do body";
        case ExpectedParen: return "expected matching parentheses";
        case ExpectedColon: return "expected ':' in conditional expression";
        case UnexpectedColon: return "unexpected ':' without matching '?'";
        case ExpectedExpr: return "expected an integer expression";
        case UnknownName: return "unknown variable";
        case BadCall: return "unknown function or called a non-function";
        case Arity: return "wrong number of arguments";
        case BadStatement: return "expected a statement";
        case BadLoopExit: return "continue outside a loop";
        case BadBreak: return "break outside a loop or switch";
        case BadSwitch: return "switch requires an integer expression";
        case OutsideSwitch: return "case or default label outside a switch";
        case BadCaseValue: return "expected an integer constant expression for case";
        case MissingCaseColon: return "expected ':' after switch label";
        case DuplicateCase: return "duplicate case value after conversion";
        case DuplicateDefault: return "multiple default labels in one switch";
        case TooManyLocals: return "too many live local variables";
        case DeepNesting: return "nesting limit exceeded";
        case Capacity: return "compiler arena capacity exceeded";
        case EmptyUnit: return "expected at least one function definition or object definition";
        case Reserved: return "unsupported C keyword";
        default: return "unknown compiler error";
    }
}

inline void diagnose(FILE *err, const std::string &path, std::string_view src, Diagnostic d,
                     size_t line = 1, size_t start = 0) {
    for (size_t j = start; j < d.pos && j < src.size(); ++j) {
        if (src[j] == '\n' || (src[j] == '\r' && (j + 1 == src.size() || src[j + 1] != '\n'))) {
            start = j + 1;
            ++line;
        }
    }
    std::fprintf(err, "%s:%zu:%zu: error: %s\n", path.c_str(), line, d.pos - start + 1, message(d.error));
    size_t end = src.find_first_of("\r\n", start);
    if (end == std::string::npos) end = src.size();
    if (end > start && end - start <= 180) {
        // An invalid UTF-8 sequence may itself be the diagnostic. Keep
        // the excerpt printable and preserve byte columns in the header.
        auto bytes = reinterpret_cast<const uchar *>(src.data());
        std::string excerpt, indent;
        for (uint j = uint(start); j < end;) {
            uint c = bytes[j], next = j + 1;
            bool valid = c >= 128 ? decodeUTF8(bytes, next, uint(end), c) != None
                                  : (c >= 32 && c != 127) || c == '\t';
            if (valid) excerpt.append(src, j, next - j);
            else {
                char escape[5];
                std::snprintf(escape, sizeof(escape), "\\x%02x", c);
                excerpt += escape;
                next = j + 1;
            }
            if (j < d.pos) indent.append(valid ? 1 : 4, c == '\t' ? '\t' : ' ');
            j = next;
        }
        std::fprintf(err, "%s\n%s^\n", excerpt.c_str(), indent.c_str());
    }
}
} // namespace mc
