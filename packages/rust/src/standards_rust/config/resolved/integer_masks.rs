use rustc_hir::{Expr, ExprKind, UnOp};
use rustc_middle::ty::{self, Ty};

use crate::analysis::Body;

const PROOF: &str = "primitive-integer-complement";

fn integer(value: Ty<'_>) -> bool {
    matches!(value.kind(), ty::Int(_) | ty::Uint(_))
}

fn fingerprint(body: &Body<'_, '_>, expression: &Expr<'_>) -> Option<String> {
    let ExprKind::Unary(UnOp::Not, operand) = expression.kind else {
        return None;
    };
    if expression.span.is_dummy()
        || expression.span.from_expansion()
        || operand.span.is_dummy()
        || operand.span.from_expansion()
        || !body.checked.expr_adjustments(operand).is_empty()
        || !body.checked.expr_adjustments(expression).is_empty()
        || body
            .checked
            .type_dependent_def_id(expression.hir_id)
            .is_some()
    {
        return None;
    }
    let input = body.checked.expr_ty_opt(operand)?;
    let output = body.checked.expr_ty_opt(expression)?;
    if !integer(input) || input != output {
        return None;
    }
    let map = body.analysis.tcx.sess.source_map();
    let operator = map
        .span_to_snippet(expression.span.with_hi(operand.span.lo()))
        .ok()?;
    if operator.trim() != "!" || expression.span.hi() != operand.span.hi() {
        return None;
    }
    let file = map.lookup_source_file(expression.span.lo());
    if !file.normalized_pos.is_empty()
        || file.name != map.lookup_source_file(expression.span.hi()).name
    {
        return None;
    }
    let hash = file.src_hash.to_string();
    let digest = hash.strip_prefix("sha256=")?;
    Some(format!("{input}|{digest}"))
}

pub(crate) fn inspect(body: &mut Body<'_, '_>, expression: &Expr<'_>) {
    if let Some(proof) = fingerprint(body, expression) {
        body.record(expression.span, PROOF, proof);
    }
}
