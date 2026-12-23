use rustc_lexer::{FrontmatterAllowed, TokenKind, tokenize};
use rustc_span::{
    Symbol,
    def_id::CRATE_DEF_ID,
    hygiene::{
        ExpnData, ExpnId, ExpnKind, HygieneRemapper, LocalExpnId,
        LocalExpnIdRemapper, MacroKind,
    },
};

use crate::analysis::Analysis;

pub(crate) fn expansions(analysis: &mut Analysis<'_>) {
    let compiler = [
        ("matches", "matches_macro"),
        ("format", "format_macro"),
        ("write", "write_macro"),
        ("writeln", "writeln_macro"),
        ("env", "env_macro"),
        ("include_str", "include_str_macro"),
    ];
    let assertion = if analysis.tcx.sess.opts.test {
        "test-assertion"
    } else {
        "non-test-predicate"
    };
    let count = LocalExpnIdRemapper::with(|data| data.len());
    for index in 1..count {
        let expansion = LocalExpnId::from_usize(index).expn_data();
        let ExpnKind::Macro(MacroKind::Bang, name) = expansion.kind else {
            continue;
        };
        let tcx = analysis.tcx;
        if !expansion.call_site.from_expansion()
            && let Some(definition) = expansion.macro_def_id
            && tcx
                .is_diagnostic_item(Symbol::intern("assert_macro"), definition)
        {
            analysis.record(
                (CRATE_DEF_ID, expansion.call_site),
                assertion,
                "Standard predicate assertion".into(),
            );
            continue;
        }
        if let Some(definition) = expansion.macro_def_id
            && compiler.iter().any(|(_, item)| {
                tcx.is_diagnostic_item(Symbol::intern(item), definition)
            })
        {
            analysis.allowed_macros.extend(
                analysis
                    .site(expansion.call_site)
                    .filter(|_| !expansion.call_site.from_expansion()),
            );
            continue;
        }
        let definition_name =
            expansion.macro_def_id.map(|id| tcx.item_name(id));
        if vector(analysis, &expansion, name, definition_name) {
            continue;
        }
        if !expansion.call_site.from_expansion() {
            analysis.record(
                (CRATE_DEF_ID, expansion.call_site),
                "non-test-predicate",
                "Invocation has another macro definition".into(),
            );
        }
        if let Some((operation, _)) = compiler.iter().find(|(spelling, _)| {
            let candidate = Symbol::intern(spelling);
            name == candidate || definition_name == Some(candidate)
        }) {
            let origin = match expansion.macro_def_id {
                Some(id) => format!(
                    "{}::{}",
                    tcx.crate_name(id.krate),
                    tcx.def_path_str(id)
                ),
                None => "an unresolved definition".into(),
            };
            analysis.record((CRATE_DEF_ID, expansion.call_site), "construct-macro", format!(
                "this invocation resolves to {origin}. Use the standard library's `::std::{operation}!`"
            ));
        }
    }
}

fn source_context(analysis: &Analysis<'_>, mut parent: ExpnId) -> bool {
    let tcx = analysis.tcx;
    while parent != ExpnId::root() {
        let data = parent.expn_data();
        let Some(id) = data.macro_def_id else {
            return false;
        };
        let test = matches!(data.kind, ExpnKind::Macro(MacroKind::Attr, _))
            && tcx.sess.opts.test
            && !id.is_local()
            && tcx.item_name(id).as_str() == "test"
            && matches!(tcx.lang_items().sized_trait(), Some(sized) if sized.krate == id.krate);
        let assertion = ["assert_macro", "assert_eq_macro", "assert_ne_macro"]
            .iter()
            .any(|item| tcx.is_diagnostic_item(Symbol::intern(item), id));
        if !test && !assertion {
            return false;
        }
        parent = data.parent;
    }
    true
}

fn vector(
    analysis: &mut Analysis<'_>,
    expansion: &ExpnData,
    name: Symbol,
    definition_name: Option<Symbol>,
) -> bool {
    if expansion.call_site.from_expansion() {
        return false;
    }
    let tcx = analysis.tcx;
    let standard = matches!(
        expansion.macro_def_id,
        Some(definition) if !definition.is_local()
            && tcx.crate_name(definition.krate).as_str() == "alloc"
            && tcx.is_diagnostic_item(Symbol::intern("vec_macro"), definition)
    );
    if !standard
        && name.as_str().rsplit("::").next() != Some("vec")
        && definition_name != Some(Symbol::intern("vec"))
    {
        return false;
    }
    let (rule, message) = if !source_context(analysis, expansion.parent) {
        (
            "construct-macro",
            "Vector macro expansion replaces this invocation",
        )
    } else if standard
        && matches!(
            tcx.sess.source_map().span_to_snippet(expansion.call_site),
            Ok(source) if repetition(&source)
        )
    {
        ("vec-repetition", "Standard vector repetition")
    } else {
        (
            "construct-macro",
            "Only the standard `vec![value; count]` repetition form is allowed here. Use `Vec::new` for an empty vector",
        )
    };
    analysis.record((CRATE_DEF_ID, expansion.call_site), rule, message.into());
    true
}

fn repetition(source: &str) -> bool {
    use TokenKind::{
        Bang, BlockComment, CloseBrace, CloseBracket, CloseParen, LineComment,
        OpenBrace, OpenBracket, OpenParen, Semi, Whitespace,
    };

    let mut tokens = tokenize(source, FrontmatterAllowed::No)
        .map(|token| token.kind)
        .filter(|kind| {
            !matches!(
                kind,
                Whitespace | LineComment { .. } | BlockComment { .. }
            )
        })
        .skip_while(|kind| *kind != Bang)
        .skip(1);
    if !matches!(tokens.next(), Some(OpenBrace | OpenBracket | OpenParen)) {
        return false;
    }
    let mut depth = 1;
    let mut separators = 0;
    while let Some(token) = tokens.next() {
        if matches!(token, OpenBrace | OpenBracket | OpenParen) {
            depth += 1;
        } else if matches!(token, CloseBrace | CloseBracket | CloseParen) {
            depth -= 1;
        } else if token == Semi && depth == 1 {
            separators += 1;
        }
        if depth == 0 {
            return separators == 1 && tokens.next().is_none();
        }
    }
    false
}
