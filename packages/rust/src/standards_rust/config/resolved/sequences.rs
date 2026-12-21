use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{Symbol, sym};

use crate::analysis::{Body, Call};

fn derived_key<'tcx>(tcx: TyCtxt<'tcx>, map: Ty<'tcx>, key: Ty<'tcx>) -> bool {
    let ty::Adt(container, args) = map.peel_refs().kind() else {
        return false;
    };
    let id = container.did();
    if id.is_local()
        || tcx.crate_name(id.krate).as_str() != "enum_map"
        || tcx.item_name(id).as_str() != "EnumMap"
        || args.types().next() != Some(key)
        || !matches!(key.kind(), ty::Adt(adt, _) if adt.is_enum())
    {
        return false;
    }
    let mut derived = false;
    for &item in tcx
        .traits(id.krate)
        .iter()
        .filter(|&&item| tcx.item_name(item).as_str() == "Enum")
    {
        tcx.for_each_relevant_impl(item, key, |implementation| {
            derived |= tcx.is_automatically_derived(implementation);
        });
    }
    derived
}

pub(crate) fn index(body: &mut Body<'_, '_>, expr: &Expr<'_>) {
    if let ExprKind::Index(container, key, _) = expr.kind
        && !expr.span.from_expansion()
        && !derived_key(body.analysis.tcx, body.ty(container), body.ty(key))
    {
        body.record(expr.span, "construct-expr-index", "this lookup can panic. Use get for partial access or an EnumMap keyed by a derived enum".into());
    }
}

fn standard(tcx: TyCtxt<'_>, call: &Call<'_>) -> bool {
    !call.def.is_local()
        && matches!(
            tcx.crate_name(call.def.krate).as_str(),
            "core" | "alloc" | "std"
        )
}

fn sides<'tcx>(
    tcx: TyCtxt<'tcx>,
    call: &Call<'tcx>,
) -> Option<[&'tcx Expr<'tcx>; 2]> {
    if !standard(tcx, call)
        || tcx.opt_item_name(call.def)?.as_str() != "zip"
        || call.inherent(tcx, sym::Option, Symbol::intern("zip"))
    {
        return None;
    }
    match (call.receiver, call.args) {
        (Some(left), [right]) | (None, [left, right]) => Some([left, right]),
        _ => None,
    }
}

fn sequence<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> &'tcx Expr<'tcx> {
    let tcx = body.analysis.tcx;
    if let Some(call) = body.call(expr)
        && standard(tcx, &call)
        && matches!(
            tcx.item_name(call.def).as_str(),
            "iter" | "iter_mut" | "into_iter"
        )
        && let Some(value) = call.first()
    {
        return value.peel_borrows();
    }
    expr.peel_borrows()
}

fn length<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<ty::Const<'tcx>> {
    let value = sequence(body, expr);
    if let ty::Array(_, length) = body.ty(value).peel_refs().kind() {
        return Some(*length);
    }
    let call = body.call(value)?;
    let [left, right] = sides(body.analysis.tcx, &call)?;
    let size = length(body, left)?;
    if size == length(body, right)? {
        Some(size)
    } else {
        None
    }
}

pub(crate) fn pairing<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    if !expr.span.from_expansion()
        && sides(body.analysis.tcx, call).is_some()
        && length(body, expr).is_none()
    {
        body.record(expr.span, "zip-pairs-by-position", "zip stops at the shorter input. Store related values together or pair arrays of the same length".into());
    }
}
