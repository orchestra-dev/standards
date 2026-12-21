import re
from ast import (
    AST,
    Add,
    Attribute,
    BinOp,
    Call,
    Constant,
    FormattedValue,
    Interpolation,
    JoinedStr,
    List,
    Module,
    Starred,
    TemplateStr,
    Tuple,
    expr,
    iter_child_nodes,
)
from enum import Enum, auto
from re import DOTALL, IGNORECASE, VERBOSE, fullmatch
from typing import Final, final
lazy from collections.abc import Iterator

import tree_sitter_css
import tree_sitter_html
import tree_sitter_typescript
from checks.base.exceptions import RULES
from checks.base.guidance import Guided, Topic
from checks.base.imports import parsed_module
from checks.base.items import UNNAMED
from std.collections import FrozenList, FrozenOrderedDict, FrozenOrderedSet
from std.record import stateful
from std.result import Ok
from tree_sitter import Language, Node, Parser

from standards_python.rules.catalog import WEB_LITERAL
from standards_python.rules.source import Finding

GUIDANCE: Final = FrozenOrderedDict.of({
    WEB_LITERAL: Guided(
        note="put HTML in .html, CSS in .css, and scripts in .ts or .tsx assets",
        topic=Topic.TEXT,
    ),
})

HTML: Final = Language(tree_sitter_html.language())
CSS: Final = Language(tree_sitter_css.language())
TYPESCRIPT: Final = Language(tree_sitter_typescript.language_typescript())
TSX: Final = Language(tree_sitter_typescript.language_tsx())
SLOT: Final = "__standards_value__"

HTML_TAGS: Final = FrozenOrderedSet((
    "a",
    "abbr",
    "address",
    "area",
    "article",
    "aside",
    "audio",
    "b",
    "base",
    "bdi",
    "bdo",
    "blockquote",
    "body",
    "br",
    "button",
    "canvas",
    "caption",
    "cite",
    "code",
    "col",
    "colgroup",
    "data",
    "datalist",
    "dd",
    "del",
    "details",
    "dfn",
    "dialog",
    "div",
    "dl",
    "dt",
    "em",
    "embed",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "head",
    "header",
    "hgroup",
    "hr",
    "html",
    "i",
    "iframe",
    "img",
    "input",
    "ins",
    "kbd",
    "label",
    "legend",
    "li",
    "link",
    "main",
    "map",
    "mark",
    "math",
    "menu",
    "meta",
    "meter",
    "nav",
    "noscript",
    "object",
    "ol",
    "optgroup",
    "option",
    "output",
    "p",
    "picture",
    "pre",
    "progress",
    "q",
    "rp",
    "rt",
    "ruby",
    "s",
    "samp",
    "script",
    "search",
    "section",
    "select",
    "slot",
    "small",
    "source",
    "span",
    "strong",
    "style",
    "sub",
    "summary",
    "sup",
    "svg",
    "table",
    "tbody",
    "td",
    "template",
    "textarea",
    "tfoot",
    "th",
    "thead",
    "time",
    "title",
    "tr",
    "track",
    "u",
    "ul",
    "var",
    "video",
    "wbr",
))
DECLARATION_WORD: Final = re.compile(
    r"(?:break|const|continue|export|import|let|return|throw|type|var)\b",
)
OPTION: Final = re.compile(r"--[\w-]+(?:=|$)")
RUST_CONST: Final = re.compile(
    r"const \w+\s*:\s*(?:&(?:mut\s+)?\w+|[ui](?:8|16|32|64|128|size)|f(?:32|64))\s*="
)
STARTING_TAG: Final = re.compile(r"</?([a-zA-Z][\w:-]*)(?=[\s/>])")
CLOSING_TAG: Final = re.compile(r"</([a-zA-Z][\w-]*)\s*>")
HTML_ATTRIBUTE: Final = re.compile(
    r"""
    (?P<name>on[a-z]+|style)\s*=\s*
    (?:(?P<quote>["'])(?P<quoted>.*)(?P=quote)|(?P<bare>[^"'\s<>=`]+))
    """,
    IGNORECASE | DOTALL | VERBOSE,
)
HTML_NODES: Final = FrozenOrderedSet((
    "start_tag",
    "self_closing_tag",
    "end_tag",
))
JS_EXPRESSION: Final = FrozenOrderedSet((
    "assignment_expression",
    "augmented_assignment_expression",
    "call_expression",
    "member_expression",
    "new_expression",
    "subscript_expression",
    "update_expression",
))
CSS_PROPERTY: Final = re.compile(
    r"""
    --[\w-]+ | (?:-(?:webkit|moz|ms|o)-)?
    (?:
        accent-color|align|animation|appearance|aspect-ratio|backdrop-filter
        |background|border|bottom|box|caret-color|clear|clip|color|column
        |contain|content|cursor|display|fill|filter|flex|float|font|gap|grid
        |height|inset|isolation|justify|left|letter-spacing|line-height|list-style
        |margin|max|min|mix-blend-mode|object|opacity|order|outline|overflow
        |padding|perspective|place|pointer-events|position|resize|right|row-gap
        |scroll|shape|stroke|table-layout|text|top|touch-action|transform
        |transition|unicode-bidi|user-select|vertical-align|visibility|white-space
        |width|word|writing-mode|z-index
    )(?:-[\w-]+)?
    """,
    VERBOSE,
)
CSS_AT_RULE: Final = re.compile(
    r"""
    @(?:charset|container|counter-style|font-face|font-feature-values
        |import|keyframes|layer|media|namespace|page|property|scope|starting-style
        |supports)\b
    """,
    VERBOSE,
)
SCRIPT_DECLARATIONS: Final = FrozenOrderedSet((
    "abstract_class_declaration",
    "class_declaration",
    "enum_declaration",
    "export_statement",
    "function_declaration",
    "generator_function_declaration",
    "interface_declaration",
    "internal_module",
))
SCRIPT_FUNCTIONS: Final = FrozenOrderedSet(("alert", "requestAnimationFrame"))
SCRIPT_GLOBALS: Final = SCRIPT_FUNCTIONS | FrozenOrderedSet((
    "console",
    "customElements",
    "document",
    "globalThis",
    "history",
    "localStorage",
    "navigator",
    "performance",
    "sessionStorage",
    "window",
))
DOM_MEMBERS: Final = FrozenOrderedSet((
    "addEventListener",
    "appendChild",
    "classList",
    "createElement",
    "innerHTML",
    "getElementById",
    "outerHTML",
    "querySelector",
    "querySelectorAll",
    "removeEventListener",
    "setAttribute",
    "textContent",
))


@final
class Asset(Enum):
    HTML = "HTML source", "an .html file"
    CSS = "CSS source", "a .css file"
    SCRIPT = "JavaScript or TypeScript source", "a .ts file"
    JSX = "JSX source", "a .tsx file"


def joined_parts(node: Call) -> tuple[expr, List | Tuple] | None:
    match node:
        case Call(
            func=Attribute(value=separator, attr="join"),
            args=[List() | Tuple() as parts],
            keywords=[],
        ):
            return separator, parts
        case _:
            return None


def concatenated(left: expr, right: expr) -> str | bytes | None:
    first, second = literal(left), literal(right)
    match first, second:
        case str(), str():
            return first + second
        case bytes(), bytes():
            return first + second
        case _:
            return None


def joined(separator: expr, parts: List | Tuple) -> str | bytes | None:
    values = FrozenList((element, literal(element)) for element in parts.elts)
    if any(isinstance(element, Starred) for element, _ in values):
        return None
    match literal(separator):
        case str() as text:
            return text.join(
                part if isinstance(part, str) else SLOT for _, part in values
            )
        case bytes() as raw:
            return raw.join(
                part if isinstance(part, bytes) else SLOT.encode()
                for _, part in values
            )
        case _:
            return None


def literal(node: AST) -> str | bytes | None:
    match node:
        case Constant(value=str() | bytes() as value):
            return value
        case JoinedStr(values=values) | TemplateStr(values=values):
            return "".join(
                value if isinstance(value := literal(part), str) else SLOT
                for part in values
            )
        case BinOp(left=left, op=Add(), right=right):
            return concatenated(left, right)
        case Call() if (parts := joined_parts(node)) is not None:
            return joined(*parts)
        case _:
            return None


def descendants(node: Node) -> Iterator[Node]:
    yield node
    for child in node.named_children:
        yield from descendants(child)


def tree(language: Language, source: str) -> Node:
    return Parser(language).parse(source.encode(errors="replace")).root_node


def html_name(name: str) -> bool:
    return name.lower() in HTML_TAGS or ("-" in name and ":" not in name)


def written(node: Node) -> str:
    return (node.text or b"").decode()


def tag_name(node: Node) -> str:
    child = next(iter(node.named_children), None)
    return (
        written(child) if child is not None and child.type == "tag_name" else ""
    )


def valid_tag(node: Node) -> bool:
    return (
        node.type in HTML_NODES
        and not node.has_error
        and html_name(tag_name(node))
    )


def css_tree(source: str) -> Node:
    prepared = source if source.endswith((";", "}")) else f"{source};"
    return tree(CSS, prepared)


def inline_attribute(source: str) -> bool:
    attribute = HTML_ATTRIBUTE.fullmatch(source)
    if attribute is None:
        return False
    value = (attribute["quoted"] or attribute["bare"] or "").strip()
    if attribute["name"].lower() != "style":
        script = tree(TYPESCRIPT, value)
        return not script.has_error and bool(script.named_child_count)
    declarations = css_tree(value)
    return not declarations.has_error and any(
        node.type == "declaration" for node in declarations.named_children
    )


def html_doctype(node: Node) -> bool:
    words = written(node).lower().rstrip(">").split(maxsplit=2)
    return node.type == "doctype" and FrozenList(words[1:2]) == ("html",)


def markup(source: str) -> bool:
    if not source.startswith("<"):
        return inline_attribute(source)
    if fullmatch(r"<[A-Z]>", source):
        return False
    closing = CLOSING_TAG.fullmatch(source)
    if closing is not None:
        return html_name(closing[1])
    parsed = tree(HTML, source)
    if source.startswith("<!"):
        return any(
            child.type == "comment" or html_doctype(child)
            for child in parsed.named_children
        )
    head = STARTING_TAG.match(source)
    return (
        head is not None
        and html_name(head[1])
        and any(valid_tag(node) for node in descendants(parsed))
    )


def has_initializer(node: Node) -> bool:
    return any(
        child.child_by_field_name("value") is not None
        or child.child_by_field_name("type") is not None
        for child in node.named_children
    )


def script_statement(node: Node, *, python: Module | None) -> bool:
    match node.type:
        case "import_statement":
            return any(child.type == "string" for child in descendants(node))
        case "lexical_declaration" | "variable_declaration":
            return has_initializer(node) or written(node).endswith(";")
        case "type_alias_declaration":
            value = node.child_by_field_name("value")
            return python is None or (
                value is not None
                and value.type == "predefined_type"
                and written(value)
                in {
                    "any",
                    "bigint",
                    "boolean",
                    "never",
                    "number",
                    "string",
                    "unknown",
                }
            )
        case (
            "throw_statement"
            | "if_statement"
            | "try_statement"
            | "switch_statement"
            | "for_statement"
            | "for_in_statement"
            | "while_statement"
            | "do_statement"
        ):
            return python is None
        case "return_statement" | "break_statement" | "continue_statement":
            return written(node).endswith(";")
        case _:
            return python is None and node.type in SCRIPT_DECLARATIONS


def web_reference(node: Node) -> bool:
    match node.type:
        case "identifier":
            parent = node.parent
            if parent is not None and parent.type == "call_expression":
                return written(node) in SCRIPT_FUNCTIONS
            return (
                written(node) in SCRIPT_GLOBALS
                and parent is not None
                and parent.type
                in {
                    "arguments",
                    "member_expression",
                    "subscript_expression",
                }
            )
        case "property_identifier":
            return written(node) in DOM_MEMBERS
        case "import" | "arrow_function":
            return True
        case _:
            return False


def browser_call(node: Node) -> bool:
    callee = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")
    return (
        callee is not None
        and written(callee) in {"fetch", "require"}
        and arguments is not None
        and arguments.type == "arguments"
    )


@final
class ExpressionForm(Enum):
    TERMINATED_STATEMENT = auto()
    FRAGMENT = auto()


@final
@stateful
class ScriptContext:
    python: Module | None
    statement_count: int

    def form(self, node: Node) -> ExpressionForm:
        unambiguous = self.statement_count == 1 or self.python is None
        if unambiguous and written(node).endswith(";"):
            return ExpressionForm.TERMINATED_STATEMENT
        return ExpressionForm.FRAGMENT


def script_call(node: Node, *, form: ExpressionForm) -> bool:
    arguments = node.child_by_field_name("arguments")
    if arguments is not None and arguments.type == "template_string":
        return any(web_reference(child) for child in descendants(node))
    return (
        browser_call(node)
        or form is ExpressionForm.TERMINATED_STATEMENT
        or any(web_reference(child) for child in descendants(node))
    )


def script_expression(node: Node, *, form: ExpressionForm) -> bool:
    match node.type:
        case "member_expression" if written(node).endswith((
            ".py",
            ".pyw",
            ".pyi",
        )):
            return False
        case "arrow_function":
            return True
        case "call_expression":
            return script_call(node, form=form)
        case _ if node.type not in JS_EXPRESSION:
            return False
        case _:
            pass
    return (
        any(web_reference(child) for child in descendants(node))
        or (node.type == "assignment_expression" and ".style." in written(node))
        or (
            form is ExpressionForm.TERMINATED_STATEMENT
            and node.type == "new_expression"
        )
    )


def script_evidence(node: Node, *, context: ScriptContext) -> bool:
    if node.type != "expression_statement":
        return script_statement(node, python=context.python)
    form = context.form(node)
    return any(
        script_expression(child, form=form) for child in node.named_children
    )


def is_script(program: Node, *, source: str) -> bool:
    if program.has_error or RUST_CONST.match(source):
        return False
    parsed = parsed_module(source)
    statements = program.named_children
    context = ScriptContext(
        python=parsed.value if isinstance(parsed, Ok) else None,
        statement_count=len(statements),
    )
    return any(script_evidence(node, context=context) for node in statements)


def jsx_element(node: Node) -> bool:
    match node.type:
        case "jsx_element":
            head = node.child_by_field_name("open_tag")
        case "jsx_self_closing_element":
            head = node
        case _:
            return False
    name = head.child_by_field_name("name") if head is not None else None
    return (
        name is None
        or written(name)[:1].isupper()
        or name.type == "member_expression"
        or any(child.type == "jsx_expression" for child in descendants(node))
    )


def has_jsx(program: Node, *, source: str) -> bool:
    if program.has_error:
        return False
    expressive = any(
        child.type == "call_expression"
        for statement in program.named_children
        if statement.type == "expression_statement"
        for child in statement.named_children
    )
    if expressive or is_script(program, source=source):
        return any(
            node.type in {"jsx_element", "jsx_self_closing_element"}
            for node in descendants(program)
        )
    return any(jsx_element(node) for node in descendants(program))


PYTHON_ANNOTATIONS: Final = FrozenOrderedSet((
    "bool",
    "bytes",
    "complex",
    "dict",
    "float",
    "frozenset",
    "int",
    "list",
    "object",
    "set",
    "str",
    "tuple",
    "None",
))


def css_declaration(node: Node) -> bool:
    name = next(iter(node.named_children), None)
    _, _, value = written(node).partition(":")
    annotation = value.removesuffix(";").strip()
    return (
        annotation not in PYTHON_ANNOTATIONS
        and node.type == "declaration"
        and name is not None
        and CSS_PROPERTY.fullmatch(written(name)) is not None
    )


def css_selector(node: Node) -> bool:
    selector = next(iter(node.named_children), None)
    if selector is None or selector.type != "selectors":
        return False
    text = written(selector)
    return text.lower() in HTML_TAGS or text.startswith((".", "#", "[", ":"))


def css_rule(node: Node) -> bool:
    if node.type != "rule_set":
        return css_declaration(node)
    return any(
        child.type == "declaration" for child in descendants(node)
    ) or css_selector(node)


def stylesheet(source: str) -> bool:
    if not source.startswith("@") and ":" not in source and "{" not in source:
        return False
    parsed = css_tree(source)
    return not parsed.has_error and (
        CSS_AT_RULE.match(source) is not None
        or any(css_rule(node) for node in parsed.named_children)
    )


def embedded_markup(source: str) -> bool:
    if source.startswith(("{", "[", '"', "'")) or "</" not in source:
        return False
    parsed = tree(HTML, source)
    return not parsed.has_error and any(
        node.type == "end_tag"
        and valid_tag(node)
        and written(node).startswith("</")
        for node in descendants(parsed)
    )


def asset_for(source: str) -> Asset | None:
    html = markup(source)
    if html and ("{" not in source or SLOT in source):
        return Asset.HTML
    if is_script(tree(TYPESCRIPT, source), source=source):
        return Asset.SCRIPT
    if "<" in source and has_jsx(tree(TSX, source), source=source):
        return Asset.JSX
    if html or embedded_markup(source):
        return Asset.HTML
    return Asset.CSS if stylesheet(source) else None


def source_asset(value: str | bytes | None) -> Asset | None:
    if value is None:
        return None
    text = value.decode(errors="replace") if isinstance(value, bytes) else value
    source = text.strip()
    if OPTION.match(source):
        return None
    if not DECLARATION_WORD.match(source) and not any(
        char in source for char in "<{(:;=@.'\""
    ):
        return None
    return asset_for(source)


def substitutions(node: AST) -> Iterator[expr]:
    match node:
        case (
            FormattedValue(value=value, format_spec=spec)
            | Interpolation(value=value, format_spec=spec)
        ):
            yield value
            if spec is not None:
                yield from substitutions(spec)
        case Call() if (parts := joined_parts(node)) is not None:
            separator, elements = parts
            yield from substitutions(separator)
            for value in elements.elts:
                if literal(value) is None:
                    yield value
                else:
                    yield from substitutions(value)
        case _:
            for child in iter_child_nodes(node):
                yield from substitutions(child)


def interpolated_findings(node: AST) -> Iterator[Finding]:
    for value in substitutions(node):
        yield from findings(value)


def findings(node: AST) -> Iterator[Finding]:
    match node:
        case expr() if (asset := source_asset(literal(node))) is not None:
            language, destination = asset.value
            yield Finding(
                line=node.lineno,
                column=node.col_offset,
                code=RULES,
                message=f"Move this {language} into {destination}",
                scope=WEB_LITERAL,
                item=UNNAMED,
            )
            yield from interpolated_findings(node)
        case JoinedStr() | TemplateStr():
            yield from interpolated_findings(node)
        case _:
            for child in iter_child_nodes(node):
                yield from findings(child)
