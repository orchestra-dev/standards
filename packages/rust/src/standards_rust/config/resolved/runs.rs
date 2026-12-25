use rustc_hir::{Expr, ExprKind, HirId, MatchSource, Node, UnOp, def::Res};
use rustc_middle::ty;

use crate::analysis::{Body, iterator};

struct Loop<'tcx> {
    id: HirId,
    input: &'tcx Expr<'tcx>,
}

fn loop_source<'tcx>(
    body: &Body<'_, 'tcx>,
    item: &Expr<'tcx>,
) -> Option<Loop<'tcx>> {
    let binding = body.immutable_local(item)?;
    let mut parents = body.analysis.tcx.hir_parent_iter(binding);
    let (_, Node::Arm(_)) = parents
        .find(|(_, node)| !matches!(node, Node::PatField(_) | Node::Pat(_)))?
    else {
        return None;
    };
    let (_, Node::Expr(next)) = parents.next()? else {
        return None;
    };
    if !matches!(
        next.kind,
        ExprKind::Match(_, _, MatchSource::ForLoopDesugar)
    ) {
        return None;
    }
    for (_, node) in parents {
        if let Node::Expr(outer) = node
            && let ExprKind::Match(input, [_], MatchSource::ForLoopDesugar) =
                outer.kind
        {
            return Some(Loop {
                id: outer.hir_id,
                input: body.call(input)?.first()?,
            });
        }
    }
    None
}

fn cursor<'tcx>(
    body: &Body<'_, 'tcx>,
    source: &'tcx Expr<'tcx>,
) -> Option<HirId> {
    let borrow = body.call(source)?;
    if iterator(body, &borrow)?.as_str() != "by_ref" {
        return None;
    }
    let value = borrow.first()?.peel_borrows();
    let ExprKind::Path(ref path) = value.kind else {
        return None;
    };
    let Res::Local(id) = body.checked.qpath_res(path, value.hir_id) else {
        return None;
    };
    Some(id)
}

fn extent<'tcx>(body: &Body<'_, 'tcx>, source: &'tcx Expr<'tcx>) -> Option<()> {
    let take = body.call(source)?;
    if iterator(body, &take)?.as_str() != "take" {
        return None;
    }
    let ExprKind::Field(run, _) = take.args.last()?.kind else {
        return None;
    };
    let outer = loop_source(body, run)?;
    let rows = outer.input.peel_borrows();
    if body.immutable_local(rows).is_none()
        || !matches!(
            body.ty(rows).peel_refs().kind(),
            ty::Array(..) | ty::Slice(_)
        )
    {
        return None;
    }
    let id = cursor(body, take.first()?)?;
    let tcx = body.analysis.tcx;
    if tcx.hir_parent_id_iter(id).any(|parent| parent == outer.id) {
        return None;
    }
    Some(())
}

pub(crate) fn write<'tcx>(body: &mut Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) {
    if let ExprKind::Assign(dest, _, _) = expr.kind
        && let ExprKind::Unary(UnOp::Deref, item) = dest.kind
        && body.ty(item).is_mutable_ptr()
        && let Some(Loop { input: source, .. }) = loop_source(body, item)
        && !source.span.from_expansion()
        && extent(body, source).is_some()
    {
        body.record(source.span, "model-run-extent", "Successive runs write through one iterator. Check the combined lengths against the destination before writing. Account for cells intentionally kept and distinguish best-effort writes".into());
    }
}
