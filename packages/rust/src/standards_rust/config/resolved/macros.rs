use rustc_hir::{ItemKind, Node};
use rustc_span::{
    Symbol,
    def_id::CRATE_DEF_ID,
    hygiene::{
        ExpnKind, HygieneRemapper, LocalExpnId, LocalExpnIdRemapper, MacroKind,
    },
};

use crate::analysis::Analysis;

const COMPILER: [(&str, &str); 6] = [
    ("matches", "matches_macro"),
    ("format", "format_macro"),
    ("write", "write_macro"),
    ("writeln", "writeln_macro"),
    ("env", "env_macro"),
    ("include_str", "include_str_macro"),
];

pub(crate) fn expansions(
    analysis: &mut Analysis<'_>,
    ours: &impl Fn(rustc_span::def_id::DefId) -> bool,
) {
    let mut item_macros = std::collections::HashMap::new();
    for id in analysis.tcx.hir_crate_items(()).definitions() {
        if let Node::Item(item) = analysis.tcx.hir_node_by_def_id(id)
            && item.span.from_expansion()
        {
            let supported = matches!(
                item.kind,
                ItemKind::Struct(..) | ItemKind::Enum(..) | ItemKind::Impl(..)
            );
            *item_macros
                .entry(item.span.ctxt().outer_expn())
                .or_insert(true) &= supported;
        }
    }
    let count = LocalExpnIdRemapper::with(|data| data.len());
    for index in 1..count {
        let id = LocalExpnId::from_usize(index);
        let expansion = id.expn_data();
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
        let site = expansion.call_site;
        let definition = expansion.macro_def_id;
        if site.from_expansion()
            && let Some(def) = definition
            && tcx.crate_name(def.krate).as_str() == "core"
            && matches!(tcx.item_name(def).as_str(), "stringify" | "concat")
            && let Ok(text) = tcx.sess.source_map().span_to_snippet(site)
            && text.contains('$')
        {
            let parent = site.ctxt().outer_expn_data();
            let local =
                matches!(parent.macro_def_id, Some(origin) if ours(origin));
            analysis.allowed_macros.extend(
                analysis
                    .site(parent.call_site)
                    .filter(|_| local && !parent.call_site.from_expansion()),
            );
        }
        let comparison = match name.as_str().rsplit("::").next() {
            Some("assert_eq") => Some("assert_eq_macro"),
            Some("assert_ne") => Some("assert_ne_macro"),
            _ => None,
        };
        if let Some(item) = comparison
            && !site.from_expansion()
            && !matches!(
                definition,
                Some(def) if tcx.is_diagnostic_item(Symbol::intern(item), def)
            )
        {
            analysis.record(
                (CRATE_DEF_ID, site),
                "construct-macro",
                format!("`{name}!` resolves to a different macro. Rename the conflicting definition or import and use the standard comparison in tests"),
            );
            continue;
        }
        let workspace_item = item_macros.get(&id.to_expn_id()) == Some(&true)
            && matches!(definition, Some(origin) if ours(origin));
        let builtin = COMPILER.iter().any(|(_, item)| {
            matches!(definition, Some(def) if tcx.is_diagnostic_item(Symbol::intern(item), def))
        });
        if workspace_item || builtin {
            analysis
                .allowed_macros
                .extend(analysis.site(site).filter(|_| !site.from_expansion()));
            continue;
        }
        let definition_name = definition.map(|def| tcx.item_name(def));
        if let Some((operation, _)) = COMPILER.iter().find(|(spelling, _)| {
            let candidate = Symbol::intern(spelling);
            name == candidate || definition_name == Some(candidate)
        }) {
            let origin = match definition {
                Some(def) => format!(
                    "{}::{}",
                    tcx.crate_name(def.krate),
                    tcx.def_path_str(def)
                ),
                None => "an unresolved definition".into(),
            };
            analysis.record((CRATE_DEF_ID, site), "construct-macro", format!(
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
