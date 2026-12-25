use rustc_hir::{BinOpKind, Expr, ExprKind, HirId, UnOp};

use crate::analysis::Body;
use crate::tables::{Predicate, predicate};

fn operand<'tcx>(body: &Body<'_, 'tcx>, expr: &Expr<'tcx>) -> Option<HirId> {
    if let ExprKind::Field(base, _) | ExprKind::Unary(UnOp::Deref, base) =
        expr.kind
    {
        return body.immutable_local(base);
    }
    body.immutable_local(expr)
}

fn compares<'tcx>(
    body: &Body<'_, 'tcx>,
    candidate: HirId,
    other: &Predicate<'tcx>,
) -> Option<()> {
    let (left, right) = if let ExprKind::Binary(op, left, right) =
        other.test.kind
        && matches!(
            op.node,
            BinOpKind::Lt | BinOpKind::Le | BinOpKind::Gt | BinOpKind::Ge
        ) {
        (left, right)
    } else {
        let call = body.call(other.test)?;
        match (call.receiver, call.args) {
            (_, [left, right]) | (Some(left), [right]) => (left, right),
            _ => return None,
        }
    };
    let pair = (operand(body, left)?, operand(body, right)?);
    if pair == (candidate, other.row) || pair == (other.row, candidate) {
        Some(())
    } else {
        None
    }
}

pub(crate) fn check<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    find: &Predicate<'tcx>,
) {
    if let ExprKind::Unary(UnOp::Not, test) = find.test.kind
        && let Some(call) = body.call(test)
        && let Some(other) = predicate(body, &call, "any")
        && let Some(rows) = body.immutable_local(find.rows)
        && body.immutable_local(other.rows) == Some(rows)
        && compares(body, find.row, &other).is_some()
    {
        body.record(expr.span, "model-single-winner", "A search takes the first unbeaten row. Check that every reachable nonempty set of eligible rows has exactly one winner. Test ties and cycles separately from the empty fallback".into());
    }
}
