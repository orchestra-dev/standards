use rustc_hir::{Expr, ExprKind};
use rustc_middle::ty::{self, Ty, TyCtxt};

use crate::analysis::Body;

pub(crate) fn map_key<'tcx>(
    tcx: TyCtxt<'tcx>,
    value: Ty<'tcx>,
) -> Option<Ty<'tcx>> {
    let ty::Adt(adt, args) = value.kind() else {
        return None;
    };
    let id = adt.did();
    if id.is_local() {
        return None;
    }
    if tcx.is_diagnostic_item(rustc_span::sym::HashMap, id)
        || matches!(
            (
                tcx.crate_name(id.krate).as_str(),
                tcx.item_name(id).as_str()
            ),
            ("alloc", "BTreeMap") | ("enum_map", "EnumMap")
        )
    {
        args.types().next()
    } else {
        None
    }
}

fn lookup<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<(&'tcx Expr<'tcx>, &'tcx Expr<'tcx>)> {
    if let ExprKind::Index(container, index, _) = expr.kind {
        if body.checked.expr_ty_adjusted(container).is_mutable_ptr() {
            return None;
        }
        return Some((container, index));
    }
    let call = body.call(expr)?;
    let tcx = body.analysis.tcx;
    if let (Some(receiver), [key]) = (call.receiver, call.args)
        && !call.def.is_local()
        && tcx.trait_of_assoc(call.def).is_none()
        && tcx.item_name(call.def).as_str() == "get"
    {
        return Some((receiver, key));
    }
    None
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if !expr.span.from_expansion()
        && let Some((map, key)) = lookup(body, expr)
        && let ExprKind::Field(base, field) = map.kind
        && let Some(kind) = map_key(body.analysis.tcx, body.ty(map).peel_refs())
        && let Some(owner) = body.immutable_local(base)
        && let Some(binding) = body.immutable_local(key.peel_borrows())
    {
        let first = *body
            .reads
            .entry((owner, binding, kind))
            .or_insert(field.name);
        let second = field.name;
        if first != second {
            body.record(expr.span, "model-keyed-record", format!("This function reads `{first}` and `{second}` on the same owner with the same key. Group fields of one configuration in a keyed record. Keep independent collections separate"));
        }
    }
}
