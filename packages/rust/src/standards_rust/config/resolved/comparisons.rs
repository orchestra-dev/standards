use rustc_hir::{BinOpKind, Expr, ExprKind, UnOp};
use rustc_middle::ty::{
    self, TypeckResults,
    adjustment::{Adjust, AutoBorrow, AutoBorrowMutability},
};
use rustc_span::{BytePos, Span, source_map::SourceMap};

use crate::analysis::Body;

fn native_deref(checked: &TypeckResults<'_>, place: &Expr<'_>) -> bool {
    let ExprKind::Unary(UnOp::Deref, operand) = place.kind else {
        return false;
    };
    !place.span.from_expansion()
        && !operand.span.from_expansion()
        && checked.type_dependent_def_id(place.hir_id).is_none()
        && checked.expr_adjustments(operand).is_empty()
        && matches!(checked.expr_ty_opt(operand), Some(ty) if matches!(ty.kind(), ty::Ref(..)))
}

fn comparison_operand(
    checked: &TypeckResults<'_>,
    comparison: &Expr<'_>,
    place: &Expr<'_>,
) -> bool {
    let adjustments = checked.expr_adjustments(place);
    if checked.type_dependent_def_id(comparison.hir_id).is_some() {
        matches!(
            adjustments.last(),
            Some(adjustment) if matches!(adjustment.kind, Adjust::Borrow(AutoBorrow::Ref(AutoBorrowMutability::Not)))
        )
    } else {
        adjustments.is_empty()
            && matches!(checked.expr_ty_opt(place), Some(ty) if ty.is_scalar())
    }
}

fn star_span(source: &SourceMap, place: Span) -> Option<Span> {
    let snippet = source.span_to_snippet(place).ok()?;
    let operator = snippet.trim_start_matches(['(', ' ', '\t', '\r', '\n']);
    if !operator.starts_with('*') {
        return None;
    }
    let skipped = u32::try_from(snippet.len() - operator.len()).ok()?;
    let start = place.lo() + BytePos(skipped);
    Some(place.with_lo(start).with_hi(start + BytePos(1)))
}

pub(crate) fn comparison<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    let ExprKind::Binary(operator, left, right) = expr.kind else {
        return;
    };
    if expr.span.from_expansion()
        || operator.span.from_expansion()
        || !matches!(
            operator.node,
            BinOpKind::Eq
                | BinOpKind::Ne
                | BinOpKind::Lt
                | BinOpKind::Le
                | BinOpKind::Gt
                | BinOpKind::Ge
        )
    {
        return;
    }
    let source = body.analysis.tcx.sess.source_map();
    for place in [left, right] {
        if native_deref(body.checked, place)
            && comparison_operand(body.checked, expr, place)
            && let Some(star) = star_span(source, place.span)
        {
            body.record(
                star,
                "native-deref-comparison",
                "Direct comparison operand through a native reference".into(),
            );
        }
    }
}
