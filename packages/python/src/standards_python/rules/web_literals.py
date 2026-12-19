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
    Starred,
    TemplateStr,
    Tuple,
    expr,
    iter_child_nodes,
)
from enum import Enum
from typing import Final, final
lazy from collections.abc import Iterator

import tree_sitter_css
import tree_sitter_html
import tree_sitter_typescript
from checks.base.exceptions import RULES, RuleId
from checks.base.guidance import Guided, Topic
from checks.base.items import UNNAMED
from std.collections import FrozenOrderedDict, FrozenOrderedSet
from std.result import Ok
from tree_sitter import Language, Node, Parser

from standards_python.rules.items import parsed_module
from standards_python.rules.source import Finding

WEB_LITERAL: Final = RuleId("web-literal-source")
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

HTML_TAGS: Final = FrozenOrderedSet([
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
])
DECLARATION_WORD: Final = re.compile(r"(?:export|import|type|let|const|var)\b")
OPTION: Final = re.compile(r"--[\w-]+(?:=|$)")
RUST_CONST: Final = re.compile(
    r"const \w+\s*:\s*(?:&(?:mut\s+)?\w+|[ui](?:8|16|32|64|128|size)|f(?:32|64))\s*="
)
CLOSING_TAG: Final = re.compile(r"</([a-zA-Z][\w-]*)\s*>")
HTML_ATTRIBUTE: Final = re.compile(
    r"""(?:on[a-zA-Z]+|style)\s*=\s*(?:["']|[^\s>]+)""",
    re.IGNORECASE,
)
HTML_NODES: Final = FrozenOrderedSet((
    "start_tag",
    "self_closing_tag",
    "end_tag",
))
JS_EXPRESSION: Final = FrozenOrderedSet([
    "assignment_expression",
    "augmented_assignment_expression",
    "call_expression",
    "member_expression",
    "new_expression",
    "subscript_expression",
    "update_expression",
])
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
    re.VERBOSE,
)
CSS_AT_RULE: Final = re.compile(
    r"""
    @(?:charset|container|counter-style|font-face|font-feature-values
        |import|keyframes|layer|media|namespace|page|property|scope|starting-style
        |supports)\b
    """,
    re.VERBOSE,
)
SCRIPT_DECLARATIONS: Final = FrozenOrderedSet([
    "abstract_class_declaration",
    "class_declaration",
    "enum_declaration",
    "export_statement",
    "function_declaration",
    "generator_function_declaration",
    "interface_declaration",
    "internal_module",
    "type_alias_declaration",
])
SCRIPT_GLOBALS: Final = FrozenOrderedSet([
    "alert",
    "console",
    "customElements",
    "document",
    "globalThis",
    "history",
    "localStorage",
    "navigator",
    "performance",
    "requestAnimationFrame",
    "sessionStorage",
    "window",
])
DOM_MEMBERS: Final = FrozenOrderedSet([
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
])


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
    if any(isinstance(element, Starred) for element in parts.elts):
        return None
    match literal(separator):
        case str() as text:
            return text.join(
                part if isinstance(part := literal(element), str) else SLOT
                for element in parts.elts
            )
        case bytes() as raw:
            return raw.join(
                part
                if isinstance(part := literal(element), bytes)
                else SLOT.encode()
                for element in parts.elts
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


def markup(source: str) -> bool:
    if HTML_ATTRIBUTE.match(source):
        return not tree(HTML, f"<div {source}></div>").has_error
    if not source.startswith("<") or re.fullmatch(r"<[A-Z]>", source):
        return False
    closing = CLOSING_TAG.fullmatch(source)
    if closing is not None:
        return html_name(closing[1])
    parsed = tree(HTML, source)
    return any(valid_tag(node) for node in descendants(parsed)) or (
        source.lower().startswith(("<!doctype html", "<!--"))
        and not parsed.has_error
        and any(
            child.type in {"doctype", "comment"}
            for child in parsed.named_children
        )
    )


def has_initializer(node: Node) -> bool:
    return any(
        child.child_by_field_name("value") is not None
        or child.child_by_field_name("type") is not None
        for child in node.named_children
    )


def script_statement(node: Node, *, python: bool) -> bool:
    match node.type:
        case "import_statement":
            return not python and any(
                child.type == "string" for child in descendants(node)
            )
        case "lexical_declaration" | "variable_declaration":
            return has_initializer(node) or written(node).endswith(";")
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
            return not python
        case "return_statement" | "break_statement" | "continue_statement":
            return written(node).endswith(";")
        case _:
            return not python and node.type in SCRIPT_DECLARATIONS


def web_reference(node: Node) -> bool:
    match node.type:
        case "identifier":
            return written(node) in SCRIPT_GLOBALS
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


def script_expression(node: Node, *, terminated: bool) -> bool:
    if node.type == "arrow_function":
        return True
    if node.type not in JS_EXPRESSION:
        return False
    if node.type == "call_expression":
        arguments = node.child_by_field_name("arguments")
        if arguments is not None and arguments.type == "template_string":
            return False
        if browser_call(node) or terminated:
            return True
    return (
        any(web_reference(child) for child in descendants(node))
        or (node.type == "assignment_expression" and ".style." in written(node))
        or (terminated and node.type == "new_expression")
    )


def expression_evidence(node: Node, *, standalone: bool) -> bool:
    text = written(node)
    terminated = standalone and text.endswith(";")
    return any(
        script_expression(child, terminated=terminated)
        for child in node.named_children
    )


def script_evidence(node: Node, *, python: bool, standalone: bool) -> bool:
    return (
        expression_evidence(node, standalone=standalone)
        if node.type == "expression_statement"
        else script_statement(node, python=python)
    )


def is_script(program: Node, *, source: str) -> bool:
    if program.has_error or RUST_CONST.match(source):
        return False
    # The TypeScript grammar accepts some Python examples and data as expressions.
    python = isinstance(parsed_module(source), Ok)
    statements = program.named_children
    single = len(statements) == 1
    return any(
        script_evidence(node, python=python, standalone=single or not python)
        for node in statements
    )


def jsx_element(node: Node) -> bool:
    match node.type:
        case "jsx_element":
            head = node.child_by_field_name("open_tag")
        case "jsx_self_closing_element":
            head = node
        case _:
            return False
    name = head.child_by_field_name("name") if head is not None else None
    if name is None:
        return True
    return (
        written(name)[:1].isupper()
        or name.type == "member_expression"
        or any(child.type == "jsx_expression" for child in descendants(node))
    )


def has_jsx(program: Node) -> bool:
    return not program.has_error and any(
        jsx_element(node) for node in descendants(program)
    )


def stylesheet(source: str) -> bool:
    if ":" not in source and "{" not in source and not source.startswith("@"):
        return False
    parsed = tree(CSS, source if source.endswith((";", "}")) else f"{source};")
    if parsed.has_error:
        return False
    if CSS_AT_RULE.match(source):
        return True
    for child in parsed.named_children:
        if child.type == "rule_set" and any(
            node.type == "declaration" for node in descendants(child)
        ):
            return True
        if (
            child.type == "declaration"
            and (name := next(iter(child.named_children), None)) is not None
            and CSS_PROPERTY.fullmatch(written(name))
        ):
            return True
    return False


def asset_for(source: str) -> Asset | None:
    html = markup(source)
    if html and ("{" not in source or SLOT in source):
        return Asset.HTML
    if is_script(tree(TYPESCRIPT, source), source=source):
        return Asset.SCRIPT
    if "<" in source and has_jsx(tree(TSX, source)):
        return Asset.JSX
    if html:
        return Asset.HTML
    return Asset.CSS if stylesheet(source) else None


def source_asset(value: str | bytes | None) -> Asset | None:
    if value is None:
        return None
    text = value.decode(errors="replace") if isinstance(value, bytes) else value
    source = text.strip()
    if OPTION.match(source) or source.startswith("`"):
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
        case _:
            for child in iter_child_nodes(node):
                yield from substitutions(child)


def interpolated_findings(node: AST) -> Iterator[Finding]:
    for value in substitutions(node):
        yield from findings(value)


def inner_findings(node: AST) -> Iterator[Finding]:
    if isinstance(node, JoinedStr | TemplateStr):
        yield from interpolated_findings(node)
    else:
        for child in iter_child_nodes(node):
            yield from findings(child)


def findings(node: AST) -> Iterator[Finding]:
    if (
        isinstance(node, expr)
        and (asset := source_asset(literal(node))) is not None
    ):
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
    else:
        yield from inner_findings(node)
