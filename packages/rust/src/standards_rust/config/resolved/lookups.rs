use rustc_hir::{BinOpKind, Expr, ExprKind, HirId, PatKind, UnOp};
use rustc_middle::ty::{self, print::with_no_trimmed_paths};
use rustc_span::{def_id::DefId, sym};
use serde::Serialize;

use crate::analysis::{Body, Call, Site, iterator};
use crate::enums::grouped;

#[derive(Serialize)]
#[serde(rename_all = "lowercase")]
enum Selection {
    Key,
    Qualified,
}

#[derive(Serialize)]
pub(crate) struct Search {
    definition: String,
    selection: Selection,
    site: Site,
    owner: String,
    field: String,
}

fn table<'tcx>(
    body: &Body<'_, 'tcx>,
    input: &'tcx Expr<'tcx>,
) -> Option<DefId> {
    let tcx = body.analysis.tcx;
    let iter = body.call(input)?;
    let rows = iter.receiver?;
    let ExprKind::Field(base, _) = rows.kind else {
        return None;
    };
    if iter.def.is_local()
        || tcx.crate_name(iter.def.krate).as_str() != "core"
        || tcx.trait_of_assoc(iter.def).is_some()
        || tcx.item_name(iter.def).as_str() != "iter"
        || !body.checked.expr_ty_adjusted(rows).peel_refs().is_slice()
        || body.checked.expr_ty_adjusted(base).peel_refs()
            != body.ty(base).peel_refs()
    {
        return None;
    }
    let container = body.ty(rows).peel_refs();
    let vector = matches!(container.kind(), ty::Adt(adt, _) if tcx.is_diagnostic_item(sym::Vec, adt.did()));
    if !vector && !matches!(container.kind(), ty::Array(..) | ty::Slice(_)) {
        return None;
    }
    let ty::Adt(record, args) = body.ty(base).peel_refs().kind() else {
        return None;
    };
    if !record.is_struct() || !args.is_empty() {
        return None;
    }
    let index = body.checked.opt_field_index(rows.hir_id)?;
    Some(record.non_enum_variant().fields.get(index)?.did)
}

fn direct<'tcx>(body: &Body<'_, 'tcx>, input: &Expr<'tcx>) -> Option<HirId> {
    let value = input.peel_borrows();
    if let ExprKind::Unary(UnOp::Deref, inner) = value.kind
        && body.ty(inner).is_ref()
    {
        return body.immutable_local(inner);
    }
    body.immutable_local(value)
}

fn payload_test<'tcx>(
    body: &Body<'_, 'tcx>,
    value: &'tcx Expr<'tcx>,
    payload: HirId,
) -> bool {
    let mut current = value;
    while let ExprKind::Unary(UnOp::Not, inner)
    | ExprKind::Field(inner, _)
    | ExprKind::MethodCall(_, inner, [], _) = current.kind
    {
        current = inner;
    }
    direct(body, current) == Some(payload)
}

fn selection<'tcx>(
    body: &Body<'_, 'tcx>,
    predicate: &'tcx Expr<'tcx>,
) -> Option<Selection> {
    let ExprKind::Closure(closure) = predicate.kind else {
        return None;
    };
    let condition = body.analysis.tcx.hir_body(closure.body);
    let [param] = condition.params else {
        return None;
    };
    let PatKind::Tuple([first, second], _) = param.pat.kind else {
        return None;
    };
    let PatKind::Binding(_, key, _, None) = first.kind else {
        return None;
    };
    let test = grouped(condition.value);
    let (comparison, selection) = if let ExprKind::Binary(op, left, right) =
        test.kind
        && op.node == BinOpKind::And
    {
        let PatKind::Binding(_, payload, _, None) = second.kind else {
            return None;
        };
        if !payload_test(body, right, payload) {
            return None;
        }
        (left, Selection::Qualified)
    } else {
        (test, Selection::Key)
    };
    let ExprKind::Binary(op, left, right) = comparison.kind else {
        return None;
    };
    if op.node != BinOpKind::Eq {
        return None;
    }
    let requested = if direct(body, left) == Some(key) {
        right
    } else if direct(body, right) == Some(key) {
        left
    } else {
        return None;
    };
    let source = if let ExprKind::Field(base, _) = requested.kind {
        direct(body, base)?
    } else {
        direct(body, requested)?
    };
    if source == key
        || matches!(second.kind, PatKind::Binding(_, id, _, _) if id == source)
    {
        return None;
    }
    Some(selection)
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if matches!(iterator(body, call), Some(name) if name.as_str() == "find")
        && let (Some(input), [predicate]) = (call.receiver, call.args)
        && !expr.span.from_expansion()
        && !body.analysis.has_macro(expr.span)
        && let Some(field) = table(body, input)
        && let Some(selection) = selection(body, predicate)
        && let Some(site) = body.analysis.site(predicate.span)
    {
        body.analysis.lookups.push(Search {
            definition: tcx.def_path_hash(field).0.to_hex(),
            selection,
            site,
            owner: with_no_trimmed_paths!(tcx.def_path_str(body.owner)),
            field: tcx.item_name(field).to_string(),
        });
    }
}
