use rustc_hir::{Expr, ExprKind, HirId, PatKind};

use crate::analysis::{Body, Call, Mode, iterator};
use crate::enums::grouped;

pub(crate) struct Predicate<'tcx> {
    pub(crate) rows: &'tcx Expr<'tcx>,
    pub(crate) row: HirId,
    pub(crate) test: &'tcx Expr<'tcx>,
}

pub(crate) fn predicate<'tcx>(
    body: &Body<'_, 'tcx>,
    call: &Call<'tcx>,
    method: &str,
) -> Option<Predicate<'tcx>> {
    if iterator(body, call)?.as_str() != method {
        return None;
    }
    let tcx = body.analysis.tcx;
    let source = body.call(call.first()?.peel_borrows())?;
    if source.def.is_local()
        || tcx.crate_name(source.def.krate).as_str() != "core"
        || tcx.trait_of_assoc(source.def).is_some()
        || tcx.item_name(source.def).as_str() != "iter"
    {
        return None;
    }
    let ExprKind::Closure(closure) = call.args.last()?.kind else {
        return None;
    };
    let condition = tcx.hir_body(closure.body);
    let [param] = condition.params else {
        return None;
    };
    let PatKind::Binding(_, row, _, None) = param.pat.kind else {
        return None;
    };
    Some(Predicate {
        rows: source.first()?.peel_borrows(),
        row,
        test: grouped(condition.value),
    })
}

pub(crate) fn search<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if !expr.span.from_expansion()
        && let Some(find) = predicate(body, call, "find")
    {
        crate::thresholds::check(body, expr, &find);
        if body.analysis.mode == Mode::Inventory {
            crate::winners::check(body, expr, &find);
        }
    }
}
