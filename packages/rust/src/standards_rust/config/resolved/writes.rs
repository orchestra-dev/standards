use rustc_hir::{Expr, ExprKind, Mutability, UnOp};
use rustc_middle::ty::{
    self, TypeckResults,
    adjustment::{Adjust, DerefAdjustKind},
};
use rustc_span::{BytePos, Span, source_map::SourceMap};

use crate::analysis::Body;

fn native_operand<'tcx>(
    checked: &TypeckResults<'tcx>,
    place: &'tcx Expr<'tcx>,
) -> Option<&'tcx Expr<'tcx>> {
    let ExprKind::Unary(UnOp::Deref, operand) = place.kind else {
        return None;
    };
    if place.span.from_expansion()
        || operand.span.from_expansion()
        || checked.type_dependent_def_id(place.hir_id).is_some()
        || !checked.expr_adjustments(operand).is_empty()
        || !matches!(
            checked.expr_ty(operand).kind(),
            ty::Ref(_, _, Mutability::Mut)
        )
    {
        return None;
    }
    Some(operand)
}

fn has_native_adjustments<'tcx>(
    checked: &TypeckResults<'tcx>,
    expr: &Expr<'tcx>,
) -> bool {
    checked
        .expr_adjustments(expr)
        .iter()
        .try_fold(checked.expr_ty(expr), |input, adjustment| {
            if matches!(input.kind(), ty::Ref(..))
                && matches!(
                    adjustment.kind,
                    Adjust::Deref(DerefAdjustKind::Builtin)
                )
            {
                Some(adjustment.target)
            } else {
                None
            }
        })
        .is_some()
}

fn is_native_base<'tcx>(
    checked: &TypeckResults<'tcx>,
    expr: &'tcx Expr<'tcx>,
) -> bool {
    if expr.span.from_expansion() || !has_native_adjustments(checked, expr) {
        return false;
    }
    if let ExprKind::Unary(UnOp::Deref, _) = expr.kind {
        return matches!(native_operand(checked, expr), Some(operand) if is_native_base(checked, operand));
    }
    if let ExprKind::Field(base, _) = expr.kind {
        return is_native_base(checked, base);
    }
    if let ExprKind::Index(base, ..) = expr.kind {
        return checked.type_dependent_def_id(expr.hir_id).is_none()
            && is_native_base(checked, base);
    }
    true
}

fn operator_span(source: &SourceMap, place: Span) -> Option<Span> {
    let snippet = source.span_to_snippet(place).ok()?;
    let operator = snippet.trim_start_matches(['(', ' ', '\t', '\r', '\n']);
    if !operator.starts_with('*') {
        return None;
    }
    let skipped = u32::try_from(snippet.len() - operator.len()).ok()?;
    let start = place.lo() + BytePos(skipped);
    Some(place.with_lo(start).with_hi(start + BytePos(1)))
}

pub(crate) fn assignment<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let ExprKind::Assign(place, _, equals) = expr.kind else {
        return;
    };
    if !expr.span.from_expansion()
        && !equals.from_expansion()
        && let Some(operand) = native_operand(body.checked, place)
        && is_native_base(body.checked, operand)
        && let Some(star) =
            operator_span(body.analysis.tcx.sess.source_map(), place.span)
    {
        body.record(
            star,
            "native-deref-write",
            "Direct assignment destination through a native mutable reference"
                .into(),
        );
    }
}
