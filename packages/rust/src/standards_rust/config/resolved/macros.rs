use rustc_span::{
    Symbol,
    def_id::CRATE_DEF_ID,
    hygiene::{
        ExpnKind, HygieneRemapper, LocalExpnId, LocalExpnIdRemapper, MacroKind,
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
    let count = LocalExpnIdRemapper::with(|data| data.len());
    for index in 1..count {
        let expansion = LocalExpnId::from_usize(index).expn_data();
        if matches!(expansion.kind, ExpnKind::Macro(..)) {
            let call = expansion.call_site.source_callsite();
            let high = call.hi();
            let end = analysis.macro_ranges.entry(call.lo()).or_insert(high);
            *end = (*end).max(high);
        }
        let ExpnKind::Macro(MacroKind::Bang, name) = expansion.kind else {
            continue;
        };
        let tcx = analysis.tcx;
        let comparison = match name.as_str().rsplit("::").next() {
            Some("assert_eq") => Some("assert_eq_macro"),
            Some("assert_ne") => Some("assert_ne_macro"),
            _ => None,
        };
        if let Some(item) = comparison
            && !expansion.call_site.from_expansion()
            && !matches!(
                expansion.macro_def_id,
                Some(id) if tcx.is_diagnostic_item(Symbol::intern(item), id)
            )
        {
            analysis.record(
                (CRATE_DEF_ID, expansion.call_site),
                "construct-macro",
                format!("`{name}!` resolves to a different macro. Rename the conflicting definition or import and use the standard comparison in tests"),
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
    let mut furthest = rustc_span::BytePos(0);
    for end in analysis.macro_ranges.values_mut() {
        furthest = furthest.max(*end);
        *end = furthest;
    }
}
