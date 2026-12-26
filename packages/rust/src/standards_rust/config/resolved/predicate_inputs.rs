use rustc_hir::{BinOpKind, Expr, ExprKind, Node};
use rustc_middle::ty;
use rustc_span::{def_id::DefId, sym};
use serde::Serialize;

use crate::analysis::Body;
use crate::proof::{Declaration, SourceProof};

const REPETITION: usize = 4;

#[derive(Serialize)]
enum Predicate {
    Local {
        owner: Declaration,
        method: Declaration,
    },
    Presence,
    Absence,
}

#[derive(Serialize)]
struct PredicateChain {
    predicate: Predicate,
    inputs: Vec<Declaration>,
}

fn predicate(
    body: &Body<'_, '_>,
    method: DefId,
    owner: DefId,
) -> Option<Predicate> {
    let tcx = body.analysis.tcx;
    if tcx.impl_opt_trait_ref(tcx.impl_of_assoc(method)?).is_some() {
        return None;
    }
    if method.is_local() && owner.is_local() {
        return Some(Predicate::Local {
            owner: Declaration::of(body.analysis, owner)?,
            method: Declaration::of(body.analysis, method)?,
        });
    }
    if !tcx.is_diagnostic_item(sym::Option, owner) {
        return None;
    }
    match tcx.item_name(method).as_str() {
        "is_some" => Some(Predicate::Presence),
        "is_none" => Some(Predicate::Absence),
        _ => None,
    }
}

struct PredicateCall {
    method: DefId,
    owner: DefId,
    input: DefId,
}

fn predicate_call<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> Option<PredicateCall> {
    let call = body.call(expr)?;
    let receiver = call.receiver?;
    let value = body.ty(receiver);
    let ty::Adt(owner, arguments) = value.kind() else {
        return None;
    };
    if body.checked.expr_ty_adjusted(receiver).peel_refs() != value
        || !body.ty(expr).is_bool()
        || arguments.len() != 1
    {
        return None;
    }
    let input = arguments.first()?.as_type()?;
    let ty::Adt(adt, params) = input.peel_refs().kind() else {
        return None;
    };
    if !params.is_empty() || adt.is_union() {
        return None;
    }
    let direct = match call.args {
        [] => true,
        [arg] => {
            body.ty(arg) == input
                && body.checked.expr_adjustments(arg).is_empty()
        }
        _ => false,
    };
    if !direct {
        return None;
    }
    Some(PredicateCall {
        method: call.def,
        owner: owner.did(),
        input: adt.did(),
    })
}

fn chain<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    op: BinOpKind,
) -> Option<Vec<&'tcx Expr<'tcx>>> {
    let mut prefix = expr;
    let mut items = Vec::new();
    for _ in 1..REPETITION {
        let ExprKind::Binary(operator, left, right) = prefix.kind else {
            return None;
        };
        if operator.node != op {
            return None;
        }
        items.push(right);
        prefix = left;
    }
    if !matches!(prefix.kind, ExprKind::MethodCall(..)) {
        return None;
    }
    items.push(prefix);
    items.reverse();
    let mut current = expr;
    while let Node::Expr(parent) =
        body.analysis.tcx.parent_hir_node(current.hir_id)
        && let ExprKind::Binary(operator, left, right) = parent.kind
        && operator.node == op
        && left.hir_id == current.hir_id
    {
        items.push(right);
        current = parent;
    }
    if current.span.from_expansion() || body.analysis.has_macro(current.span) {
        return None;
    }
    Some(items)
}

fn different_inputs<'tcx>(
    body: &Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    op: BinOpKind,
) -> Option<SourceProof> {
    let terms = chain(body, expr, op)?;
    let (head, rest) = terms.split_first()?;
    let first = predicate_call(body, head)?;
    let predicate = predicate(body, first.method, first.owner)?;
    let mut inputs = vec![Declaration::of(body.analysis, first.input)?];
    let mut previous = first.input;
    let mut run = 1;
    for term in rest {
        let item = predicate_call(body, term)?;
        if item.method != first.method || item.owner != first.owner {
            return None;
        }
        run = if item.input == previous { run + 1 } else { 1 };
        if run == REPETITION {
            return None;
        }
        inputs.push(Declaration::of(body.analysis, item.input)?);
        previous = item.input;
    }
    SourceProof::new(
        body.analysis.tcx,
        expr.span,
        &PredicateChain { predicate, inputs },
    )
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    op: BinOpKind,
) {
    let proof = different_inputs(body, expr, op);
    body.analysis.prove(
        (body.owner, expr.span),
        "distinct-predicate-inputs",
        proof,
    );
}
