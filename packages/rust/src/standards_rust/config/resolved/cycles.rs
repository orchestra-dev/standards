use rustc_hir::Expr;

use crate::analysis::{Body, Call, iterator};

fn repeated<'tcx>(body: &Body<'_, 'tcx>, search: &Call<'tcx>) -> Option<()> {
    let mut input = search.first()?;
    loop {
        let source = body.call(body.initialized(input.peel_borrows()))?;
        match iterator(body, &source)?.as_str() {
            "cycle" => return Some(()),
            "copied" | "cloned" | "enumerate" | "map" | "inspect" | "skip"
            | "fuse" | "by_ref" => input = source.first()?,
            _ => return None,
        }
    }
}

pub(crate) fn search<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if !expr.span.from_expansion()
        && let Some(name) = iterator(body, call)
        && matches!(
            name.as_str(),
            "skip_while" | "find" | "find_map" | "position" | "any" | "all"
        )
        && repeated(body, call).is_some()
    {
        body.record(expr.span, "model-cycle-search", format!("Iterator::{name} searches a repeating iterator. Bound the input before the search or show how the type guarantees termination. Check an absent match"));
    }
}
