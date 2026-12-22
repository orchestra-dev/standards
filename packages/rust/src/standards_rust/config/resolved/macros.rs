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
        if !expansion.call_site.from_expansion() {
            analysis.record(
                (CRATE_DEF_ID, expansion.call_site),
                "non-test-predicate",
                "Invocation has another macro definition".into(),
            );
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
}
