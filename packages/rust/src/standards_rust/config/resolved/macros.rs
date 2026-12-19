use rustc_span::{
    Symbol,
    def_id::CRATE_DEF_ID,
    hygiene::{ExpnKind, HygieneRemapper, LocalExpnId, LocalExpnIdRemapper, MacroKind},
};

use crate::analysis::Analysis;

pub fn expansions(analysis: &mut Analysis<'_>) {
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
        let ExpnKind::Macro(MacroKind::Bang, name) = expansion.kind else {
            continue;
        };
        let tcx = analysis.tcx;
        if let Some(definition) = expansion.macro_def_id
            && compiler
                .iter()
                .any(|(_, item)| tcx.is_diagnostic_item(Symbol::intern(item), definition))
        {
            if !expansion.call_site.from_expansion()
                && let Some(site) = analysis.site(expansion.call_site)
            {
                analysis.allowed_macros.push(site);
            }
            continue;
        }
        let definition_name = expansion.macro_def_id.map(|id| tcx.item_name(id));
        if let Some((operation, _)) = compiler.iter().find(|(spelling, _)| {
            let spelling = Symbol::intern(spelling);
            name == spelling || definition_name == Some(spelling)
        }) {
            let origin = expansion.macro_def_id.map_or_else(
                || "an unresolved definition".into(),
                |id| format!("{}::{}", tcx.crate_name(id.krate), tcx.def_path_str(id)),
            );
            analysis.record(CRATE_DEF_ID, expansion.call_site, "construct-macro", format!(
                "this invocation resolves to {origin}. Use the standard library's `::std::{operation}!`"
            ));
        }
    }
}
